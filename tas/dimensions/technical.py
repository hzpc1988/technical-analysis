"""技术面维度：分型 / 笔 / 段 / 势 · 均线组 · 方向 · 力度 · 背离（v2）· 均线多头（JX）。

本维度把计算内核（``tas.engine``）的纯数值结果，按**契约**装配成
``DimensionResult``：四层读数、四层力度、最近 8 类区间、背离 v2（甲方公式基准）、
因子、信号、证据。

**范围纪律**：技术面主输出只到 分型/笔/段/势·均线组·方向·力度·背离·均线多头；
评分/选股是早期示例（待甲方选股要求后重做或删除），不作为交付口径。
背离以甲方公式为基准，实现做补偿求和/NaN 掩码/O(n) 窗口/双向/事件质量标记；
均线多头以甲方 JX 公式为基准，用显式区间状态机替代 EVERY/BARSLAST 的模糊边界。

扩展方式：以后加“力度比较 v2 / 背离新档”优先按甲方公式补 `tas/engine/divergence.py`；
只有出现**新的计算口径**时才改 ``tas/engine``，并同步升 ``version`` 与口径文档。
"""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from ..contracts import (
    Capability,
    DimensionResult,
    DimensionStatus,
    LEVELS,
    LevelReading,
    SegmentPower,
    Signal,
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
    clamp,
    direction_summary,
    make_result,
    weighted_score,
)

#: 与 ``spec/technical/default.json`` 的 params 保持一致（规格缺失时作为兜底默认值）
DEFAULT_PARAMS: Dict[str, Any] = {
    "group_set": "第1组",
    "N": 1.0,
    "start": "2018-01-01",
    "min_bars": 300,
    "strength_spec": None,
    "score": {
        "method": "weighted_sum",
        "weights": {
            "resonance": 0.30,
            "shi_direction": 0.20,
            "power_ratio_same": 0.20,
            "power_momentum": 0.15,
            "bull_alignment": 0.15,
        },
        "component_range": [0, 100],
    },
    "spec_id": "technical-default",
    "spec_version": 1,
}

_MOMENTUM_SCORE = {"增强": 100.0, "持平": 50.0, "衰减": 0.0, "—": 50.0}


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
    if params["group_set"] not in fbs.GROUP_SETS:
        raise ValueError(f"未知均线组：{params['group_set']}；可选 {sorted(fbs.GROUP_SETS)}")
    params["N"] = float(params["N"])
    if params["N"] <= 0:
        raise ValueError(f"N 必须为正数，收到 {params['N']}")
    params["min_bars"] = int(params["min_bars"])
    return params


