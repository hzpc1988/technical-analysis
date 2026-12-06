"""技术面维度：分型 / 笔 / 段 / 势 · 均线组 · 方向 · 力度 · 背离（v2）· 均线多头（JX）。

本维度把计算内核（``tas.engine``）的纯数值结果，按**契约**装配成
``DimensionResult``：三组四层读数、四层力度、最近 8 类区间、背离 v2（参考公式基准）、
均线多头、证据。

**范围纪律**：技术面主输出只到 分型/笔/段/势·均线组·方向·力度·背离·均线多头；
评分/选股等未要求功能已清理，不在本维度输出。
背离以参考公式为基准，实现做补偿求和/NaN 掩码/O(n) 窗口/双向/事件质量标记；
均线多头以参考 JX 公式为基准，用显式区间状态机替代 EVERY/BARSLAST 的模糊边界。

扩展方式：以后加“力度比较 v2 / 背离新档”优先按参考公式补 `tas/engine/divergence.py`；
只有出现**新的计算口径**时才改 ``tas/engine``，并同步升 ``version`` 与口径文档。
"""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional

import pandas as pd

from ..contracts import (
    Capability,
    DimensionResult,
    DimensionStatus,
    LEVELS,
    LevelReading,
    SegmentPower,
    StrengthProfile,
    StrengthReading,
    direction_text,
)
from ..engine import divergence as divergence_mod
from ..engine import divergence_confluence as dconf_mod
from ..engine import fenxingbiduanshi as fbs
from ..engine import ma_alignment as ma_align_mod
from ..engine import strength as strength_mod
from .base import (
    AnalysisDimension,
    DimensionContext,
    make_result,
)

#: 与 ``spec/technical/default.json`` 的 params 保持一致（规格缺失时作为兜底默认值）
DEFAULT_PARAMS: Dict[str, Any] = {
    "group_set": "第1组",
    "N": 1.0,
    "start": "2018-01-01",
    "min_bars": 300,
    "strength_spec": None,
    "spec_id": "technical-default",
    "spec_version": 1,
}


def _fmt(x: Any, digits: int = 2) -> str:
    """证据文本用：NaN/None → “—”，其余定点小数。"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(v):
        return "—"
    return f"{v:.{digits}f}"


def _num(x: Any, default: float = math.nan) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v


def _opt_num(x: Any) -> Optional[float]:
    v = _num(x)
    return None if not math.isfinite(v) else v


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def resolve_params(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把维度配置（规格 params / 扁平 dict / None）规范成完整参数字典。"""
    raw = config or {}
    if isinstance(raw, dict) and isinstance(raw.get("params"), dict):
        raw = raw["params"]
    params = _deep_merge(DEFAULT_PARAMS, raw if isinstance(raw, dict) else {})
    params["group_set"] = fbs.normalize_group_set(params["group_set"])
    params["N"] = float(params["N"])
    if params["N"] <= 0:
        raise ValueError(f"N 必须为正数，收到 {params['N']}")
    params["min_bars"] = int(params["min_bars"])
    return params


