"""数据层 · 供应方中枢 ``ProviderHub``（能力协商 + 优先级降级 + 缓存）。

职责（对应 ``tas/data/API.md`` §5）：

1. 注册实现 ``contracts.Provider`` 协议的供应方（一个供应方只声明一个能力）；
2. ``get_bars`` 的降级链：**命中缓存 → 按 ``priority`` 升序 + ``supports`` 过滤 →
   逐级尝试供应方**；每次命中/跳过/失败都写进 ``hub.log``（报告「数据源与降级」段直接消费）；
3. 全部失败抛中文 :class:`DataError`（带尝试摘要）；
4. 能力协商：``available`` / ``describe`` 列出**全部** ``Capability``，预留能力如实标
   ``available=False`` + 原因；``get`` 对 BARS 之外的能力一律抛 :class:`CapabilityNotAvailable`；
5. entry point 组 ``tas.providers`` 的插件发现（loader 接收 hub）。

**线程安全**：``ProviderHub`` 可被 ``ThreadPoolExecutor`` 并发调用（批量取数阶段就是如此）。
内部用实例级 ``threading.RLock`` 保护「供应方列表 / ``hub.log`` 追加 / 内存 memo / 插件发现」
这些共享状态；取数本身（网络 IO）不持锁，不同标的可并行。``DiskCache`` 自带锁。
"""
from __future__ import annotations

import importlib.metadata
import threading
from datetime import date
from typing import Any, Dict, List, Optional

import pandas as pd

from ..contracts import (
    BarFrame,
    Capability,
    CapabilityNotAvailable,
    DataError,
    Instrument,
    InstrumentKind,
    Market,
)
from .cache import DiskCache, cache_key
from .clean import MIN_BARS
from .normalize import as_date_str, normalize, normalize_adjust

__all__ = ["ProviderHub", "ENTRY_POINT_GROUP"]

#: 供应方插件 entry point 组名（第三方包声明可插拔供应方）。
ENTRY_POINT_GROUP = "tas.providers"

#: ``available()`` / ``describe()`` 的能力探针标的：能否服务 A 股个股是 v1 的基线要求。
_PROBE_INSTRUMENT = Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台")


def _today() -> str:
    return date.today().isoformat()