class TechnicalDimension(AnalysisDimension):
    """技术面维度（available）。"""

    dimension_id = "technical"
    display_name = "技术面"
    version = "1.1.0"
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
        set_ = params["group_set"]
        n = params["N"]
        degraded: List[str] = []
        evidence: List[str] = []

        if len(df) == 0:
            raise ValueError("行情为空")
        if len(df) < params["min_bars"]:
            degraded.append(f"样本 {len(df)} 根，少于要求 {params['min_bars']} 根：读数仅作描述")
        if bars.as_of and bars.last_date and bars.last_date != bars.as_of:
            degraded.append(f"数据截止 {bars.last_date} 早于运行基准日 {bars.as_of}")

        # 1) 四层读数（口径与基础定义逐字段一致）
        readings_raw = fbs.analyze(df, N=n, set_=set_)
        levels: Dict[str, LevelReading] = {}
        dirs: Dict[str, int] = {}
        for level in LEVELS:
            st = readings_raw[level]
            reading = LevelReading(
                level=level,
                p=int(st.p),
                f=float(st.f),
                m=float(st.m),
                s=float(st.s),
                b=int(st.b),
                c=int(st.c),
                a=int(st.a),
                direction=int(st.direction),
                perm=str(st.perm),
                state=str(st.state_txt),
                dev=float(st.dev),
                sum_dev=float(st.sum_dev),
                mean_dev=float(st.mean_dev),
                window=int(st.bars_since_flip),
                momentum=str(st.momentum),
                bars_since_flip=int(st.bars_since_flip),
                flips=int(st.flips),
                valid=bool(st.valid),
            )
            levels[level] = reading
            dirs[level] = reading.direction
            if not reading.valid:
                degraded.append(f"{level}层无方向（三线缺值或样本不足），该层不参与强度判断")

        # 2) 力度（段级：当前段 vs 前同向段 / 前反向段）
        strength_raw: Dict[str, Any] = {}
        try:
            strength_raw = strength_mod.strength_profile(df, N=n, set_=set_, spec=params.get("strength_spec"))
        except Exception as exc:  # noqa: BLE001 - 力度失败降级，但读数仍可用
            degraded.append(f"力度计算降级：{type(exc).__name__}: {exc}")
        strength_readings: Dict[str, StrengthReading] = {}
        for level in LEVELS:
            item = ((strength_raw.get("levels") or {}).get(level)) or {}
            strength_readings[level] = StrengthReading(
                level=level,
                direction=int(item.get("direction") or 0),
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
            as_of=bars.last_date,
            group_set=set_,
            levels=strength_readings,
            resonance=resonance,
            resonance_dir=resonance_dir,
            alignment_with_shi=alignment,
            composite=None,
            spec_version=str(strength_raw.get("spec_version") or ""),
            notes=tuple(str(x) for x in (strength_raw.get("notes") or ())),
        )

        # 3) 力度比较之背离（按甲方通达信公式逐行复刻；只做底背离）
        divergence_raw: Dict[str, Any] = {}
        try:
            divergence_raw = divergence_mod.analyze(df, N=n)
        except Exception as exc:  # noqa: BLE001 - 背离失败降级，主读数仍可用
            degraded.append(f"背离计算降级：{type(exc).__name__}: {exc}")

        # 4) 均线多头（甲方 JX 条件；镜像空头可选）
        alignment_raw: Dict[str, Any] = {}
        try:
            alignment_raw = ma_align_mod.analyze(df, N=n)
        except Exception as exc:  # noqa: BLE001 - 均线条件失败降级
            degraded.append(f"均线多头计算降级：{type(exc).__name__}: {exc}")

        # 5) 每层最近 3 个 8 类段
        segments_payload: Dict[str, List[Dict[str, Any]]] = {}
        for level in LEVELS:
            segments_payload[level] = self._segment_payload(df, level, n, set_)

        # 5) 因子与评分（评分方向约定：分数越高 = 技术状态越偏多，见口径文档 §二）
        close_last = float(df["close"].iloc[-1])
        factors = self._factors(levels, dirs, strength_readings, close_last)
        components = self._score_components(levels, dirs, strength_readings, strength)
        weights = (params.get("score") or {}).get("weights") or DEFAULT_PARAMS["score"]["weights"]
        score = weighted_score(components, {k: float(v) for k, v in weights.items()})

        # 5) 信号
        signals = self._signals(levels, dirs, strength_readings, strength, score, bars.last_date)

        # 6) 证据
        p_per_level = {lv: fbs.GROUP_SETS[set_][lv] for lv in LEVELS}
        evidence.append(
            f"均线组 {set_}：分型 p={p_per_level['分型']} · 笔 p={p_per_level['笔']} · "
            f"段 p={p_per_level['段']} · 势 p={p_per_level['势']}（三线周期 = p·N 的 1/2/4 倍，N={n:g}）"
        )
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
        evidence.append(f"背离：底背离 {bottom_text}；顶背离 {top_text}（甲方公式 + 镜像对称扩展，五档/方向）")
        divergence_summary = dconf_mod.summarize(divergence_raw, strength.as_dict())
        evidence.append(
            "背离组合："
            f"命中 {divergence_summary['active_count']} 档（底 {divergence_summary['bottom_count']} / 顶 {divergence_summary['top_count']}）；"
            f"方向状态 {divergence_summary['direction_state']}；"
            f"仅描述，不设阈值、不构成买卖建议"
        )
        align_active = list((alignment_raw or {}).get("active") or [])
        evidence.append(
            "均线多头（甲方 JX 条件）：" + ("、".join(align_active) if align_active else "无")
            + "；档位 = 32N/64N/128N/256N（MA1/MA2/MA4 与基础定义同口径）"
        )

        # 7) 装配读数（报告层契约，见 tas/report/API.md §4）
        payload = {
            "group_set": set_,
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
            "score_components": {k: _opt_num(v) for k, v in components.items()},
            "score_weights": {k: float(v) for k, v in weights.items()},
        }

        status = DimensionStatus.DEGRADED if degraded else DimensionStatus.OK
        return make_result(
            self.dimension_id,
            self.version,
            as_of=bars.last_date,
            status=status,
            score=score,
            factors=factors,
            readings=payload,
            signals=signals,
            evidence=evidence,
            degraded=degraded,
            meta={
                "group_set": set_,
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
                "readings_schema": 1,
            },
        )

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

    # ------------------------------------------------------------------
    @staticmethod
    def _factors(
        levels: Dict[str, LevelReading],
        dirs: Dict[str, int],
        strength: Dict[str, StrengthReading],
        close_last: float,
    ) -> Dict[str, float]:
        seg = strength["段"]
        shi = strength["势"]
        bull = sum(
            1
            for lv in LEVELS
            if levels[lv].valid and levels[lv].f > levels[lv].m > levels[lv].s
        ) / 4.0
        mom = (_MOMENTUM_SCORE.get(seg.momentum, 50.0) + _MOMENTUM_SCORE.get(shi.momentum, 50.0)) / 2.0
        factors = {
            "resonance": float(sum(1 for lv in LEVELS if dirs[lv] != 0 and dirs[lv] == dirs["势"])),
            "shi_direction": float(dirs["势"]),
            "power_ratio_same": seg.ratio_prev_same if seg.ratio_prev_same is not None else math.nan,
            "power_ratio_shi": shi.ratio_prev_same if shi.ratio_prev_same is not None else math.nan,
            "momentum": mom,
            "bull_alignment": bull,
            "bars_since_flip_shi": float(levels["势"].bars_since_flip),
            "price.close": float(close_last),
            "dir.分型": float(dirs["分型"]),
            "dir.笔": float(dirs["笔"]),
            "dir.段": float(dirs["段"]),
            "dir.势": float(dirs["势"]),
        }
        return factors

    # ------------------------------------------------------------------
    @staticmethod
    def _momentum_component(reading: StrengthReading) -> float:
        """力度动量分，方向归一：向上段“增强”加分；向下段“增强”减分（更空）。"""
        base = _MOMENTUM_SCORE.get(reading.momentum, 50.0)
        return base if reading.direction >= 0 else (100.0 - base)

    @staticmethod
    def _score_components(
        levels: Dict[str, LevelReading],
        dirs: Dict[str, int],
        strength: Dict[str, StrengthReading],
        profile: StrengthProfile,
    ) -> Dict[str, Optional[float]]:
        # 多头共振度：四层中方向向上的层数（0–4）× 25；向下层不加分（不是“越共振越高”）
        up_count = sum(1 for lv in LEVELS if dirs[lv] == 1)
        resonance_component = 25.0 * up_count
        shi_component = {1: 100.0, 0: 50.0, -1: 0.0}[dirs["势"]]
        ratio = strength["段"].ratio_prev_same
        if ratio is None:
            ratio_component = None
        else:
            base = clamp((float(ratio) - 0.5) / 1.0 * 100.0)
            ratio_component = base if strength["段"].direction >= 0 else (100.0 - base)
        momentum_component = (
            TechnicalDimension._momentum_component(strength["段"])
            + TechnicalDimension._momentum_component(strength["势"])
        ) / 2.0
        bull = sum(
            1
            for lv in LEVELS
            if levels[lv].valid and levels[lv].f > levels[lv].m > levels[lv].s
        ) / 4.0
        return {
            "resonance": clamp(resonance_component),
            "shi_direction": clamp(shi_component),
            "power_ratio_same": ratio_component,
            "power_momentum": clamp(momentum_component),
            "bull_alignment": clamp(bull * 100.0),
        }

    # ------------------------------------------------------------------
    @staticmethod
    def _signals(
        levels: Dict[str, LevelReading],
        dirs: Dict[str, int],
        strength: Dict[str, StrengthReading],
        profile: StrengthProfile,
        score: Optional[float],
        as_of: str,
    ) -> List[Signal]:
        signals: List[Signal] = []
        sig_strength = float(score) if score is not None else 50.0
        if profile.resonance == "四项同向" and profile.resonance_dir == 1:
            signals.append(
                Signal(
                    signal_id="technical.resonance.up",
                    dimension="technical",
                    direction=1,
                    strength=sig_strength,
                    confidence=0.7,
                    note="分型/笔/段/势四层同向向上",
                    as_of=as_of,
                )
            )
        elif profile.resonance == "四项同向" and profile.resonance_dir == -1:
            signals.append(
                Signal(
                    signal_id="technical.resonance.down",
                    dimension="technical",
                    direction=-1,
                    strength=sig_strength,
                    confidence=0.7,
                    note="分型/笔/段/势四层同向向下",
                    as_of=as_of,
                )
            )
        bull = sum(
            1 for lv in LEVELS if levels[lv].valid and levels[lv].f > levels[lv].m > levels[lv].s
        )
        if bull == 4:
            signals.append(
                Signal(
                    signal_id="technical.ma.bull_align",
                    dimension="technical",
                    direction=1,
                    strength=100.0,
                    confidence=0.6,
                    note="四层均线全部多头排列（F>M>S）",
                    as_of=as_of,
                )
            )
        for level in ("段", "势"):
            if "同向力度衰减" in strength[level].flags:
                signals.append(
                    Signal(
                        signal_id=f"technical.strength.weakening.{level}",
                        dimension="technical",
                        direction=strength[level].direction,
                        strength=sig_strength,
                        confidence=0.55,
                        note=f"{level}层同向力度衰减（规格阈值判定，基线口径）",
                        as_of=as_of,
                    )
                )
        if dirs["势"] == 1:
            signals.append(
                Signal(
                    signal_id="technical.shi.up",
                    dimension="technical",
                    direction=1,
                    strength=sig_strength,
                    confidence=0.6,
                    note="势向上（慢线基准最大的一层）",
                    as_of=as_of,
                )
            )
        elif dirs["势"] == -1:
            signals.append(
                Signal(
                    signal_id="technical.shi.down",
                    dimension="technical",
                    direction=-1,
                    strength=sig_strength,
                    confidence=0.6,
                    note="势向下（慢线基准最大的一层）",
                    as_of=as_of,
                )
            )
        return signals


__all__ = ["TechnicalDimension", "DEFAULT_PARAMS", "resolve_params"]