class TechnicalDimension(AnalysisDimension):
    """技术面维度（available）。"""

    dimension_id = "technical"
    display_name = "技术面"
    version = "2.1.0"
    status = "available"
    description = "分型/笔/段/势（9 组均线组、3 组同周期四层）× 方向 × 离差 × 力度 × 背离 × 均线多头（JX）。"
    required_capabilities = (Capability.BARS,)
    report_sections = (
        "technical.summary",
        "technical.ma",
        "technical.alignment",
        "technical.levels",
        "technical.strength",
        "technical.divergence",
        "technical.segments",
        "technical.evidence",
    )

    # ------------------------------------------------------------------
    def analyze(self, ctx: DimensionContext) -> DimensionResult:
        try:
            return self._analyze(ctx)
        except Exception as exc:  # noqa: BLE001 - 维度失败必须显式失败，不许装正常
            return make_result(
                self.dimension_id,
                self.version,
                as_of=ctx.as_of,
                status=DimensionStatus.ERROR,
                degraded=[f"技术面分析异常：{type(exc).__name__}: {exc}"],
                meta={"instrument": ctx.instrument.as_dict()},
            )

    # ------------------------------------------------------------------
    def _analyze(self, ctx: DimensionContext) -> DimensionResult:
        params = resolve_params(ctx.config)
        bars = ctx.require_bars()
        df = bars.frame
        primary_set = params["group_set"]
        n = params["N"]
        degraded: List[str] = []
        evidence: List[str] = []

        if len(df) == 0:
            raise ValueError("行情为空")
        if len(df) < params["min_bars"]:
            degraded.append(f"样本 {len(df)} 根，少于要求 {params['min_bars']} 根：读数仅作描述")
        if bars.as_of and bars.last_date and bars.last_date != bars.as_of:
            degraded.append(f"数据截止 {bars.last_date} 早于运行基准日 {bars.as_of}")

        # 1) 三组都算：第1组（默认/标准）、第2组（2倍）、第3组（4倍）
        snapshots = {
            group: self._group_snapshot(df, n, group, params)
            for group in fbs.GROUP_ORDER_CANONICAL
        }
        primary = snapshots[primary_set]
        levels = primary["levels"]
        strength = primary["strength"]
        strength_readings = primary["strength_readings"]
        segments_payload = primary["segments"]
        dirs = primary["dirs"]
        resonance = primary["resonance"]
        alignment = primary["alignment"]

        # 只有主组异常/缺层才把整体标降级；其他组在 groups 表中显式标状态。
        for msg in primary["degraded"]:
            degraded.append(f"{primary['label']}：{msg}")
        for group, snap in snapshots.items():
            if group != primary_set and snap["status"] == "error":
                degraded.append(f"{snap['label']}：{'; '.join(snap['degraded']) or '计算异常'}")
            elif group != primary_set and snap["status"] == "degraded":
                degraded.append(f"{snap['label']}：力度降级")

        # 2) 力度比较之背离（按参考通达信公式逐行复刻；只做底背离）
        divergence_raw: Dict[str, Any] = {}
        try:
            divergence_raw = divergence_mod.analyze(df, N=n)
        except Exception as exc:  # noqa: BLE001 - 背离失败降级，主读数仍可用
            degraded.append(f"背离计算降级：{type(exc).__name__}: {exc}")

        # 3) 均线多头（参考 JX 条件；镜像空头可选）
        alignment_raw: Dict[str, Any] = {}
        try:
            alignment_raw = ma_align_mod.analyze(df, N=n)
        except Exception as exc:  # noqa: BLE001 - 均线条件失败降级
            degraded.append(f"均线多头计算降级：{type(exc).__name__}: {exc}")

        # 4) 证据（主组逐层 + 三组概括）
        p_per_level = {lv: fbs.GROUP_SETS[primary_set][lv] for lv in LEVELS}
        evidence.append(
            f"均线组 {primary['label']}：分型 p={p_per_level['分型']} · 笔 p={p_per_level['笔']} · "
            f"段 p={p_per_level['段']} · 势 p={p_per_level['势']}（三线周期 = p·N 的 1/2/4 倍，N={n:g}）"
        )
        group_parts: List[str] = []
        for group in fbs.GROUP_ORDER_CANONICAL:
            snap = snapshots[group]
            group_parts.append(
                f"{snap['label']}："
                + " · ".join(f"{lv}{direction_text(snap['levels'][lv].direction)}" for lv in LEVELS)
                + f"（{snap['status']}）"
            )
        evidence.append("三组方向：" + "；".join(group_parts))
        for level in LEVELS:
            r = levels[level]
            s = strength_readings[level]
            if not r.valid:
                evidence.append(f"{level}：无方向（三线缺值或样本不足）")
                continue
            evidence.append(
                f"{level}：{r.state}；DEV {_fmt(r.dev)}，离差和 {_fmt(r.sum_dev)}，"
                f"均离差 {_fmt(r.mean_dev)}，本段 {r.window} 根；力度 {s.state}（{s.momentum}）"
            )
        evidence.append(f"四层共振：{resonance}；与势同向 {alignment}/4")
        dbl_active = list((divergence_raw or {}).get("active") or [])
        levels_div = (divergence_raw or {}).get("levels") or {}
        bottom = [name for name, item in levels_div.items() if item.get("direction") == "bottom" and item.get("active")]
        top = [name for name, item in levels_div.items() if item.get("direction") == "top" and item.get("active")]
        bottom_text = "、".join(bottom) if bottom else "无"
        top_text = "、".join(top) if top else "无"
        evidence.append(f"背离：底背离 {bottom_text}；顶背离 {top_text}（参考公式 + 镜像对称扩展，五档/方向）")
        divergence_summary = dconf_mod.summarize(divergence_raw, strength.as_dict())
        evidence.append(
            "背离组合："
            f"命中 {divergence_summary['active_count']} 档（底 {divergence_summary['bottom_count']} / 顶 {divergence_summary['top_count']}）；"
            f"方向状态 {divergence_summary['direction_state']}；"
            f"仅描述，不设阈值、不构成买卖建议"
        )
        align_active = list((alignment_raw or {}).get("active") or [])
        evidence.append(
            "均线多头（参考 JX 条件）：" + ("、".join(align_active) if align_active else "无")
            + "；档位 = 32N/64N/128N/256N（MA1/MA2/MA4 与基础定义同口径）"
        )

        # 4b) 新增且条件所需的 32/64/128N 方向（三组 JX 对应）
        base_directions: Dict[str, int] = {}
        close_arr = df["close"].to_numpy(dtype=float)
        for base in (1, 2, 4, 8, 16, 32, 64, 128, 256):
            try:
                f, m, s = fbs.lines_by_base(close_arr, base, N=n)
                base_directions[str(base)] = int(fbs.direction(f, m, s)[-1]) if len(close_arr) else 0
            except Exception:
                base_directions[str(base)] = 0

        # 4c) 新 DBL 规则需要历史“向下笔最后一根K线”，用快速条件求值一次
        dbl_condition: Dict[str, Any] = {}
        try:
            from ..engine.condition import evaluate_close as _evaluate_dbl_condition
            _dbl_result = _evaluate_dbl_condition(close_arr, N=n, low=df["low"].to_numpy(dtype=float))
            dbl_condition = {**_dbl_result.get("groups", {}), **_dbl_result.get("new_groups", {})}
        except Exception as exc:  # noqa: BLE001
            degraded.append(f"条件快速求值降级：{type(exc).__name__}: {exc}")
            dbl_condition = {}

        # 5) 装配读数（报告层契约，见 tas/report/API.md §4）
        groups_payload = {group: snapshots[group]["payload"] for group in fbs.GROUP_ORDER_CANONICAL}
        payload = {
            "group_set": primary_set,
            "group_label": primary["label"],
            "groups": groups_payload,
            "N": n,
            "spec_id": params.get("spec_id", ""),
            "spec_version": params.get("spec_version", 0),
            "levels": {lv: levels[lv].as_dict() for lv in LEVELS},
            "strength": strength.as_dict(),
            "segments": segments_payload,
            "bars": {
                "count": len(df),
                "first_date": bars.first_date,
                "last_date": bars.last_date,
                "source": bars.source,
                "adjust": bars.adjust,
                "as_of": bars.as_of,
            },
            "alignment": {
                "with_shi": alignment,
                "all_up": bool(all(dirs[lv] == 1 for lv in LEVELS)),
                "all_down": bool(all(dirs[lv] == -1 for lv in LEVELS)),
            },
            "divergences": divergence_raw,
            "divergence_summary": divergence_summary,
            "ma_alignment": alignment_raw,
            "base_directions": base_directions,
            "dbl_condition": dbl_condition,
        }

        status = DimensionStatus.DEGRADED if degraded else DimensionStatus.OK
        return make_result(
            self.dimension_id,
            self.version,
            as_of=bars.last_date,
            status=status,
            readings=payload,
            evidence=evidence,
            degraded=degraded,
            meta={
                "group_set": primary_set,
                "group_label": primary["label"],
                "groups": {g: snapshots[g]["status"] for g in fbs.GROUP_ORDER_CANONICAL},
                "N": n,
                "bars": len(df),
                "first_date": bars.first_date,
                "last_date": bars.last_date,
                "source": bars.source,
                "adjust": bars.adjust,
                "as_of": bars.as_of,
                "data_synthetic": bool(bars.meta.get("synthetic")),
                "strength_spec_version": strength.spec_version,
                "spec_id": params.get("spec_id", ""),
                "spec_version": params.get("spec_version", 0),
                "readings_schema": 2,
            },
        )

    # ------------------------------------------------------------------
    def _group_snapshot(self, df: pd.DataFrame, n: float, set_: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """单组快照：四层读数 + 力度 + 最近段；组异常只影响本组，不拖垮主组。"""
        degraded: List[str] = []
        status = "ok"
        try:
            raw = fbs.analyze(df, N=n, set_=set_)
        except Exception as exc:  # noqa: BLE001 - 单组失败不拖垮其他组
            return {
                "group_set": set_, "label": fbs.group_label(set_), "status": "error",
                "levels": {lv: LevelReading(level=lv, p=0, f=float("nan"), m=float("nan"), s=float("nan"), b=0, c=0, a=0, direction=0, perm="—", state="—·缺线", dev=float("nan"), sum_dev=float("nan"), mean_dev=float("nan"), window=0, momentum="—", bars_since_flip=0, flips=0, valid=False) for lv in LEVELS},
                "strength": StrengthProfile(as_of="", group_set=set_, levels={}, resonance="含无方向", alignment_with_shi=0),
                "strength_readings": {}, "segments": {}, "dirs": {lv: 0 for lv in LEVELS},
                "resonance": "含无方向", "alignment": 0, "degraded": [f"{type(exc).__name__}: {exc}"],
                "payload": {"group_set": set_, "label": fbs.group_label(set_), "status": "error", "invalid_levels": list(LEVELS), "levels": {}, "strength": {}, "segments": {}, "alignment": {"with_shi": 0}},
            }

        levels: Dict[str, LevelReading] = {}
        dirs: Dict[str, int] = {}
        invalid: List[str] = []
        for level in LEVELS:
            st = raw[level]
            reading = LevelReading(
                level=level, p=int(st.p), f=float(st.f), m=float(st.m), s=float(st.s),
                b=int(st.b), c=int(st.c), a=int(st.a), direction=int(st.direction),
                perm=str(st.perm), state=str(st.state_txt), dev=float(st.dev),
                sum_dev=float(st.sum_dev), mean_dev=float(st.mean_dev),
                window=int(st.bars_since_flip), momentum=str(st.momentum),
                bars_since_flip=int(st.bars_since_flip), flips=int(st.flips), valid=bool(st.valid),
            )
            levels[level] = reading
            dirs[level] = reading.direction
            if not reading.valid:
                invalid.append(level)
                degraded.append(f"{level}层无方向（三线缺值或样本不足），该层不参与强度判断")

        strength_raw: Dict[str, Any] = {}
        strength_error = ""
        try:
            strength_raw = strength_mod.strength_profile(df, N=n, set_=set_, spec=params.get("strength_spec"))
        except Exception as exc:  # noqa: BLE001 - 单组力度失败，标降级
            strength_error = f"力度计算降级：{type(exc).__name__}: {exc}"
            degraded.append(strength_error)
            status = "degraded"
        strength_readings: Dict[str, StrengthReading] = {}
        for level in LEVELS:
            item = ((strength_raw.get("levels") or {}).get(level)) or {}
            strength_readings[level] = StrengthReading(
                level=level, direction=int(item.get("direction") or 0),
                power=_num(item.get("power")),
                power_prev_same=_opt_num(item.get("power_prev_same")),
                ratio_prev_same=_opt_num(item.get("ratio_prev_same")),
                power_prev_opposite=_opt_num(item.get("power_prev_opposite")),
                ratio_prev_opposite=_opt_num(item.get("ratio_prev_opposite")),
                momentum=str(item.get("momentum") or "—"),
                state=str(item.get("state") or "—"),
                flags=tuple(str(f) for f in (item.get("flags") or ())),
                spec_version=str(item.get("spec_version") or ""),
            )
        resonance = str(strength_raw.get("resonance") or "含无方向")
        resonance_dir = int(strength_raw.get("resonance_dir") or 0)
        alignment = int(((strength_raw.get("alignment") or {}).get("with_势")) or 0)
        strength = StrengthProfile(
            as_of="", group_set=set_, levels=strength_readings,
            resonance=resonance, resonance_dir=resonance_dir, alignment_with_shi=alignment,
            spec_version=str(strength_raw.get("spec_version") or ""),
            notes=tuple(str(x) for x in (strength_raw.get("notes") or ())),
        )
        segments_payload: Dict[str, List[Dict[str, Any]]] = {
            level: self._segment_payload(df, level, n, set_) for level in LEVELS
        }
        if invalid or strength_error:
            status = "degraded" if strength_error else "insufficient"
        payload = {
            "group_set": set_, "label": fbs.group_label(set_), "status": status,
            "invalid_levels": invalid,
            "levels": {lv: levels[lv].as_dict() for lv in LEVELS},
            "strength": strength.as_dict(),
            "segments": segments_payload,
            "alignment": {
                "with_shi": alignment, "all_up": bool(all(dirs[lv] == 1 for lv in LEVELS)),
                "all_down": bool(all(dirs[lv] == -1 for lv in LEVELS)),
            },
        }
        return {
            "group_set": set_, "label": fbs.group_label(set_), "status": status,
            "levels": levels, "strength": strength, "strength_readings": strength_readings,
            "segments": segments_payload, "dirs": dirs, "resonance": resonance,
            "alignment": alignment, "degraded": degraded, "payload": payload,
        }

    # ------------------------------------------------------------------
    @staticmethod
    def _segment_payload(df: pd.DataFrame, level: str, n: float, set_: str) -> List[Dict[str, Any]]:
        try:
            stats = strength_mod.segment_stats(df, level, N=n, set_=set_)
        except Exception:  # noqa: BLE001 - 段表失败不影响主读数
            return []
        if stats is None or len(stats) == 0:
            return []
        out: List[Dict[str, Any]] = []
        for _, row in stats.tail(3).iterrows():
            out.append(
                SegmentPower(
                    level=str(row.get("level", level)),
                    direction=int(row.get("direction", 0) or 0),
                    start_pos=int(row.get("start_pos", 0) or 0),
                    end_pos=int(row.get("end_pos", 0) or 0),
                    start_date=str(row.get("start_date", "") or ""),
                    end_date=str(row.get("end_date", "") or ""),
                    bars=int(row.get("bars", 0) or 0),
                    label=str(row.get("label", "") or ""),
                    change_pct=_num(row.get("change_pct")),
                    dev_last=_num(row.get("dev_last")),
                    sum_dev=_num(row.get("sum_dev")),
                    mean_dev=_num(row.get("mean_dev")),
                    mean_dev_rel=_num(row.get("mean_dev_rel")),
                    is_current=bool(row.get("is_current", False)),
                ).as_dict()
            )
        return out


__all__ = ["TechnicalDimension", "DEFAULT_PARAMS", "resolve_params"]