class ProviderHub:
    """数据能力中枢：注册供应方、按优先级降级取数、缓存与能力协商。

    **线程安全**：实例可被多线程并发调用；``providers()`` 返回快照列表，调用方修改它
    不影响 hub 内部状态。
    """

    def __init__(self, cache: Optional[DiskCache] = None) -> None:
        self.cache = cache
        self._providers: List[Any] = []
        self._lock = threading.RLock()
        self._memo: Dict[str, BarFrame] = {}
        self._discovered = False
        #: 降级/命中/失败记录（中文，供报告「数据源与降级」段如实展示）。
        self.log: List[str] = []

    # ------------------------------------------------------------------
    # 日志（线程安全追加）
    # ------------------------------------------------------------------
    def _append_log(self, message: str) -> None:
        text = str(message)
        with self._lock:
            self.log.append(text)

    def note(self, message: str) -> None:
        """外部追加一条日志（DataFeed 批量取数失败等场景用）；线程安全。"""
        self._append_log(message)

    def log_tail(self, limit: int = 20) -> List[str]:
        """返回最近 ``limit`` 条日志副本（线程安全）。"""
        with self._lock:
            return list(self.log[-int(limit):])

    # ------------------------------------------------------------------
    # 注册与查询
    # ------------------------------------------------------------------
    @staticmethod
    def _provider_id(provider: Any) -> str:
        return str(getattr(provider, "provider_id", "") or type(provider).__name__)

    @staticmethod
    def _provider_priority(provider: Any) -> int:
        try:
            return int(getattr(provider, "priority", 10**6))
        except (TypeError, ValueError):
            return 10**6

    @staticmethod
    def _capability_of(provider: Any) -> Optional[Capability]:
        capability = getattr(provider, "capability", None)
        if isinstance(capability, Capability):
            return capability
        try:
            return Capability(str(capability))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _as_capability(capability: Any) -> Capability:
        if isinstance(capability, Capability):
            return capability
        try:
            return Capability(str(capability))
        except (TypeError, ValueError) as exc:
            allowed = "、".join(cap.value for cap in Capability)
            raise DataError(f"非法能力 {capability!r}；可选：{allowed}") from exc

    def register(self, provider: Any) -> None:
        """注册一个供应方（实现 ``contracts.Provider`` 协议即可，不必继承基类）。

        同一 ``provider_id`` 重复注册视为覆盖（便于热插拔 / 测试替换），会写日志。
        """
        provider_id = str(getattr(provider, "provider_id", "") or "").strip()
        if not provider_id:
            raise DataError("供应方缺少 provider_id，无法注册")
        capability = self._capability_of(provider)
        if capability is None:
            raise DataError(
                f"供应方 {provider_id} 的 capability 非法：{getattr(provider, 'capability', None)!r}；"
                f"可选：{'、'.join(c.value for c in Capability)}"
            )
        if not callable(getattr(provider, "supports", None)):
            raise DataError(f"供应方 {provider_id} 缺少 supports(instrument) 方法")
        if not callable(getattr(provider, "describe", None)):
            raise DataError(f"供应方 {provider_id} 缺少 describe() 方法")
        if capability is Capability.BARS and not callable(getattr(provider, "fetch_bars", None)):
            raise DataError(f"行情供应方 {provider_id} 缺少 fetch_bars(...) 方法")
        raw_priority = getattr(provider, "priority", None)
        if raw_priority is None:
            raise DataError(f"供应方 {provider_id} 缺少 priority 属性（数字越小越优先）")
        try:
            priority = int(raw_priority)
        except (TypeError, ValueError) as exc:
            raise DataError(
                f"供应方 {provider_id} 的 priority 必须是整数，收到 {raw_priority!r}"
            ) from exc
        with self._lock:
            replaced = any(self._provider_id(p) == provider_id for p in self._providers)
            self._providers = [p for p in self._providers if self._provider_id(p) != provider_id]
            self._providers.append(provider)
            self._memo.clear()  # 供应方集合变化后旧 memo 可能过期
        action = "覆盖" if replaced else "注册"
        self._append_log(f"[{action}] {provider_id} 能力={capability.value} priority={priority}")

    def providers(self, capability: Optional[Capability] = None) -> List[Any]:
        """按 ``priority`` 升序返回供应方快照；``capability`` 给定时只返回该能力的供应方。"""
        with self._lock:
            snapshot = list(self._providers)
        if capability is not None:
            cap = self._as_capability(capability)
            snapshot = [p for p in snapshot if self._capability_of(p) is cap]
        return sorted(
            snapshot,
            key=lambda p: (self._provider_priority(p), self._provider_id(p)),
        )

    def provider_ids(self, capability: Optional[Capability] = None) -> List[str]:
        return [self._provider_id(p) for p in self.providers(capability)]

    # ------------------------------------------------------------------
    # 能力协商
    # ------------------------------------------------------------------
    def available(self, capability: Capability) -> bool:
        """该能力当前是否至少有一个能服务 A 股个股的供应方；预留能力恒为 False。"""
        cap = self._as_capability(capability)
        for provider in self.providers(cap):
            try:
                if bool(provider.supports(_PROBE_INSTRUMENT)):
                    return True
            except Exception:  # noqa: BLE001 - 单个供应方异常不影响能力判定
                continue
        return False

    def describe(self) -> Dict[str, List[Dict[str, Any]]]:
        """能力与供应方清单：``{capability_value: [{provider_id, priority, available, reason}, ...]}``。

        列出**全部** ``Capability``（含预留能力），供 CLI ``providers`` 子命令与报告直接消费。
        """
        with self._lock:
            snapshot = list(self._providers)
        result: Dict[str, List[Dict[str, Any]]] = {}
        for cap in Capability:
            matching = sorted(
                [p for p in snapshot if self._capability_of(p) is cap],
                key=lambda p: (self._provider_priority(p), self._provider_id(p)),
            )
            rows: List[Dict[str, Any]] = []
            if not matching:
                if cap is Capability.BARS:
                    reason = (
                        "行情（bars）能力未注册任何供应方；请检查依赖装配，"
                        "或使用 DataFeed(synthetic=True) / CLI --synthetic 验证链路"
                    )
                else:
                    reason = (
                        f"{cap.text}（{cap.value}）为预留能力：v1 未接入供应方；"
                        "协议已在 tas/contracts/capabilities.py 冻结，"
                        "接入后实现对应 Provider 协议并 register 到 ProviderHub 即可"
                    )
                rows.append(
                    {
                        "provider_id": "（预留）" if cap is not Capability.BARS else "",
                        "priority": 0,
                        "available": False,
                        "reason": reason,
                    }
                )
            else:
                for provider in matching:
                    available = False
                    reason = ""
                    try:
                        available = bool(provider.supports(_PROBE_INSTRUMENT))
                    except Exception as exc:  # noqa: BLE001 - 单个供应方异常不影响清单
                        reason = f"supports 判定异常：{type(exc).__name__}: {exc}"
                    if not available and not reason:
                        desc: Dict[str, Any] = {}
                        try:
                            desc = dict(provider.describe() or {})
                        except Exception as exc:  # noqa: BLE001
                            desc = {}
                            reason = f"describe 异常：{type(exc).__name__}: {exc}"
                        reason = reason or str(
                            desc.get("reason")
                            or desc.get("note")
                            or "当前不支持探针标的（具体标的能否支持取决于代码与市场）"
                        )
                    rows.append(
                        {
                            "provider_id": self._provider_id(provider),
                            "priority": self._provider_priority(provider),
                            "available": bool(available),
                            "reason": "" if available else reason,
                        }
                    )
            result[cap.value] = rows
        return result

    def get(self, capability: Capability, instrument: Instrument, **kwargs: Any) -> Any:
        """预留能力统一入口：BARS 走 ``get_bars``；其它能力 v1 一律抛 ``CapabilityNotAvailable``。"""
        cap = self._as_capability(capability)
        if cap is Capability.BARS:
            return self.get_bars(instrument, **kwargs)
        raise CapabilityNotAvailable(
            cap.value,
            hint=(
                f"v1 只接入行情（bars）；{cap.text}的供应方协议已在 tas/contracts/capabilities.py 冻结，"
                "接入时实现对应 Provider 协议并 register 到 ProviderHub 即可，核心代码无需改动"
            ),
        )

    # ------------------------------------------------------------------
    # 取数（BARS）
    # ------------------------------------------------------------------
    def get_bars(
        self,
        instrument: Instrument,
        start: str = "2018-01-01",
        end: Optional[str] = None,
        adjust: str = "qfq",
        as_of: Optional[str] = None,
    ) -> BarFrame:
        """取行情：缓存命中直接返回；否则按优先级 + ``supports`` 逐级降级，全失败抛 ``DataError``。

        ``as_of`` 是 PIT 截止日：不返回截止日之后的数据，且结果 ``BarFrame.as_of`` 会带上它；
        ``end`` 晚于 ``as_of`` 时自动被 ``as_of`` 截断。

        缓存纪律：命中结果进内存 memo（同一键两次调用返回**同一对象**）并写磁盘缓存；
        但 ``meta["synthetic"]=True`` 的降级/合成数据**不写磁盘缓存**，
        避免下次把“假数据”当成真实行情返回。
        """
        if isinstance(instrument, str):
            instrument = normalize(instrument)
        if not isinstance(instrument, Instrument):
            raise DataError(f"ProviderHub.get_bars 需要 Instrument 或代码字符串，收到 {type(instrument).__name__}")

        adj = normalize_adjust(adjust)
        start_s = as_date_str(start, default="2018-01-01", field="start")
        end_s = as_date_str(end, default=as_date_str(as_of) if as_of else _today(), field="end")
        asof_s = as_date_str(as_of, default=end_s, field="as_of")
        today_s = _today()
        if asof_s > today_s:  # 未来截止日按今天算，避免返回“未来数据”
            asof_s = today_s
        if end_s > asof_s:
            end_s = asof_s
        if start_s > end_s:
            raise DataError(
                f"起始日 {start_s} 晚于截止日 {end_s}（as_of={asof_s}）：{instrument.display}"
            )

        key = cache_key(instrument, start_s, end_s, adj, asof_s)
        with self._lock:
            memo = self._memo.get(key)
        if memo is not None:
            self._append_log(f"[缓存] 内存命中 {instrument.symbol}（{start_s}~{end_s}，{adj}，as_of={asof_s}）")
            return memo
        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                with self._lock:
                    self._memo[key] = cached
                self._append_log(
                    f"[缓存] 磁盘命中 {instrument.symbol} ← {cached.source} {len(cached)} 根"
                    f"（as_of={asof_s}）"
                )
                return cached

        chain = self.providers(Capability.BARS)
        if not chain:
            raise DataError(
                "没有注册任何行情供应方（Capability.BARS）；请检查依赖，"
                "或使用 DataFeed(synthetic=True) / CLI --synthetic 验证链路"
            )

        attempts: List[str] = []
        for provider in chain:
            provider_id = self._provider_id(provider)
            try:
                supported = bool(provider.supports(instrument))
            except Exception as exc:  # noqa: BLE001 - supports 异常按不支持处理并记录
                supported = False
                self._append_log(
                    f"[跳过] {provider_id}：supports 异常（{type(exc).__name__}: {exc}）"
                )
                attempts.append(f"{provider_id}：supports 异常（{type(exc).__name__}）")
                continue
            if not supported:
                self._append_log(f"[跳过] {provider_id}：不支持 {instrument.display}")
                attempts.append(f"{provider_id}：supports=False（不支持该标的）")
                continue

            try:
                bar = provider.fetch_bars(instrument, start_s, end_s, adj)
            except Exception as exc:  # noqa: BLE001 - 任何供应方失败都降级
                reason = f"{type(exc).__name__}: {str(exc)[:240]}"
                self._append_log(f"[降级] {provider_id} 取数失败：{reason}")
                attempts.append(f"{provider_id}：{reason}")
                continue

            try:
                final = self._finalize(instrument, bar, adj, asof_s, provider_id)
            except Exception as exc:  # noqa: BLE001 - 结果不合契约同样降级
                reason = f"结果校验/截断失败：{type(exc).__name__}: {str(exc)[:240]}"
                self._append_log(f"[降级] {provider_id} {reason}")
                attempts.append(f"{provider_id}：{reason}")
                continue

            with self._lock:
                self._memo[key] = final
            # 合成数据（降级兜底的假数据）绝不写进真实磁盘缓存，避免下次“假装”成真实行情。
            if self.cache is not None and not final.meta.get("synthetic"):
                self.cache.put(key, final)
            self._append_log(
                f"[命中] {instrument.symbol} ← {provider_id} {len(final)} 根"
                f"（{final.first_date} ~ {final.last_date}，adjust={adj}，as_of={asof_s}）"
            )
            return final

        summary = "\n".join(f"  - {line}" for line in attempts)
        raise DataError(
            f"无法获取 {instrument.display} 行情（{instrument.key}，{start_s}~{end_s}，"
            f"复权={adj}，as_of={asof_s}）：{len(attempts)} 个供应方均失败。"
            f"尝试记录：\n{summary}"
        )

    def _finalize(
        self,
        instrument: Instrument,
        bar: Any,
        adjust: str,
        as_of: str,
        provider_id: str,
    ) -> BarFrame:
        """校验供应方结果并做 PIT 截断，返回带 ``source`` / ``as_of`` / ``meta`` 的 BarFrame。"""
        if not isinstance(bar, BarFrame):
            raise DataError(f"供应方返回的不是 BarFrame：{type(bar).__name__}")
        if bar.instrument.key != instrument.key:
            raise DataError(
                f"供应方返回标的 {bar.instrument.key} 与请求 {instrument.key} 不符"
            )
        frame = bar.frame
        cutoff = pd.Timestamp(as_of)
        frame = frame[frame.index.normalize() <= cutoff]
        if len(frame) < MIN_BARS:
            raise DataError(
                f"按 as_of={as_of} 截断后仅 {len(frame)} 根，不足 {MIN_BARS} 根"
                f"（供应方原始 {len(bar)} 根）"
            )
        meta: Dict[str, Any] = dict(bar.meta or {})
        hub_meta = dict(meta.get("hub") or {})
        hub_meta.update({"provider": provider_id, "as_of": as_of})
        meta["hub"] = hub_meta
        return BarFrame(
            instrument=instrument,
            frame=frame.copy(),
            source=bar.source or provider_id,
            adjust=bar.adjust or adjust,
            as_of=as_of,
            meta=meta,
        )

    # ------------------------------------------------------------------
    # 插件发现
    # ------------------------------------------------------------------
    def discover_plugins(self) -> List[str]:
        """扫描 entry point 组 ``tas.providers``，调用 loader(hub) 注册供应方。

        返回本次新注册的 ``provider_id`` 列表；单个插件失败只记日志、不拖垮技能。
        重复调用只扫描一次（之后返回空列表）。
        """
        with self._lock:
            if self._discovered:
                return []
            self._discovered = True
        found: List[str] = []
        try:
            entry_points = importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)
        except Exception as exc:  # noqa: BLE001 - 环境损坏不应拖垮取数
            self._append_log(f"[插件] entry_points 扫描失败：{type(exc).__name__}: {exc}")
            return []
        for entry_point in entry_points:
            name = str(getattr(entry_point, "name", "?"))
            with self._lock:
                before = {self._provider_id(p) for p in self._providers}
            try:
                loader = entry_point.load()
                loader(self)
            except Exception as exc:  # noqa: BLE001 - 单个插件失败不影响其它插件
                self._append_log(f"[插件] {name} 加载失败：{type(exc).__name__}: {exc}")
                continue
            with self._lock:
                after = [self._provider_id(p) for p in self._providers]
            new_ids = [pid for pid in after if pid not in before]
            if new_ids:
                found.extend(new_ids)
                self._append_log(f"[插件] {name} 注册供应方：{', '.join(new_ids)}")
            else:
                self._append_log(f"[插件] {name} 未注册新供应方（loader 签名应为 loader(hub)）")
        return found
