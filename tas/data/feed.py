"""数据层 · ``DataFeed`` 门面：CLI / 编排层的统一取数入口。

默认装配（``DataFeed()``）：

- ``local``（priority 10，读本地落盘，离线/审计优先）
- ``tencent``（priority 20，默认数据源，纯标准库 urllib）
- ``akshare``（priority 30，可选；未安装时 ``supports()=False``，不影响主链路）
- ``eastmoney``（priority 15，可选；``eastmoney=True`` 时注册，长历史，默认不开启）

**合成供应方只走显式开关**：``synthetic`` 不在默认链路里，绝不悄悄顶替真实数据
（架构方案 §5.2 的硬约束）；取不到真实数据时如实报错，由调用方决定是否用 ``--synthetic``。

模式开关：

- ``offline=True``：禁用所有网络供应方（local 仍可用；已有磁盘缓存仍可命中）；
- ``synthetic=True``：**只用**合成供应方，且禁用磁盘缓存（合成数据绝不写进真实缓存）。

``fetch_many`` 用 ``ThreadPoolExecutor`` 并发取数，单个失败不拖垮整批（返回异常对象并写 hub.log）。
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Union

from ..contracts import BarFrame, DataError, Instrument
from .cache import DiskCache, default_cache_dir
from .hub import ProviderHub
from .normalize import as_date_str, normalize, normalize_adjust
from .providers import (
    AkshareBarProvider,
    LocalBarProvider,
    SyntheticBarProvider,
    TencentBarProvider,
)

__all__ = ["DataFeed", "DEFAULT_LOCAL_ENV", "default_local_dir"]

#: 环境变量：本地行情落盘目录（``DataFeed`` 默认装配 ``LocalBarProvider`` 时使用）。
DEFAULT_LOCAL_ENV = "TAS_LOCAL_DATA"

#: 批量取数默认并发数。
DEFAULT_WORKERS = 4


def default_local_dir() -> Path:
    """本地行情目录默认值：``$TAS_LOCAL_DATA`` 或 ``~/.cache/tas/local``（不主动创建）。"""
    override = os.environ.get(DEFAULT_LOCAL_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cache" / "tas" / "local"


class DataFeed:
    """统一取数门面：把「代码字符串 → 带 PIT 的 ``BarFrame``」封装成一条可降级流水线。

    线程安全：内部只有 ``ProviderHub``（自带锁）与不可变配置，``fetch_many`` 并发安全。
    """

    def __init__(
        self,
        cache_dir: Union[str, Path, None] = None,
        offline: bool = False,
        synthetic: bool = False,
        adjust: str = "qfq",
        verbose: bool = False,
        local_dir: Union[str, Path, None] = None,
        eastmoney: bool = False,
    ) -> None:
        self.offline = bool(offline)
        self.synthetic = bool(synthetic)
        self.adjust = normalize_adjust(adjust)
        self.verbose = bool(verbose)

        if self.synthetic:
            # 合成模式不读写磁盘缓存：避免把“假数据”伪装成真实缓存。
            self.cache = DiskCache(root=cache_dir or default_cache_dir(), enabled=False)
        else:
            self.cache = DiskCache(root=cache_dir) if cache_dir is not None else DiskCache()

        self.hub = ProviderHub(cache=self.cache)

        if self.synthetic:
            self.hub.register(SyntheticBarProvider())
        else:
            local_root = local_dir if local_dir is not None else default_local_dir()
            self.hub.register(LocalBarProvider(local_root))
            if eastmoney and not self.offline:
                from .eastmoney import EastmoneyBarProvider
                self.hub.register(EastmoneyBarProvider())
            if not self.offline:
                self.hub.register(TencentBarProvider())
                self.hub.register(AkshareBarProvider())

        if self.verbose:
            modes = []
            if self.offline:
                modes.append("离线")
            if self.synthetic:
                modes.append("合成数据")
            mode_text = f"（{'、'.join(modes)}）" if modes else ""
            self.hub.note(
                f"[初始化] DataFeed{mode_text} 供应方："
                f"{', '.join(self.hub.provider_ids())}；adjust={self.adjust}"
            )

    # ------------------------------------------------------------------
    # 单标的
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve(symbol_or_instrument: Union[str, Instrument]) -> Instrument:
        if isinstance(symbol_or_instrument, Instrument):
            return symbol_or_instrument
        if isinstance(symbol_or_instrument, str):
            return normalize(symbol_or_instrument)
        raise DataError(
            "DataFeed 需要代码字符串（如 600519 / sh600519 / 00700 / AAPL）或 Instrument，"
            f"收到 {type(symbol_or_instrument).__name__}"
        )

    def fetch(
        self,
        symbol_or_instrument: Union[str, Instrument],
        start: str = "2018-01-01",
        end: Optional[str] = None,
        as_of: Optional[str] = None,
    ) -> BarFrame:
        """取单个标的行情。``as_of`` 是 PIT 截止日，截止日之后的数据不会返回。"""
        instrument = self._resolve(symbol_or_instrument)
        if end is None and as_of is not None:
            end = as_date_str(as_of, field="as_of")
        bar = self.hub.get_bars(
            instrument,
            start=start,
            end=end,
            adjust=self.adjust,
            as_of=as_of,
        )
        if self.verbose:
            flag = " [合成数据]" if bar.meta.get("synthetic") else ""
            print(
                f"[数据] {instrument.display} ← {bar.source} {len(bar)} 根 "
                f"{bar.first_date} ~ {bar.last_date}（as_of={bar.as_of}）{flag}"
            )
        return bar

    # ------------------------------------------------------------------
    # 批量
    # ------------------------------------------------------------------
    def fetch_many(
        self,
        instruments: Iterable[Union[str, Instrument]],
        start: str = "2018-01-01",
        end: Optional[str] = None,
        as_of: Optional[str] = None,
        workers: int = DEFAULT_WORKERS,
    ) -> Dict[str, Union[BarFrame, Exception]]:
        """并发取多个标的：返回 ``{规范化代码: BarFrame | Exception}``。

        单个标的失败不抛异常，而是作为 ``Exception`` 值返回并写进 ``hub.log``；
        代码无法识别的输入也会以原字符串为键返回异常。结果按输入顺序排列（重复输入去重）。
        """
        results: Dict[str, Union[BarFrame, Exception]] = {}
        order: List[str] = []
        jobs: List[tuple] = []
        seen_keys: set = set()
        for raw in instruments:
            try:
                instrument = self._resolve(raw)
            except Exception as exc:  # noqa: BLE001 - 单个输入错误不拖垮整批
                key = str(raw)
                if key in results or key in seen_keys:
                    continue
                seen_keys.add(key)
                results[key] = exc
                order.append(key)
                self.hub.note(f"[批量] 代码无法识别 {key}：{type(exc).__name__}: {str(exc)[:160]}")
                continue
            key = instrument.symbol
            if key in seen_keys:
                continue
            seen_keys.add(key)
            jobs.append((key, instrument))

        if jobs:
            max_workers = max(1, int(workers or 1))
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="tas-fetch") as pool:
                futures = {
                    pool.submit(self.fetch, instrument, start, end, as_of): (key, instrument)
                    for key, instrument in jobs
                }
                for future in as_completed(futures):
                    key, instrument = futures[future]
                    try:
                        results[key] = future.result()
                    except Exception as exc:  # noqa: BLE001 - 失败以异常对象返回
                        results[key] = exc
                        self.hub.note(
                            f"[批量] {instrument.display} 取数失败：{type(exc).__name__}: {str(exc)[:200]}"
                        )

        ordered: Dict[str, Union[BarFrame, Exception]] = {}
        for key in [key for key, _ in jobs] + order:
            if key in results and key not in ordered:
                ordered[key] = results[key]
        return ordered

    def __repr__(self) -> str:  # pragma: no cover - 仅调试
        modes = []
        if self.offline:
            modes.append("offline")
        if self.synthetic:
            modes.append("synthetic")
        suffix = f"({','.join(modes)})" if modes else ""
        return f"<DataFeed{suffix} providers={self.hub.provider_ids()}>"
