"""声明式选股规格：加载、校验与描述。

原则：**规格（JSON）是数据，代码是引擎**。迭代“选股要求 / 权重 / 阈值”只改 ``spec/``，
不改代码；代码只负责把规格解析成冻结数据类、做严格校验，并在运行清单里如实记录。

三份规格各司其职：

- ``spec/selection/*.json``：选股总规格（选股池、数据参数、维度开关与权重、过滤规则、
  评分权重、选择规则）→ :class:`SelectionSpec`
- ``spec/technical/*.json``：技术面维度参数（均线组、评分分项权重）→ :func:`load_technical_spec`
- ``spec/strength/*.json``：力度比较阈值 → :func:`load_strength_spec`

所有非法输入一律抛 :class:`~tas.contracts.errors.SpecError`，中文信息里带
**文件路径 + 字段路径**，便于用户直接改 JSON。
"""
from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from ..contracts import SpecError, to_jsonable
from ..version import SPEC_API_VERSION

#: 仓库根：默认规格根目录（``tas/screening/spec.py`` 的上两级）
REPO_ROOT = Path(__file__).resolve().parents[2]

#: 选股规格允许的顶层键
SELECTION_KEYS = frozenset(
    {
        "spec_id",
        "spec_version",
        "status",
        "description",
        "universe",
        "data",
        "dimensions",
        "filters",
        "scoring",
        "select",
        "notes",
    }
)
UNIVERSE_KEYS = frozenset({"path", "source"})
DATA_KEYS = frozenset({"start", "adjust", "min_bars", "as_of", "workers"})
DIMENSION_KEYS = frozenset({"enabled", "spec"})
FILTER_KEYS = frozenset({"id", "params"})
SCORING_KEYS = frozenset({"policy", "dimension_weights", "factor_weights", "min_dimension_coverage"})
SELECT_KEYS = frozenset({"top_n", "min_score"})

#: 维度规格文件 / 力度规格文件的通用顶层键
DIMENSION_SPEC_KEYS = frozenset({"spec_id", "spec_version", "status", "description", "params", "notes"})

#: 技术面维度参数允许的键（``spec/technical/default.json`` 的 params）
TECHNICAL_PARAM_KEYS = frozenset({"group_set", "N", "start", "min_bars", "strength_spec", "score"})
TECHNICAL_SCORE_KEYS = frozenset({"method", "weights", "component_range"})

#: 力度参数允许的键（``spec/strength/default.json`` 的 params）
STRENGTH_PARAM_KEYS = frozenset(
    {
        "normalization",
        "weak_ratio",
        "strong_ratio",
        "very_weak_ratio",
        "very_strong_ratio",
        "flat_eps",
        "momentum_eps",
        "min_segment_bars",
        "state_labels",
    }
)

#: 当前支持的评分策略（以后加分支必须向后兼容）
SUPPORTED_POLICIES = ("weighted_dimension_score",)

#: 均线组名
GROUP_SETS = ("第1组", "第2组", "第3组")


# ---------------------------------------------------------------------------
# 数据类（全部 as_dict() 可 JSON 化，进运行清单）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FilterSpec:
    """一条硬过滤规则：``rule_id`` + 参数。"""

    rule_id: str
    params: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass(frozen=True)
class DimensionSpec:
    """一个维度的开关与配置。

    ``config`` 是**已解析好的参数字典**（相对路径的 ``*_spec`` 已内联成 dict），
    维度实现可直接使用；``spec_path`` 保留原文件路径便于追溯。
    """

    dimension_id: str
    enabled: bool = False
    spec_path: Optional[str] = None
    config: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass(frozen=True)
class UniverseSpec:
    """选股池来源。``source`` 预留 ``file`` / 以后的 ``index`` 成分供应方。"""

    path: str = ""
    source: str = "file"

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass(frozen=True)
class DataSpec:
    """取数参数（PIT：``as_of`` 之后的数据不取）。"""

    start: str = "2018-01-01"
    adjust: str = "qfq"
    min_bars: int = 30
    as_of: Optional[str] = None
    workers: int = 4

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass(frozen=True)
class ScoringSpec:
    """评分参数：只给权重与覆盖下限，算法口径写在代码里（向后兼容迭代）。"""

    policy: str = "weighted_dimension_score"
    dimension_weights: Dict[str, float] = field(default_factory=dict)
    factor_weights: Dict[str, float] = field(default_factory=dict)
    min_dimension_coverage: float = 0.0

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass(frozen=True)
class SelectSpec:
    """选择规则：Top N 与最低分。"""

    top_n: int = 20
    min_score: Optional[float] = None

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)


