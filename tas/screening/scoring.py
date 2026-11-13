"""评分与排序：把维度分与截面因子分合成 0–100 综合分，并给出可复现的排名。

算法口径（写死在代码里，规格只给权重；以后迭代必须向后兼容）：

1. 只对 ``rejected_by`` 为空的候选评分；
2. **维度分**：``coverage = Σ w_d(有分) / Σ w_d(启用)``；
   低于 ``spec.scoring.min_dimension_coverage`` → 候选不评分，``rejected_by`` 追加
   ``scoring.coverage``（降级可见）；
3. **注册因子**：对每个有效候选 ``factor.compute(candidate)``，按因子方向做截面分位
   （0–1，见 :func:`tas.factors.normalize.percentile_rank`）；有效样本 < 3 时该因子整体缺失；
4. **综合分**：``score = (Σ_d w_d·score_d + Σ_f w_f·100·p_f) / (Σ w)``，
   分母为参与本次评分的权重和；**缺失分项按权重重新归一**（与
   ``tas.dimensions.base.weighted_score`` 口径一致），全缺失 → ``score=None``；
5. **排序**：score 降序，``None`` 最后；并列按 ``instrument.key`` 升序（可复现）；
6. 写回 ``candidate.score`` / ``candidate.rank`` / ``candidate.factors``
   （扁平，key = 注册因子 id，value = 截面分位 0–1）。

因子计算异常一律按缺失处理（不中断整批），并把错误记进候选 ``meta["factor_errors"]``。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from ..contracts import Candidate, SpecError
from ..factors.normalize import percentile_rank
from .spec import SelectionSpec

#: 覆盖不足时写入 rejected_by 的规则 id
COVERAGE_RULE_ID = "scoring.coverage"

#: 没有任何可用分项时写入 rejected_by 的规则 id
NO_COMPONENTS_RULE_ID = "scoring.no_components"


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


def _resolve_factor_registry(factor_registry: Any) -> Any:
    if factor_registry is not None:
        return factor_registry
    from ..registry import FACTORS  # 延迟 import：测试注入局部 Registry 时不碰全局实例

    return FACTORS


def _registry_get(registry: Any, key: str) -> Any:
    """从 Registry 取插件；非 Registry 对象兼容 ``maybe``/``get``/``[]``。"""
    maybe = getattr(registry, "maybe", None)
    if callable(maybe):
        return maybe(key)
    getter = getattr(registry, "get", None)
    if callable(getter):
        try:
            return getter(key)
        except Exception:  # noqa: BLE001 - 取不到由调用方处理
            return None
    try:
        return registry[key]
    except Exception:  # noqa: BLE001
        return None


def _registry_keys(registry: Any) -> List[str]:
    keys = getattr(registry, "keys", None)
    if callable(keys):
        try:
            return sorted(str(key) for key in keys())
        except Exception:  # noqa: BLE001
            return []
    return []


def _load_reasons(candidate: Candidate) -> Dict[str, str]:
    meta = candidate.meta if isinstance(candidate.meta, dict) else {}
    reasons = meta.get("filter_reasons")
    return reasons if isinstance(reasons, dict) else {}


def _append_reject(candidate: Candidate, rule_id: str, reason: str) -> None:
    if rule_id not in candidate.rejected_by:
        candidate.rejected_by.append(rule_id)
    reasons = candidate.meta.setdefault("filter_reasons", {})
    reasons.setdefault(rule_id, reason)


# ---------------------------------------------------------------------------
# 评分主流程
# ---------------------------------------------------------------------------
def score_candidates(
    candidates: Sequence[Candidate],
    spec: SelectionSpec,
    *,
    factor_registry=None,
) -> List[Candidate]:
    """按规格给候选评分并排序；返回**全部**候选（已评分在前、未评分/被拒在后）。"""
    items: List[Candidate] = list(candidates)
    registry = _resolve_factor_registry(factor_registry)
    label = spec.source_path or spec.spec_id

    # -- 权重与启用维度 -----------------------------------------------------
    enabled_dims = [dim_id for dim_id, item in spec.dimensions.items() if item.enabled]
    weights: Dict[str, float] = {}
    for dim_id, weight in (spec.scoring.dimension_weights or {}).items():
        number = _finite(weight)
        if number is None or number < 0.0:
            raise SpecError(f"选股规格 {label} 字段 scoring.dimension_weights.{dim_id}：权重非法：{weight!r}")
        weights[dim_id] = number
    for dim_id in enabled_dims:
        if dim_id not in weights:
            raise SpecError(
                f"选股规格 {label} 字段 scoring.dimension_weights：启用维度 {dim_id!r} 缺少权重"
            )
    enabled_weight = sum(weights[dim_id] for dim_id in enabled_dims)

    # -- 因子权重与注册表 ---------------------------------------------------
    factor_weights: Dict[str, float] = {}
    for factor_id, weight in (spec.scoring.factor_weights or {}).items():
        number = _finite(weight)
        if number is None or number < 0.0:
            raise SpecError(f"选股规格 {label} 字段 scoring.factor_weights.{factor_id}：权重非法：{weight!r}")
        if number > 0.0:
            factor_weights[factor_id] = number
    factors: Dict[str, Any] = {}
    for factor_id in sorted(factor_weights):
        factor = _registry_get(registry, factor_id)
        if factor is None:
            raise SpecError(
                f"选股规格 {label} 字段 scoring.factor_weights.{factor_id}："
                f"因子 {factor_id!r} 未注册；已注册因子：{_registry_keys(registry)}"
            )
        factors[factor_id] = factor

    # -- 1) 维度分与覆盖率 ---------------------------------------------------
    eligible: List[Candidate] = [candidate for candidate in items if not candidate.rejected_by]
    dimension_scores: Dict[str, Dict[str, float]] = {}
    scorable: List[Candidate] = []
    min_coverage = float(spec.scoring.min_dimension_coverage or 0.0)
    for candidate in eligible:
        scores: Dict[str, float] = {}
        present_weight = 0.0
        for dim_id in enabled_dims:
            weight = weights.get(dim_id, 0.0)
            if weight <= 0.0:
                continue
            result = candidate.dimensions.get(dim_id)
            if result is None or not result.ok:
                continue
            value = _finite(result.score)
            if value is None:
                continue
            scores[dim_id] = _clamp(value)
            present_weight += weight
        coverage = (present_weight / enabled_weight) if enabled_weight > 0.0 else 1.0
        if enabled_weight > 0.0 and coverage + 1e-12 < min_coverage:
            _append_reject(
                candidate,
                COVERAGE_RULE_ID,
                f"维度覆盖不足：{coverage:.2f} < 下限 {min_coverage:.2f}"
                f"（有分维度 {sorted(scores)}）",
            )
            continue
        candidate.meta.setdefault("scoring", {})["dimension_coverage"] = round(coverage, 6)
        dimension_scores[candidate.instrument.key] = scores
        scorable.append(candidate)

    # -- 2) 因子截面分位 -----------------------------------------------------
    factor_percentiles: Dict[str, Dict[str, Optional[float]]] = {}
    for factor_id in sorted(factors):
        factor = factors[factor_id]
        values: Dict[str, Optional[float]] = {}
        for candidate in scorable:
            raw: Any = None
            try:
                raw = factor.compute(candidate)
            except Exception as exc:  # noqa: BLE001 - 单因子失败按缺失处理，不中断整批
                raw = None
                errors = candidate.meta.setdefault("factor_errors", [])
                if isinstance(errors, list):
                    errors.append(f"{factor_id}: {type(exc).__name__}: {exc}")
            values[candidate.instrument.key] = _finite(raw)
        direction = int(getattr(factor, "direction", 1) or 0)
        if direction not in (-1, 0, 1):
            direction = 1
        factor_percentiles[factor_id] = percentile_rank(values, higher_is_better=(direction >= 0))

    # -- 3) 综合分 -----------------------------------------------------------
    scored: List[Candidate] = []
    unscored: List[Candidate] = []
    for candidate in scorable:
        key = candidate.instrument.key
        numerator = 0.0
        denominator = 0.0
        flat: Dict[str, float] = {}
        scores = dimension_scores.get(key, {})
        for dim_id in sorted(scores):
            weight = weights.get(dim_id, 0.0)
            if weight <= 0.0:
                continue
            numerator += weight * scores[dim_id]
            denominator += weight
        for factor_id in sorted(factor_percentiles):
            percentile = factor_percentiles[factor_id].get(key)
            if percentile is None:
                continue
            weight = factor_weights[factor_id]
            numerator += weight * 100.0 * float(percentile)
            denominator += weight
            flat[factor_id] = float(percentile)
        candidate.factors = flat
        if denominator <= 0.0:
            candidate.score = None
            unscored.append(candidate)
            continue
        candidate.score = _clamp(numerator / denominator)
        scored.append(candidate)

    # -- 4) 排序（并列按 instrument.key 升序） ------------------------------
    scored.sort(key=lambda cand: (-float(cand.score), cand.instrument.key))
    for index, candidate in enumerate(scored, start=1):
        candidate.rank = index
    unscored.sort(key=lambda cand: cand.instrument.key)
    for candidate in unscored:
        candidate.rank = None

    rejected: List[Candidate] = [candidate for candidate in items if candidate.rejected_by]
    rejected.sort(key=lambda cand: cand.instrument.key)
    return scored + unscored + rejected


__all__ = ["COVERAGE_RULE_ID", "NO_COMPONENTS_RULE_ID", "score_candidates"]
