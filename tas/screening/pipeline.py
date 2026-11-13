"""选股管线：取数 → 维度分析 → 硬过滤 → 评分排序 → 选择 → 运行清单。

两条入口：

- :func:`analyze_instruments`：对一批标的做“取数 + 维度分析”，产出 ``Candidate``。
  单标的取数失败或维度异常**不中断整批**，失败原因写进候选 meta / degraded；
- :func:`run_screening`：按 :class:`~tas.screening.spec.SelectionSpec` 跑完整选股，
  产出 :class:`~tas.contracts.results.ScreenResult` + :class:`~tas.contracts.results.RunManifest`。

依赖纪律：

- 只通过入参 ``hub``（``ProviderHubProtocol``）取数，不 import engine/report；
- 选股池默认走 ``tas.data.universe.load_universe``，但**函数内延迟 import**，
  并允许 ``universe_loader`` 注入（测试离线、data 层并行开发时互不阻塞）；
- 注册表（维度/因子/规则）一律可注入，默认取 ``tas.registry`` 的全局实例；
- 确定性：无随机数；排序并列按 ``instrument.key``；``now`` 固定时运行清单可字节复现。
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..contracts import (
    BarFrame,
    Candidate,
    Capability,
    DimensionResult,
    DimensionStatus,
    Instrument,
    RunManifest,
    ScreenResult,
    SpecError,
    code_fingerprint,
    sha256_json,
    sha256_text,
)
from ..dimensions.base import DimensionContext
from ..version import CONTRACT_VERSION, SKILL_VERSION
from .rules import RuleOutcome
from .scoring import NO_COMPONENTS_RULE_ID, score_candidates
from .spec import SelectionSpec, validate_spec

#: 取数失败的 rejected 规则 id
DATA_ERROR_RULE_ID = "data.error"

#: 选择阶段的两个 rejected 规则 id
SELECT_TOP_N_RULE_ID = "select.top_n"
SELECT_MIN_SCORE_RULE_ID = "select.min_score"


# ---------------------------------------------------------------------------
# 默认注册表（延迟 import，测试可注入）
# ---------------------------------------------------------------------------
def _default_dimensions():
    from ..registry import DIMENSIONS

    return DIMENSIONS


def _default_factors():
    from ..registry import FACTORS

    return FACTORS


def _default_rules():
    from ..registry import RULES

    return RULES


def _registry_get(registry: Any, key: str) -> Any:
    maybe = getattr(registry, "maybe", None)
    if callable(maybe):
        return maybe(key)
    getter = getattr(registry, "get", None)
    if callable(getter):
        try:
            return getter(key)
        except Exception:  # noqa: BLE001
            return None
    return None


def _unique_append(bucket: List[str], message: str) -> None:
    if message and message not in bucket:
        bucket.append(message)


# ---------------------------------------------------------------------------
# 取数
# ---------------------------------------------------------------------------
def _safe_get_bars(
    hub: Any,
    instrument: Instrument,
    *,
    start: str,
    end: Optional[str],
    adjust: str,
) -> Any:
    """取单标的行情；异常作为返回值（不抛出），保证整批不中断。"""
    try:
        return hub.get_bars(instrument, start=start, end=end, adjust=adjust)
    except Exception as exc:  # noqa: BLE001 - 单标的失败隔离
        return exc


def _fetch_bars(
    hub: Any,
    instruments: Sequence[Instrument],
    *,
    start: str,
    as_of: str,
    adjust: str,
    workers: int,
) -> Dict[str, Any]:
    """批量取数：``{instrument.key: BarFrame | Exception}``，输出顺序无关、结果齐全。

    若 hub 提供 ``fetch_many``（DataFeed 门面）则优先用；否则逐标的 ``hub.get_bars``，
    并发数来自规格（``workers``）。并发不改变结果与顺序。
    """
    results: Dict[str, Any] = {}
    end = as_of or None
    fetch_many = getattr(hub, "fetch_many", None)
    if callable(fetch_many) and instruments:
        try:
            raw = fetch_many(
                list(instruments), start=start, end=end, as_of=as_of or None, workers=workers
            )
        except TypeError:
            raw = None
        except Exception:  # noqa: BLE001 - 门面失败退回逐标的取数
            raw = None
        if isinstance(raw, Mapping):
            for instrument in instruments:
                if instrument.key in raw:
                    results[instrument.key] = raw[instrument.key]
    missing = [instrument for instrument in instruments if instrument.key not in results]
    if not missing:
        return results
    pool_size = min(max(1, int(workers or 1)), len(missing))
    if pool_size <= 1:
        for instrument in missing:
            results[instrument.key] = _safe_get_bars(
                hub, instrument, start=start, end=end, adjust=adjust
            )
        return results
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=pool_size) as pool:
        futures = {
            pool.submit(
                _safe_get_bars, hub, instrument, start=start, end=end, adjust=adjust
            ): instrument
            for instrument in missing
        }
        for future, instrument in futures.items():
            results[instrument.key] = future.result()
    return results


# ---------------------------------------------------------------------------
# Candidate.meta 约定（规则/报告都依赖）
# ---------------------------------------------------------------------------
def _base_meta(adjust: str, as_of: str) -> Dict[str, Any]:
    return {
        "bars": 0,
        "first_date": "",
        "last_date": "",
        "close": None,
        "source": "",
        "adjust": adjust,
        "as_of": as_of,
        "data_synthetic": False,
        "dimension_status": {},
        "filter_reasons": {},
    }


def _fill_meta_from_bars(candidate: Candidate, bars: BarFrame, *, adjust: str, as_of: str) -> None:
    meta = candidate.meta
    meta["bars"] = int(len(bars))
    meta["first_date"] = bars.first_date
    meta["last_date"] = bars.last_date
    try:
        meta["close"] = float(bars.close[-1]) if len(bars) else None
    except Exception:  # noqa: BLE001 - 读收盘价失败按缺失处理，不给假值
        meta["close"] = None
    meta["source"] = str(getattr(bars, "source", "") or "")
    meta["adjust"] = str(getattr(bars, "adjust", adjust) or adjust)
    meta["as_of"] = str(getattr(bars, "as_of", "") or as_of)
    bars_meta = getattr(bars, "meta", None)
    synthetic = bool(bars_meta.get("synthetic")) if isinstance(bars_meta, Mapping) else False
    meta["data_synthetic"] = synthetic or meta["source"] == "synthetic"


def _dimension_manifest(dim: Any) -> Dict[str, Any]:
    manifest = getattr(dim, "manifest", None)
    if callable(manifest):
        try:
            data = manifest()
            return dict(data) if isinstance(data, Mapping) else {}
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _error_result(dim: Any, dim_id: str, as_of: str, message: str) -> DimensionResult:
    return DimensionResult(
        dimension=dim_id,
        version=str(getattr(dim, "version", "0.0.0") or "0.0.0"),
        status=DimensionStatus.ERROR,
        as_of=as_of,
        degraded=[message],
        meta=_dimension_manifest(dim),
    )


def _unsupported_result(
    dim: Any, dim_id: str, as_of: str, reasons: Sequence[str]
) -> DimensionResult:
    return DimensionResult(
        dimension=dim_id,
        version=str(getattr(dim, "version", "0.0.0") or "0.0.0"),
        status=DimensionStatus.UNSUPPORTED,
        as_of=as_of,
        degraded=list(reasons),
        meta=_dimension_manifest(dim),
    )


# ---------------------------------------------------------------------------
# 单标的：取数 + 维度分析
# ---------------------------------------------------------------------------
def _analyze_one(
    instrument: Instrument,
    bars_item: Any,
    dimension_configs: Mapping[str, Mapping[str, Any]],
    enabled: Sequence[str],
    registry: Any,
    hub: Any,
    *,
    as_of: str,
    start: str,
    adjust: str,
) -> Candidate:
    """单标的流水：填 meta → 逐维度分析；任何异常都降级但不向外抛。"""
    candidate = Candidate(instrument=instrument, meta=_base_meta(adjust, as_of))
    degraded: List[str] = []
    if isinstance(bars_item, Exception):
        message = f"{type(bars_item).__name__}: {bars_item}"
        candidate.meta["data_error"] = message
        candidate.meta["filter_reasons"][DATA_ERROR_RULE_ID] = f"取数失败：{message}"
        candidate.rejected_by.append(DATA_ERROR_RULE_ID)
        degraded.append(f"{DATA_ERROR_RULE_ID}: {instrument.key} {message}")
        candidate.meta["degraded"] = degraded
        return candidate
    bars = bars_item
    if not isinstance(bars, BarFrame):
        message = f"取数结果不是 BarFrame，收到 {type(bars).__name__}"
        candidate.meta["data_error"] = message
        candidate.meta["filter_reasons"][DATA_ERROR_RULE_ID] = message
        candidate.rejected_by.append(DATA_ERROR_RULE_ID)
        degraded.append(f"{DATA_ERROR_RULE_ID}: {instrument.key} {message}")
        candidate.meta["degraded"] = degraded
        return candidate
    if len(bars) == 0:
        message = "行情为空（0 根）"
        candidate.meta["data_error"] = message
        candidate.meta["filter_reasons"][DATA_ERROR_RULE_ID] = message
        candidate.rejected_by.append(DATA_ERROR_RULE_ID)
        degraded.append(f"{DATA_ERROR_RULE_ID}: {instrument.key} {message}")
        candidate.meta["degraded"] = degraded
        return candidate

    _fill_meta_from_bars(candidate, bars, adjust=adjust, as_of=as_of)
    shared: Dict[str, Any] = {}
    for dim_id in enabled:
        dim = _registry_get(registry, dim_id)
        if dim is None:
            candidate.meta["dimension_status"][dim_id] = DimensionStatus.UNSUPPORTED.value
            _unique_append(degraded, f"{dim_id}：维度未注册，已跳过")
            continue
        status = str(getattr(dim, "status", "available") or "available")
        if status == "planned":
            candidate.meta["dimension_status"][dim_id] = DimensionStatus.UNSUPPORTED.value
            _unique_append(degraded, f"{dim_id}：维度为 planned（未实现），已跳过且不参与评分")
            continue
        try:
            missing = dim.missing_capabilities(hub)
        except Exception:  # noqa: BLE001 - 能力查询失败按“无缺失”继续，分析内部自会降级
            missing = []
        if missing:
            result = _unsupported_result(
                dim, dim_id, as_of, [f"缺少数据能力：{'、'.join(str(item) for item in missing)}"]
            )
        else:
            context = DimensionContext(
                instrument=instrument,
                hub=hub,
                as_of=as_of,
                start=start,
                end=as_of or None,
                adjust=adjust,
                config=dict(dimension_configs.get(dim_id, {}) or {}),
                bars=bars,
                shared=shared,
            )
            try:
                result = dim.analyze(context)
            except Exception as exc:  # noqa: BLE001 - 单标的维度失败不拖垮整批
                result = _error_result(dim, dim_id, as_of, f"维度分析异常：{type(exc).__name__}: {exc}")
            if not isinstance(result, DimensionResult):
                result = _error_result(
                    dim,
                    dim_id,
                    as_of,
                    f"维度返回类型非法：{type(result).__name__}（应返回 DimensionResult）",
                )
        candidate.dimensions[dim_id] = result
        candidate.meta["dimension_status"][dim_id] = result.status.value
        for item in result.degraded or []:
            _unique_append(degraded, f"{dim_id}：{item}")
    if degraded:
        candidate.meta["degraded"] = degraded
    return candidate


def analyze_instruments(
    instruments: Sequence[Instrument],
    hub: Any,
    dimension_configs: Mapping[str, Mapping[str, Any]],
    *,
    as_of: str = "",
    start: str = "2018-01-01",
    adjust: str = "qfq",
    enabled: Sequence[str] = ("technical",),
    dimensions: Any = None,
    workers: int = 4,
) -> List[Candidate]:
    """对一批标的取数 + 维度分析；返回与 ``instruments`` 同序的候选列表。

    单标的失败（取数异常 / 维度抛错 / 能力缺失）都只降级该标的，不中断整批。
    """
    registry = dimensions if dimensions is not None else _default_dimensions()
    items: List[Instrument] = list(instruments)
    enabled_ids = [str(dim_id) for dim_id in enabled if str(dim_id)]
    configs = dict(dimension_configs or {})
    fetched = _fetch_bars(
        hub,
        items,
        start=start,
        as_of=as_of,
        adjust=adjust,
        workers=max(1, int(workers or 1)),
    )
    candidates: List[Candidate] = []
    for instrument in items:
        candidates.append(
            _analyze_one(
                instrument,
                fetched.get(instrument.key),
                configs,
                enabled_ids,
                registry,
                hub,
                as_of=as_of,
                start=start,
                adjust=adjust,
            )
        )
    return candidates


# ---------------------------------------------------------------------------
# 选股池 / 时间 / 选择
# ---------------------------------------------------------------------------
def _default_universe_loader(path: str, as_of: str = "") -> List[Instrument]:
    """默认选股池加载：**函数内**延迟 import ``tas.data.universe``（data 层可并行开发）。"""
    from ..data.universe import load_universe

    return list(load_universe(path, as_of=as_of))


def resolve_universe_path(spec: SelectionSpec) -> Path:
    """把规格里的选股池相对路径解析成实际路径（相对规格根）。"""
    raw = Path(spec.universe.path)
    if raw.is_absolute():
        return raw
    root = Path(spec.spec_root) if spec.spec_root else Path(__file__).resolve().parents[2]
    return root / raw


def _load_universe(spec: SelectionSpec, as_of: str, universe_loader) -> List[Instrument]:
    target = resolve_universe_path(spec)
    try:
        if universe_loader is not None:
            instruments = universe_loader(str(target))
        else:
            instruments = _default_universe_loader(str(target), as_of=as_of)
    except Exception as exc:  # noqa: BLE001 - 统一转成规格错误（带文件与原因）
        raise SpecError(
            f"选股规格 {spec.source_path or spec.spec_id} 字段 universe.path："
            f"选股池加载失败（{target}）：{type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(instruments, (list, tuple)):
        raise SpecError(
            f"选股规格 {spec.source_path or spec.spec_id} 字段 universe.path："
            f"选股池加载器必须返回标的列表，收到 {type(instruments).__name__}"
        )
    valid: List[Instrument] = []
    for index, instrument in enumerate(instruments):
        if not isinstance(instrument, Instrument):
            raise SpecError(
                f"选股规格 {spec.source_path or spec.spec_id} 字段 universe.path："
                f"第 {index} 个标的是 {type(instrument).__name__}，应为 Instrument"
            )
        valid.append(instrument)
    # 去重保序：同一 market:symbol 只分析一次
    seen = set()
    deduped: List[Instrument] = []
    for instrument in valid:
        if instrument.key in seen:
            continue
        seen.add(instrument.key)
        deduped.append(instrument)
    return deduped


def _resolve_now(now: Any) -> Tuple[str, str]:
    """解析 ``now`` → ``(启动时间 ISO 秒, 分析日 YYYY-MM-DD)``；非法格式抛 SpecError。"""
    if now is None or now == "":
        current = dt.datetime.now()
        return current.strftime("%Y-%m-%dT%H:%M:%S"), current.date().isoformat()
    if isinstance(now, dt.datetime):
        stamp = now.strftime("%Y-%m-%dT%H:%M:%S")
        return stamp, now.date().isoformat()
    if isinstance(now, dt.date):
        text = now.isoformat()
        return f"{text}T00:00:00", text
    text = str(now).strip()
    try:
        date_only = dt.date.fromisoformat(text)
    except ValueError:
        date_only = None
    if date_only is not None:
        return f"{date_only.isoformat()}T00:00:00", date_only.isoformat()
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SpecError(f"now 参数格式非法：{now!r}；应为 YYYY-MM-DD 或 ISO 日期时间") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S"), parsed.date().isoformat()


def _reject(candidate: Candidate, rule_id: str, reason: str) -> None:
    if rule_id not in candidate.rejected_by:
        candidate.rejected_by.append(rule_id)
    reasons = candidate.meta.setdefault("filter_reasons", {})
    reasons.setdefault(rule_id, reason)


def _apply_filters(candidates: Sequence[Candidate], spec: SelectionSpec, rules: Any, degraded: List[str]) -> None:
    """按规格顺序执行硬过滤；第一个失败即记录并停止该标的。"""
    for candidate in candidates:
        if candidate.rejected_by:
            continue  # 取数失败的标的已拒绝，不再执行过滤规则
        for filter_spec in spec.filters:
            rule = _registry_get(rules, filter_spec.rule_id)
            if rule is None:
                raise SpecError(
                    f"选股规格 {spec.source_path or spec.spec_id} 字段 filters："
                    f"规则 {filter_spec.rule_id!r} 未注册"
                )
            try:
                outcome = rule.evaluate(candidate, dict(filter_spec.params or {}))
            except SpecError:
                raise
            except Exception as exc:  # noqa: BLE001 - 规则异常按未通过处理，并让降级可见
                outcome = RuleOutcome(False, f"规则执行异常：{type(exc).__name__}: {exc}")
                _unique_append(
                    degraded,
                    f"{candidate.instrument.key}：规则 {filter_spec.rule_id} 执行异常，已按未通过处理：{exc}",
                )
            if not isinstance(outcome, RuleOutcome):
                outcome = RuleOutcome(False, f"规则返回类型非法：{type(outcome).__name__}")
                _unique_append(
                    degraded,
                    f"{candidate.instrument.key}：规则 {filter_spec.rule_id} 返回类型非法，已按未通过处理",
                )
            if outcome.passed:
                candidate.passed_rules.append(filter_spec.rule_id)
                continue
            _reject(candidate, filter_spec.rule_id, outcome.reason or "未通过")
            break


def _select(candidates: Sequence[Candidate], spec: SelectionSpec) -> Tuple[List[Candidate], List[Dict[str, Any]]]:
    """Top N / 最低分选择；返回（入选列表, rejected 摘要列表）。"""
    top_n = int(spec.select.top_n)
    min_score = spec.select.min_score
    ranked = [candidate for candidate in candidates if not candidate.rejected_by and candidate.rank is not None]
    ranked.sort(key=lambda candidate: int(candidate.rank or 0))
    selected: List[Candidate] = []
    for candidate in ranked:
        assert candidate.score is not None  # rank 非空必然有分
        if min_score is not None and candidate.score < float(min_score):
            _reject(
                candidate,
                SELECT_MIN_SCORE_RULE_ID,
                f"综合分 {candidate.score:.2f} 低于下限 {float(min_score):.2f}",
            )
            continue
        if len(selected) >= top_n:
            _reject(
                candidate,
                SELECT_TOP_N_RULE_ID,
                f"排名第 {candidate.rank}，未进入 Top {top_n}",
            )
            continue
        selected.append(candidate)
    # 没有任何可用分项（权重/数据不足）而完全没能评分的标的
    for candidate in candidates:
        if candidate.rejected_by or candidate.rank is not None:
            continue
        _reject(candidate, NO_COMPONENTS_RULE_ID, "没有任何可用分项（权重或数据不足），无法评分")
    rejected: List[Dict[str, Any]] = []
    for candidate in candidates:
        if any(candidate is chosen for chosen in selected):
            continue
        if not candidate.rejected_by:
            continue
        rule_id = candidate.rejected_by[0]
        reason = ""
        reasons = candidate.meta.get("filter_reasons")
        if isinstance(reasons, dict):
            reason = str(reasons.get(rule_id, "") or "")
        rejected.append(
            {
                "key": candidate.instrument.key,
                "symbol": candidate.instrument.symbol,
                "name": candidate.instrument.name,
                "market": candidate.instrument.market.value,
                "rule_id": rule_id,
                "reason": reason or "未通过",
                "score": candidate.score,
                "rank": candidate.rank,
            }
        )
    return selected, rejected


# ---------------------------------------------------------------------------
# 运行清单
# ---------------------------------------------------------------------------
def _build_manifest(
    spec: SelectionSpec,
    candidates: Sequence[Candidate],
    *,
    as_of: str,
    started_at: str,
    finished_at: str,
    dimensions: Any,
    factors: Any,
    rules: Any,
    run_dims: Sequence[str],
    degraded: Sequence[str],
) -> RunManifest:
    used_sources = sorted(
        {
            str(candidate.meta.get("source", "") or "")
            for candidate in candidates
            if candidate.meta.get("source")
        }
    )
    capabilities = {Capability.BARS.value}
    dimension_versions: Dict[str, str] = {}
    for dim_id in run_dims:
        dim = _registry_get(dimensions, dim_id)
        if dim is None:
            continue
        dimension_versions[dim_id] = str(getattr(dim, "version", "") or "")
        for capability in getattr(dim, "required_capabilities", ()) or ():
            capabilities.add(getattr(capability, "value", str(capability)))
    factor_versions: Dict[str, str] = {}
    for factor_id, weight in (spec.scoring.factor_weights or {}).items():
        if float(weight) <= 0.0:
            continue
        factor = _registry_get(factors, factor_id)
        if factor is not None:
            factor_versions[factor_id] = str(getattr(factor, "version", "") or "")
    rule_versions: Dict[str, str] = {}
    for filter_spec in spec.filters:
        rule = _registry_get(rules, filter_spec.rule_id)
        if rule is not None:
            rule_versions[filter_spec.rule_id] = str(getattr(rule, "version", "") or "")
    data_items = [
        {
            "key": candidate.instrument.key,
            "last_date": str(candidate.meta.get("last_date", "") or ""),
            "bars": int(candidate.meta.get("bars") or 0),
        }
        for candidate in candidates
    ]
    data_items.sort(key=lambda item: item["key"])
    data_fingerprint = sha256_json(data_items)
    import tas as _tas_package  # 延迟 import，避免与 tas/__init__ 形成循环

    package_dir = Path(_tas_package.__file__).resolve().parent
    stamp = started_at.replace("-", "").replace(":", "")
    spec_key = spec.source_path or spec.spec_id
    run_id = f"screen-{stamp}-{sha256_text(spec_key or 'selection')[:6]}"
    return RunManifest(
        run_id=run_id,
        started_at=started_at,
        finished_at=finished_at,
        as_of=as_of,
        skill_version=SKILL_VERSION,
        contract_version=CONTRACT_VERSION,
        spec_id=spec.spec_id,
        spec_version=spec.spec_version,
        dimension_versions=dimension_versions,
        factor_versions=factor_versions,
        rule_versions=rule_versions,
        capabilities_used=tuple(sorted(capabilities)),
        data_sources=tuple(used_sources),
        code_fingerprint=code_fingerprint(str(package_dir)),
        data_fingerprint=data_fingerprint,
        degraded=tuple(degraded),
        notes=tuple(spec.notes),
    )


# ---------------------------------------------------------------------------
# 选股主流程
# ---------------------------------------------------------------------------
def run_screening(
    spec: SelectionSpec,
    hub: Any,
    *,
    dimensions: Any = None,
    factors: Any = None,
    rules: Any = None,
    workers: Optional[int] = None,
    now: Any = None,
    universe_loader=None,
) -> ScreenResult:
    """按选股规格跑完整管线，返回 ``ScreenResult``（含完整 ``RunManifest``）。

    阶段顺序固定：校验 → 取池 → 取数 → 维度分析 → 硬过滤 → 评分排序 → 选择 → 汇总。
    单个标的失败不中断整批；planned 维度跳过并写入 ``degraded``（不静默）。
    """
    started_at, start_date = _resolve_now(now)
    as_of = str(spec.data.as_of or start_date)
    dim_registry = dimensions if dimensions is not None else _default_dimensions()
    factor_registry = factors if factors is not None else _default_factors()
    rule_registry = rules if rules is not None else _default_rules()

    # 1) 校验：规则/维度/因子注册表存在性、规格版本、planned 维度警告
    degraded: List[str] = []
    warnings = validate_spec(
        spec, dimensions=dim_registry, factors=factor_registry, rules=rule_registry
    )
    for warning in list(spec.warnings) + list(warnings):
        _unique_append(degraded, warning)

    enabled_specs = [
        (dim_id, item) for dim_id, item in spec.dimensions.items() if item.enabled
    ]
    run_dims = [
        dim_id
        for dim_id, _item in enabled_specs
        if str(getattr(_registry_get(dim_registry, dim_id), "status", "available") or "available")
        != "planned"
    ]

    # 2) 取池
    instruments = _load_universe(spec, as_of, universe_loader)

    # 3) 取数 + 4) 维度分析（单标的失败隔离在 analyze_instruments 内）
    dimension_configs = {
        dim_id: dict(item.config or {}) for dim_id, item in enabled_specs
    }
    try:
        candidates = analyze_instruments(
            instruments,
            hub,
            dimension_configs,
            as_of=as_of,
            start=spec.data.start,
            adjust=spec.data.adjust,
            enabled=run_dims,
            dimensions=dim_registry,
            workers=int(workers if workers is not None else spec.data.workers or 4),
        )
    except SpecError:
        raise
    except Exception as exc:  # noqa: BLE001 - 管线级异常要带中文上下文
        raise SpecError(
            f"选股规格 {spec.source_path or spec.spec_id}：分析阶段失败：{type(exc).__name__}: {exc}"
        ) from exc
    for candidate in candidates:
        for item in candidate.meta.get("degraded", []) or []:
            _unique_append(degraded, str(item))
    # planned 维度虽然被跳过，也要在候选 meta 的维度状态里可见（unsupported）
    planned_dims = [dim_id for dim_id, _item in enabled_specs if dim_id not in run_dims]
    for dim_id in planned_dims:
        for candidate in candidates:
            status_map = candidate.meta.setdefault("dimension_status", {})
            status_map.setdefault(dim_id, DimensionStatus.UNSUPPORTED.value)

    # 5) 硬过滤
    _apply_filters(candidates, spec, rule_registry, degraded)

    # 6) 评分排序
    score_candidates(candidates, spec, factor_registry=factor_registry)
    for candidate in candidates:
        for item in candidate.meta.get("factor_errors", []) or []:
            _unique_append(degraded, f"{candidate.instrument.key}：{item}")

    # 7) 选择
    selected, rejected = _select(candidates, spec)

    # 8) 汇总（ScreenResult + RunManifest）
    analyzed = sum(1 for candidate in candidates if not candidate.meta.get("data_error"))
    finished_at = started_at if now is not None and now != "" else dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    manifest = _build_manifest(
        spec,
        candidates,
        as_of=as_of,
        started_at=started_at,
        finished_at=finished_at,
        dimensions=dim_registry,
        factors=factor_registry,
        rules=rule_registry,
        run_dims=run_dims,
        degraded=degraded,
    )
    return ScreenResult(
        spec_id=spec.spec_id,
        spec_version=spec.spec_version,
        as_of=as_of,
        universe_size=len(instruments),
        analyzed=analyzed,
        selected=selected,
        rejected=rejected,
        degraded=list(degraded),
        manifest=manifest,
    )


__all__ = [
    "DATA_ERROR_RULE_ID",
    "SELECT_TOP_N_RULE_ID",
    "SELECT_MIN_SCORE_RULE_ID",
    "analyze_instruments",
    "run_screening",
    "resolve_universe_path",
]