@dataclass(frozen=True)
class SelectionSpec:
    """一份完整选股规格（冻结、可 JSON 化）。

    ``warnings`` 在加载期产生（例如 planned 维度被启用），管线会把它写进
    ``ScreenResult.degraded``——降级必须可见，不许静默。
    """

    spec_id: str
    spec_version: int
    status: str
    description: str
    universe: UniverseSpec
    data: DataSpec
    dimensions: Dict[str, DimensionSpec]
    filters: Tuple[FilterSpec, ...]
    scoring: ScoringSpec
    select: SelectSpec
    source_path: str = ""
    spec_root: str = ""
    notes: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()

    def as_dict(self) -> Dict[str, Any]:
        return to_jsonable(self)

    # -- 便捷读取 -----------------------------------------------------------
    def enabled_dimensions(self) -> List[str]:
        return [dim_id for dim_id, item in self.dimensions.items() if item.enabled]

    def dimension_configs(self) -> Dict[str, Dict[str, Any]]:
        """``{dimension_id: config}``，只含规格里出现的维度（含未启用的）。"""
        return {dim_id: dict(item.config or {}) for dim_id, item in self.dimensions.items()}


# ---------------------------------------------------------------------------
# 校验小工具
# ---------------------------------------------------------------------------
def _err(source: str, path: str, message: str) -> SpecError:
    location = f"字段 {path}" if path else "顶层"
    return SpecError(f"规格文件 {source} {location}：{message}")


def _display(path: Path, root: Path) -> str:
    """文件路径展示：优先相对仓库根（可复现、短），否则绝对路径。"""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _resolve_source(path: str | Path, root: Path) -> Path:
    """把用户给的规格路径解析成实际文件（相对路径按仓库根解析）。"""
    raw = Path(path)
    candidates = [raw] if raw.is_absolute() else [root / raw, Path.cwd() / raw]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    tried = "、".join(str(item) for item in candidates)
    raise SpecError(f"规格文件不存在：{path}（尝试：{tried}）")


def _resolve_reference(
    value: str | Path,
    *,
    root: Path,
    origin: Path,
    source: str,
    path: str,
) -> Path:
    """解析规格内的相对引用（先相对规格根，再相对引用者所在目录）。"""
    raw = Path(value)
    candidates: List[Path] = [raw] if raw.is_absolute() else [root / raw, origin / raw]
    seen = set()
    uniq: List[Path] = []
    for candidate in candidates:
        key = str(candidate)
        if key not in seen:
            seen.add(key)
            uniq.append(candidate)
    for candidate in uniq:
        if candidate.is_file():
            return candidate.resolve()
    tried = "、".join(str(item) for item in uniq)
    raise _err(source, path, f"引用的文件不存在：{value}（尝试：{tried}）")


def _read_json(path: Path, display: str) -> Dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SpecError(f"规格文件 {display} 读取失败：{exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SpecError(f"规格文件 {display} 不是合法 JSON：第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}") from exc
    if not isinstance(data, dict):
        raise SpecError(f"规格文件 {display} 顶层必须是 JSON 对象，收到 {type(data).__name__}")
    return data


def _mapping(value: Any, source: str, path: str) -> Dict[str, Any]:
    if not isinstance(value, Mapping):
        raise _err(source, path, f"必须是 JSON 对象，收到 {type(value).__name__}")
    return dict(value)


def _check_unknown(mapping: Mapping[str, Any], allowed: frozenset, source: str, path: str) -> None:
    extra = sorted(str(key) for key in mapping if key not in allowed)
    if extra:
        raise _err(source, path, f"未知键 {extra}；允许的键：{sorted(allowed)}")


def _require_present(mapping: Mapping[str, Any], key: str, source: str, path: str) -> None:
    if key not in mapping:
        raise _err(source, f"{path}.{key}" if path else key, "缺少必填键")


def _str_field(
    mapping: Mapping[str, Any],
    key: str,
    source: str,
    path: str,
    *,
    default: Optional[str] = None,
    allow_empty: bool = False,
) -> str:
    full = f"{path}.{key}" if path else key
    if key not in mapping:
        if default is None:
            raise _err(source, full, "缺少必填键")
        return default
    value = mapping[key]
    if not isinstance(value, str):
        raise _err(source, full, f"必须是字符串，收到 {type(value).__name__}")
    text = value.strip()
    if not text and not allow_empty:
        raise _err(source, full, "不能为空字符串")
    return text


def _int_field(
    mapping: Mapping[str, Any],
    key: str,
    source: str,
    path: str,
    *,
    default: Optional[int] = None,
    minimum: Optional[int] = None,
    maximum: Optional[int] = None,
) -> int:
    full = f"{path}.{key}" if path else key
    if key not in mapping:
        if default is None:
            raise _err(source, full, "缺少必填键")
        return default
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise _err(source, full, f"必须是整数，收到 {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise _err(source, full, f"必须 >= {minimum}，收到 {value}")
    if maximum is not None and value > maximum:
        raise _err(source, full, f"必须 <= {maximum}，收到 {value}")
    return value


def _number_field(
    mapping: Mapping[str, Any],
    key: str,
    source: str,
    path: str,
    *,
    default: Optional[float] = None,
    minimum: Optional[float] = None,
    maximum: Optional[float] = None,
) -> float:
    full = f"{path}.{key}" if path else key
    if key not in mapping:
        if default is None:
            raise _err(source, full, "缺少必填键")
        return float(default)
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _err(source, full, f"必须是数值，收到 {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise _err(source, full, "必须是有限数值（不支持 NaN / inf）")
    if minimum is not None and number < minimum:
        raise _err(source, full, f"必须 >= {minimum}，收到 {number}")
    if maximum is not None and number > maximum:
        raise _err(source, full, f"必须 <= {maximum}，收到 {number}")
    return number


def _bool_field(mapping: Mapping[str, Any], key: str, source: str, path: str, *, default: bool = False) -> bool:
    full = f"{path}.{key}" if path else key
    if key not in mapping:
        return default
    value = mapping[key]
    if not isinstance(value, bool):
        raise _err(source, full, f"必须是 true/false，收到 {type(value).__name__}")
    return value


def _date_text(value: Any, source: str, path: str) -> str:
    if not isinstance(value, str):
        raise _err(source, path, f"必须是 YYYY-MM-DD 字符串，收到 {type(value).__name__}")
    text = value.strip()
    try:
        dt.date.fromisoformat(text)
    except ValueError as exc:
        raise _err(source, path, f"必须是 YYYY-MM-DD 日期，收到 {value!r}（{exc}）") from exc
    return text


def _weight(value: Any, source: str, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _err(source, path, f"权重必须是数值，收到 {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 1.0:
        raise _err(source, path, f"权重必须在 [0, 1] 之间，收到 {number}")
    return number


def _notes(data: Mapping[str, Any], source: str, path: str) -> Tuple[str, ...]:
    if "notes" not in data:
        return ()
    raw = data["notes"]
    if not isinstance(raw, (list, tuple)):
        raise _err(source, f"{path}.notes" if path else "notes", "必须是字符串数组")
    notes: List[str] = []
    for index, item in enumerate(raw):
        if not isinstance(item, str):
            raise _err(source, f"{path}.notes[{index}]" if path else f"notes[{index}]", "必须是字符串")
        notes.append(item.strip())
    return tuple(notes)


# ---------------------------------------------------------------------------
# 选股规格：load / 校验 / 描述
# ---------------------------------------------------------------------------
def load_selection_spec(
    path: str | Path,
    *,
    root: str | Path | None = None,
    dimensions=None,
    factors=None,
    rules=None,
) -> SelectionSpec:
    """读取并校验一份选股总规格。

    ``dimensions`` / ``factors`` / ``rules`` 是可选注册表：传入时在本函数内做
    “启用维度 / 规则 / 因子是否存在”的校验，并把 planned 维度记进 ``spec.warnings``；
    不传时只做结构校验（管线运行前会用注入的注册表再校验一次）。
    """
    base = Path(root).resolve() if root is not None else REPO_ROOT
    source_path = _resolve_source(path, base)
    source = _display(source_path, base)
    data = _read_json(source_path, source)

    _check_unknown(data, SELECTION_KEYS, source, "")
    for key in ("spec_id", "spec_version", "universe", "data", "dimensions", "filters", "scoring", "select"):
        _require_present(data, key, source, "")

    spec_id = _str_field(data, "spec_id", source, "")
    spec_version = _int_field(data, "spec_version", source, "", minimum=1)
    if spec_version > SPEC_API_VERSION:
        raise _err(
            source,
            "spec_version",
            f"规格版本 {spec_version} 高于本技能支持的 SPEC_API_VERSION={SPEC_API_VERSION}；"
            "请升级技能或把规格降级到受支持版本",
        )
    status = _str_field(data, "status", source, "", default="draft")
    description = _str_field(data, "description", source, "", default="", allow_empty=True)

    # -- universe -----------------------------------------------------------
    universe_raw = _mapping(data["universe"], source, "universe")
    _check_unknown(universe_raw, UNIVERSE_KEYS, source, "universe")
    universe_path = _str_field(universe_raw, "path", source, "universe")
    universe_source = _str_field(universe_raw, "source", source, "universe", default="file")
    universe = UniverseSpec(path=universe_path, source=universe_source)

    # -- data ---------------------------------------------------------------
    data_raw = _mapping(data["data"], source, "data")
    _check_unknown(data_raw, DATA_KEYS, source, "data")
    start = _date_text(data_raw.get("start"), source, "data.start") if "start" in data_raw else "2018-01-01"
    adjust = _str_field(data_raw, "adjust", source, "data", default="qfq")
    min_bars = _int_field(data_raw, "min_bars", source, "data", default=30, minimum=1, maximum=100_000)
    as_of_raw = data_raw.get("as_of")
    as_of = None if as_of_raw is None else _date_text(as_of_raw, source, "data.as_of")
    workers = _int_field(data_raw, "workers", source, "data", default=4, minimum=1, maximum=64)
    data_spec = DataSpec(start=start, adjust=adjust, min_bars=min_bars, as_of=as_of, workers=workers)

    # -- dimensions ---------------------------------------------------------
    dimensions_raw = _mapping(data["dimensions"], source, "dimensions")
    if not dimensions_raw:
        raise _err(source, "dimensions", "至少配置一个维度")
    dimension_specs: Dict[str, DimensionSpec] = {}
    for dim_id, raw in dimensions_raw.items():
        dim_key = str(dim_id).strip()
        if not dim_key:
            raise _err(source, "dimensions", "维度 id 不能为空")
        field_path = f"dimensions.{dim_key}"
        item = _mapping(raw, source, field_path)
        _check_unknown(item, DIMENSION_KEYS, source, field_path)
        enabled = _bool_field(item, "enabled", source, field_path, default=False)
        spec_path_raw = item.get("spec")
        spec_path: Optional[str] = None
        config: Dict[str, Any] = {}
        if spec_path_raw is not None:
            if not isinstance(spec_path_raw, str) or not spec_path_raw.strip():
                raise _err(source, f"{field_path}.spec", "必须是非空字符串（相对规格根的 JSON 路径）或 null")
            resolved = _resolve_reference(
                spec_path_raw, root=base, origin=source_path.parent, source=source,
                path=f"{field_path}.spec",
            )
            spec_path = _display(resolved, base)
            config = _load_dimension_spec_payload(resolved, root=base, source=source, path=field_path)
        dimension_specs[dim_key] = DimensionSpec(
            dimension_id=dim_key, enabled=enabled, spec_path=spec_path, config=config
        )

    # -- filters ------------------------------------------------------------
    filters_raw = data["filters"]
    if not isinstance(filters_raw, (list, tuple)):
        raise _err(source, "filters", f"必须是数组，收到 {type(filters_raw).__name__}")
    filters: List[FilterSpec] = []
    for index, raw in enumerate(filters_raw):
        field_path = f"filters[{index}]"
        item = _mapping(raw, source, field_path)
        _check_unknown(item, FILTER_KEYS, source, field_path)
        rule_id = _str_field(item, "id", source, field_path)
        params_raw = item.get("params", {})
        params = _mapping(params_raw, source, f"{field_path}.params")
        filters.append(FilterSpec(rule_id=rule_id, params=params))

    # -- scoring ------------------------------------------------------------
    scoring_raw = _mapping(data["scoring"], source, "scoring")
    _check_unknown(scoring_raw, SCORING_KEYS, source, "scoring")
    policy = _str_field(scoring_raw, "policy", source, "scoring")
    if policy not in SUPPORTED_POLICIES:
        raise _err(
            source, "scoring.policy",
            f"不支持的评分策略 {policy!r}；当前支持：{list(SUPPORTED_POLICIES)}",
        )
    dim_weights_raw = _mapping(scoring_raw.get("dimension_weights", {}), source, "scoring.dimension_weights")
    dimension_weights: Dict[str, float] = {}
    for dim_id, value in dim_weights_raw.items():
        dim_key = str(dim_id)
        if dim_key not in dimension_specs:
            raise _err(
                source, f"scoring.dimension_weights.{dim_key}",
                f"维度 {dim_key!r} 未在 dimensions 中声明；可选维度：{sorted(dimension_specs)}",
            )
        dimension_weights[dim_key] = _weight(value, source, f"scoring.dimension_weights.{dim_key}")
    factor_weights_raw = _mapping(scoring_raw.get("factor_weights", {}), source, "scoring.factor_weights")
    factor_weights: Dict[str, float] = {}
    for factor_id, value in factor_weights_raw.items():
        factor_key = str(factor_id).strip()
        if not factor_key:
            raise _err(source, "scoring.factor_weights", "因子 id 不能为空")
        factor_weights[factor_key] = _weight(value, source, f"scoring.factor_weights.{factor_key}")
    min_coverage = _number_field(
        scoring_raw, "min_dimension_coverage", source, "scoring", default=0.0, minimum=0.0, maximum=1.0
    )
    scoring = ScoringSpec(
        policy=policy,
        dimension_weights=dimension_weights,
        factor_weights=factor_weights,
        min_dimension_coverage=min_coverage,
    )

    # -- select -------------------------------------------------------------
    select_raw = _mapping(data["select"], source, "select")
    _check_unknown(select_raw, SELECT_KEYS, source, "select")
    top_n = _int_field(select_raw, "top_n", source, "select", minimum=1, maximum=1_000_000)
    min_score_raw = select_raw.get("min_score")
    if min_score_raw is None:
        min_score = None
    elif isinstance(min_score_raw, bool) or not isinstance(min_score_raw, (int, float)):
        raise _err(source, "select.min_score", f"必须是数值或 null，收到 {type(min_score_raw).__name__}")
    else:
        min_score = float(min_score_raw)
        if not math.isfinite(min_score):
            raise _err(source, "select.min_score", "必须是有限数值（不支持 NaN / inf）")
        if min_score < 0.0:
            raise _err(source, "select.min_score", f"必须 >= 0，收到 {min_score}")
    select = SelectSpec(top_n=top_n, min_score=min_score)

    spec = SelectionSpec(
        spec_id=spec_id,
        spec_version=spec_version,
        status=status,
        description=description,
        universe=universe,
        data=data_spec,
        dimensions=dimension_specs,
        filters=tuple(filters),
        scoring=scoring,
        select=select,
        source_path=source,
        spec_root=str(base),
        notes=_notes(data, source, ""),
    )
    warnings = _load_time_warnings(
        spec, dimensions=dimensions, factors=factors, rules=rules
    )
    return replace(spec, warnings=tuple(warnings))


def _load_time_warnings(spec: SelectionSpec, *, dimensions=None, factors=None, rules=None) -> List[str]:
    """加载期警告：注入注册表时严格校验；不注入时只对**全局已注册**维度做 planned 提示。"""
    if dimensions is not None or factors is not None or rules is not None:
        return validate_spec(spec, dimensions=dimensions, factors=factors, rules=rules)
    warnings = validate_spec(spec)
    try:
        from ..registry import DIMENSIONS as default_dimensions
    except Exception:  # noqa: BLE001 - 注册表不可用不影响规格加载
        return warnings
    if not len(default_dimensions):
        return warnings
    for dim_id, item in spec.dimensions.items():
        if not item.enabled:
            continue
        dim = _registry_maybe(default_dimensions, dim_id)
        status = str(getattr(dim, "status", "available") or "available") if dim is not None else ""
        if status == "planned":
            warnings.append(_planned_warning(dim_id, dim))
    return warnings


def _load_dimension_spec_payload(file_path: Path, *, root: Path, source: str, path: str) -> Dict[str, Any]:
    """读取维度规格文件 → 供 ``DimensionContext.config`` 直接使用的参数字典。

    ``params`` 里的 ``*_spec`` 相对路径会**内联**成已解析的 dict（如 ``strength_spec``），
    维度实现不必再读文件；同时把规格 id/版本并入 config，便于读数记录。
    """
    display = _display(file_path, root)
    raw = _read_json(file_path, display)
    _check_unknown(raw, DIMENSION_SPEC_KEYS, display, "")
    if "params" not in raw:
        raise SpecError(f"规格文件 {display} 字段 params：缺少必填键（维度规格必须具备 params 对象）")
    params = _mapping(raw["params"], display, "params")
    if "spec_version" in raw:
        version = raw["spec_version"]
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise _err(display, "spec_version", f"必须是正整数，收到 {version!r}")
        if version > SPEC_API_VERSION:
            raise _err(
                display,
                "spec_version",
                f"规格版本 {version} 高于本技能支持的 SPEC_API_VERSION={SPEC_API_VERSION}",
            )
    payload: Dict[str, Any] = dict(params)
    for key in list(payload.keys()):
        value = payload[key]
        if isinstance(value, str) and key.endswith("_spec") and value.strip().lower().endswith(".json"):
            referenced = _resolve_reference(
                value, root=root, origin=file_path.parent, source=display, path=f"params.{key}"
            )
            if key == "strength_spec":
                payload[key] = load_strength_spec(referenced, root=root)
            else:
                nested = _read_json(referenced, _display(referenced, root))
                payload[key] = dict(nested)
    payload["spec_id"] = str(raw.get("spec_id", "") or "")
    payload["spec_version"] = int(raw.get("spec_version", 0) or 0)
    return payload


def validate_spec(
    spec: SelectionSpec,
    *,
    dimensions=None,
    factors=None,
    rules=None,
) -> List[str]:
    """对已加载的规格做运行前校验，返回 planned 维度等 warning 列表。

    - 传注册表时校验：启用维度 / 过滤规则 / 因子权重引用的插件是否存在；
    - 始终校验：策略、权重范围、启用维度权重和、选择与数据参数是否自洽。
    """
    label = spec.source_path or spec.spec_id
    warnings: List[str] = []

    if spec.spec_version > SPEC_API_VERSION:
        raise SpecError(
            f"选股规格 {label} 字段 spec_version：{spec.spec_version} 高于本技能支持的 "
            f"SPEC_API_VERSION={SPEC_API_VERSION}"
        )
    if spec.scoring.policy not in SUPPORTED_POLICIES:
        raise SpecError(
            f"选股规格 {label} 字段 scoring.policy：不支持的评分策略 {spec.scoring.policy!r}；"
            f"当前支持：{list(SUPPORTED_POLICIES)}"
        )
    if spec.select.top_n < 1:
        raise SpecError(f"选股规格 {label} 字段 select.top_n：必须 >= 1，收到 {spec.select.top_n}")
    if spec.data.min_bars < 1:
        raise SpecError(f"选股规格 {label} 字段 data.min_bars：必须 >= 1，收到 {spec.data.min_bars}")

    enabled = [dim_id for dim_id, item in spec.dimensions.items() if item.enabled]
    if not enabled:
        raise SpecError(f"选股规格 {label} 字段 dimensions：至少启用一个维度（enabled=true）")

    declared_weights = spec.scoring.dimension_weights
    for dim_id, weight in declared_weights.items():
        if dim_id not in spec.dimensions:
            raise SpecError(
                f"选股规格 {label} 字段 scoring.dimension_weights.{dim_id}："
                f"维度 {dim_id!r} 未在 dimensions 中声明；可选维度：{sorted(spec.dimensions)}"
            )
        if not math.isfinite(float(weight)) or float(weight) < 0.0 or float(weight) > 1.0:
            raise SpecError(
                f"选股规格 {label} 字段 scoring.dimension_weights.{dim_id}："
                f"权重必须在 [0, 1] 之间，收到 {weight!r}"
            )
    enabled_weight = sum(float(declared_weights.get(dim_id, 0.0)) for dim_id in enabled)
    positive_factors = {key: w for key, w in spec.scoring.factor_weights.items() if float(w) > 0.0}
    if enabled_weight <= 0.0 and not positive_factors:
        raise SpecError(
            f"选股规格 {label} 字段 scoring：启用维度 {enabled} 的权重之和为 0 且没有因子权重，"
            "评分分母为 0；请给维度或因子赋正权重"
        )
    for factor_id, weight in spec.scoring.factor_weights.items():
        if not math.isfinite(float(weight)) or float(weight) < 0.0 or float(weight) > 1.0:
            raise SpecError(
                f"选股规格 {label} 字段 scoring.factor_weights.{factor_id}："
                f"权重必须在 [0, 1] 之间，收到 {weight!r}"
            )

    if dimensions is not None:
        for dim_id in enabled:
            dim = _registry_maybe(dimensions, dim_id)
            if dim is None:
                raise SpecError(
                    f"选股规格 {label} 字段 dimensions.{dim_id}.enabled："
                    f"维度 {dim_id!r} 未注册；已注册维度：{_registry_keys(dimensions)}"
                )
            status = str(getattr(dim, "status", "available") or "available")
            if status == "planned":
                warnings.append(_planned_warning(dim_id, dim))
            elif status == "deprecated":
                warnings.append(f"维度 {dim_id} 已标记 deprecated：结果仅供参考，建议从规格中移除")
    if factors is not None:
        for factor_id in spec.scoring.factor_weights:
            if _registry_maybe(factors, factor_id) is None:
                raise SpecError(
                    f"选股规格 {label} 字段 scoring.factor_weights.{factor_id}："
                    f"因子 {factor_id!r} 未注册；已注册因子：{_registry_keys(factors)}"
                )
    if rules is not None:
        for index, filter_spec in enumerate(spec.filters):
            if _registry_maybe(rules, filter_spec.rule_id) is None:
                raise SpecError(
                    f"选股规格 {label} 字段 filters[{index}].id："
                    f"规则 {filter_spec.rule_id!r} 未注册；已注册规则：{_registry_keys(rules)}"
                )
    return warnings


def _planned_warning(dim_id: str, dim: Any) -> str:
    """planned 维度被启用时的统一警告文案（加载期与运行期共用，保证去重后一致）。"""
    display_name = getattr(dim, "display_name", dim_id)
    return (
        f"planned 维度 {dim_id}（{display_name}）已启用但尚未实现："
        "运行时跳过该维度、不参与评分，也不产出假数据"
    )


def _registry_maybe(registry: Any, key: str) -> Any:
    maybe = getattr(registry, "maybe", None)
    if callable(maybe):
        return maybe(key)
    getter = getattr(registry, "get", None)
    if callable(getter):
        try:
            return getter(key)
        except Exception:  # noqa: BLE001 - 非 Registry 对象按“不存在”处理
            return None
    return None


def _registry_keys(registry: Any) -> List[str]:
    keys = getattr(registry, "keys", None)
    if callable(keys):
        try:
            return sorted(str(key) for key in keys())
        except Exception:  # noqa: BLE001
            return []
    return []


# ---------------------------------------------------------------------------
# 维度规格 / 力度规格
# ---------------------------------------------------------------------------
def load_strength_spec(path: str | Path, *, root: str | Path | None = None) -> Dict[str, Any]:
    """读取并校验力度规格；返回 ``{params, spec_version, spec_id, status, description, source_path}``。"""
    base = Path(root).resolve() if root is not None else REPO_ROOT
    resolved = _resolve_source(path, base)
    display = _display(resolved, base)
    raw = _read_json(resolved, display)
    _check_unknown(raw, DIMENSION_SPEC_KEYS, display, "")
    spec_id = _str_field(raw, "spec_id", display, "")
    spec_version = _int_field(raw, "spec_version", display, "", minimum=1)
    if spec_version > SPEC_API_VERSION:
        raise _err(
            display, "spec_version",
            f"规格版本 {spec_version} 高于本技能支持的 SPEC_API_VERSION={SPEC_API_VERSION}",
        )
    params_raw = _mapping(raw.get("params"), display, "params")
    _check_unknown(params_raw, STRENGTH_PARAM_KEYS, display, "params")
    params: Dict[str, Any] = {}
    params["normalization"] = _str_field(params_raw, "normalization", display, "params", default="slow_line")
    ratios: Dict[str, float] = {}
    for key, default in (
        ("very_weak_ratio", 0.5),
        ("weak_ratio", 0.8),
        ("strong_ratio", 1.2),
        ("very_strong_ratio", 1.5),
    ):
        ratios[key] = _number_field(params_raw, key, display, "params", default=default, minimum=0.0)
    if not (ratios["very_weak_ratio"] <= ratios["weak_ratio"] <= ratios["strong_ratio"] <= ratios["very_strong_ratio"]):
        raise _err(
            display,
            "params",
            "力度阈值必须满足 very_weak_ratio <= weak_ratio <= strong_ratio <= very_strong_ratio；"
            f"当前：{ratios}",
        )
    params.update(ratios)
    params["flat_eps"] = _number_field(params_raw, "flat_eps", display, "params", default=0.02, minimum=0.0)
    params["momentum_eps"] = _number_field(
        params_raw, "momentum_eps", display, "params", default=0.02, minimum=0.0
    )
    params["min_segment_bars"] = _int_field(
        params_raw, "min_segment_bars", display, "params", default=3, minimum=1
    )
    labels_raw = params_raw.get("state_labels", ["极强", "强", "中", "弱", "极弱"])
    if not isinstance(labels_raw, (list, tuple)) or not labels_raw:
        raise _err(display, "params.state_labels", "必须是非空字符串数组")
    labels: List[str] = []
    for index, label in enumerate(labels_raw):
        if not isinstance(label, str) or not label.strip():
            raise _err(display, f"params.state_labels[{index}]", "必须是非空字符串")
        labels.append(label.strip())
    params["state_labels"] = labels
    return {
        "spec_id": spec_id,
        "spec_version": spec_version,
        "status": str(raw.get("status", "draft")),
        "description": str(raw.get("description", "") or ""),
        "params": params,
        "source_path": display,
    }


def load_technical_spec(path: str | Path, *, root: str | Path | None = None) -> Dict[str, Any]:
    """读取并校验技术面维度规格；返回可直接作为 ``DimensionContext.config`` 的参数字典。

    返回结构中：

    - ``params`` 的键保持规格原样（group_set / N / start / min_bars / score…）；
    - ``strength_spec`` 从路径**内联**为 :func:`load_strength_spec` 的返回 dict；
    - 顶层附加 ``spec_id`` / ``spec_version``（读数与清单可追溯）。
    """
    base = Path(root).resolve() if root is not None else REPO_ROOT
    resolved = _resolve_source(path, base)
    display = _display(resolved, base)
    raw = _read_json(resolved, display)
    _check_unknown(raw, DIMENSION_SPEC_KEYS, display, "")
    spec_id = _str_field(raw, "spec_id", display, "")
    spec_version = _int_field(raw, "spec_version", display, "", minimum=1)
    if spec_version > SPEC_API_VERSION:
        raise _err(
            display, "spec_version",
            f"规格版本 {spec_version} 高于本技能支持的 SPEC_API_VERSION={SPEC_API_VERSION}",
        )
    params_raw = _mapping(raw.get("params"), display, "params")
    _check_unknown(params_raw, TECHNICAL_PARAM_KEYS, display, "params")
    params: Dict[str, Any] = {}
    group_set = _str_field(params_raw, "group_set", display, "params", default="第1组")
    if group_set not in GROUP_SETS:
        raise _err(display, "params.group_set", f"未知均线组 {group_set!r}；可选：{list(GROUP_SETS)}")
    params["group_set"] = group_set
    params["N"] = _number_field(params_raw, "N", display, "params", default=1.0, minimum=1e-9)
    if "start" in params_raw:
        params["start"] = _date_text(params_raw["start"], display, "params.start")
    if "min_bars" in params_raw:
        params["min_bars"] = _int_field(params_raw, "min_bars", display, "params", default=30, minimum=1)
    strength_ref = params_raw.get("strength_spec")
    if strength_ref is None:
        params["strength_spec"] = None
    elif isinstance(strength_ref, str):
        if not strength_ref.strip():
            raise _err(display, "params.strength_spec", "不能为空字符串（应为力度规格 JSON 路径或 null）")
        referenced = _resolve_reference(
            strength_ref, root=base, origin=resolved.parent, source=display, path="params.strength_spec"
        )
        params["strength_spec"] = load_strength_spec(referenced, root=base)
    elif isinstance(strength_ref, Mapping):
        params["strength_spec"] = dict(strength_ref)
    else:
        raise _err(display, "params.strength_spec", f"必须是路径字符串、对象或 null，收到 {type(strength_ref).__name__}")
    if "score" in params_raw:
        score_raw = _mapping(params_raw["score"], display, "params.score")
        _check_unknown(score_raw, TECHNICAL_SCORE_KEYS, display, "params.score")
        score: Dict[str, Any] = {}
        score["method"] = _str_field(score_raw, "method", display, "params.score", default="weighted_sum")
        weights_raw = _mapping(score_raw.get("weights", {}), display, "params.score.weights")
        weights: Dict[str, float] = {}
        for key, value in weights_raw.items():
            weights[str(key)] = _weight(value, display, f"params.score.weights.{key}")
        if not weights:
            raise _err(display, "params.score.weights", "至少需要一个权重")
        if sum(weights.values()) <= 0.0:
            raise _err(display, "params.score.weights", "权重之和必须大于 0")
        score["weights"] = weights
        if "component_range" in score_raw:
            range_raw = score_raw["component_range"]
            if not isinstance(range_raw, (list, tuple)) or len(range_raw) != 2:
                raise _err(display, "params.score.component_range", "必须是 [下限, 上限] 两个数值")
            low = _number_value(range_raw[0], display, "params.score.component_range[0]")
            high = _number_value(range_raw[1], display, "params.score.component_range[1]")
            if low >= high:
                raise _err(display, "params.score.component_range", f"下限必须小于上限，收到 [{low}, {high}]")
            score["component_range"] = [low, high]
        params["score"] = score
    params["spec_id"] = spec_id
    params["spec_version"] = spec_version
    return params


def _number_value(value: Any, source: str, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _err(source, path, f"必须是数值，收到 {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise _err(source, path, "必须是有限数值（不支持 NaN / inf）")
    return number


# ---------------------------------------------------------------------------
# 规格描述（dry-run / CLI 用）
# ---------------------------------------------------------------------------
def describe_spec(spec: SelectionSpec) -> str:
    """人读的规格摘要（无 emoji、字段顺序稳定）。"""
    lines: List[str] = []
    lines.append(f"选股规格：{spec.spec_id} v{spec.spec_version}（{spec.status}）")
    if spec.description:
        lines.append(f"说明：{spec.description}")
    lines.append(f"规格文件：{spec.source_path or '—'} · 规格根：{spec.spec_root or '—'}")
    lines.append("")
    lines.append("## 数据与选股池")
    lines.append(f"- 选股池：{spec.universe.path}（来源 {spec.universe.source}）")
    lines.append(
        f"- 取数：起始 {spec.data.start} · 复权 {spec.data.adjust or '不复权'} · "
        f"最少 {spec.data.min_bars} 根 · PIT 截止 {spec.data.as_of or '未指定'} · 并发 {spec.data.workers}"
    )
    lines.append("")
    lines.append("## 维度")
    enabled = set(spec.enabled_dimensions())
    for dim_id, item in spec.dimensions.items():
        weight = float(spec.scoring.dimension_weights.get(dim_id, 0.0))
        state = "启用" if dim_id in enabled else "关闭"
        spec_path = item.spec_path or "—"
        lines.append(f"- {dim_id}：{state} · 权重 {weight:.2f} · 参数 {spec_path}")
    lines.append("")
    lines.append("## 过滤规则")
    if spec.filters:
        for filter_spec in spec.filters:
            params = "，".join(f"{key}={value}" for key, value in filter_spec.params.items())
            lines.append(f"- {filter_spec.rule_id}" + (f"（{params}）" if params else ""))
    else:
        lines.append("- 无（直接进入评分）")
    lines.append("")
    lines.append("## 评分")
    lines.append(f"- 策略：{spec.scoring.policy} · 维度覆盖下限 {spec.scoring.min_dimension_coverage:.2f}")
    positive_factors = {key: value for key, value in spec.scoring.factor_weights.items() if float(value) > 0.0}
    if positive_factors:
        for factor_id, weight in positive_factors.items():
            lines.append(f"- 因子 {factor_id}：权重 {float(weight):.2f}")
    else:
        lines.append("- 因子：无（只用维度分）")
    lines.append("")
    lines.append("## 选择")
    lines.append(
        f"- Top {spec.select.top_n} · 最低分 {spec.select.min_score if spec.select.min_score is not None else '不限'}"
    )
    if spec.notes:
        lines.append("")
        lines.append("## 规格备注")
        for note in spec.notes:
            lines.append(f"- {note}")
    warnings = list(spec.warnings)
    if warnings:
        lines.append("")
        lines.append("## 警告与降级")
        for item in warnings:
            lines.append(f"- {item}")
    return "\n".join(lines)


__all__ = [
    "REPO_ROOT",
    "SUPPORTED_POLICIES",
    "FilterSpec",
    "DimensionSpec",
    "UniverseSpec",
    "DataSpec",
    "ScoringSpec",
    "SelectSpec",
    "SelectionSpec",
    "load_selection_spec",
    "load_technical_spec",
    "load_strength_spec",
    "validate_spec",
    "describe_spec",
]
