"""选股硬过滤规则：只看 ``Candidate.meta`` / ``Candidate.dimensions``，不取数、不联网。

规则是**否决式**的：返回 :class:`RuleOutcome`（通过/不通过 + 中文原因），
不通过原因会原样进入 ``rejected.csv`` 与 ``ScreenResult.rejected``，所以必须写人话。

扩展方式：继承 :class:`Rule` 并注册到 ``tas.registry.RULES``（或用 entry point
``tas.rules`` 声明 ``register(registry)``），管线无需改代码。
"""
from __future__ import annotations

import datetime as dt
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional

from ..contracts import Candidate, LEVELS, SpecError, direction_text

#: 力度状态的强弱序（强 → 弱）；"—" 视为无状态
DEFAULT_STATE_ORDER = ("极强", "强", "中", "弱", "极弱")

#: 规则参数里允许的“方向”值
_DIRECTIONS = (1, -1)


@dataclass(frozen=True)
class RuleOutcome:
    """一条规则的判定结果。``reason`` 为中文，未通过时必填。"""

    passed: bool
    reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"passed": self.passed, "reason": self.reason}


class Rule(ABC):
    """选股规则协议。子类必须声明 ``rule_id`` 并实现 :meth:`evaluate`。"""

    rule_id: str = ""
    version: str = "1.0.0"
    description: str = ""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if not cls.rule_id:
            raise TypeError(f"{cls.__name__} 必须声明 rule_id")

    def manifest(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "version": self.version,
            "description": self.description,
        }

    @abstractmethod
    def evaluate(self, candidate: Candidate, params: Dict[str, Any]) -> RuleOutcome:
        """判定单只候选；参数非法抛 ``SpecError``，不许修改候选。"""


# ---------------------------------------------------------------------------
# 参数与读数小工具
# ---------------------------------------------------------------------------
def _param_error(rule_id: str, message: str) -> SpecError:
    return SpecError(f"规则 {rule_id} 参数非法：{message}")


def _params_mapping(params: Mapping[str, Any], rule_id: str) -> Dict[str, Any]:
    if params is None:
        return {}
    if not isinstance(params, Mapping):
        raise _param_error(rule_id, f"params 必须是 JSON 对象，收到 {type(params).__name__}")
    return dict(params)


def _param_number(params: Mapping[str, Any], key: str, rule_id: str, *, minimum: Optional[float] = None) -> float:
    if key not in params:
        raise _param_error(rule_id, f"缺少必填参数 {key!r}")
    value = params[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _param_error(rule_id, f"参数 {key!r} 必须是数值，收到 {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise _param_error(rule_id, f"参数 {key!r} 必须是有限数值")
    if minimum is not None and number < minimum:
        raise _param_error(rule_id, f"参数 {key!r} 必须 >= {minimum}，收到 {number}")
    return number


def _param_int(params: Mapping[str, Any], key: str, rule_id: str, *, minimum: Optional[int] = None) -> int:
    number = _param_number(params, key, rule_id, minimum=None if minimum is None else float(minimum))
    if number != int(number):
        raise _param_error(rule_id, f"参数 {key!r} 必须是整数，收到 {number}")
    return int(number)


def _param_str(params: Mapping[str, Any], key: str, rule_id: str, *, choices: Optional[tuple] = None) -> str:
    if key not in params:
        raise _param_error(rule_id, f"缺少必填参数 {key!r}" + (f"；可选：{list(choices)}" if choices else ""))
    value = params[key]
    if not isinstance(value, str) or not value.strip():
        raise _param_error(rule_id, f"参数 {key!r} 必须是非空字符串")
    text = value.strip()
    if choices is not None and text not in choices:
        raise _param_error(rule_id, f"参数 {key!r} 必须是 {list(choices)} 之一，收到 {text!r}")
    return text


def _param_direction(params: Mapping[str, Any], key: str, rule_id: str) -> int:
    value = _param_int(params, key, rule_id)
    if value not in _DIRECTIONS:
        raise _param_error(rule_id, f"参数 {key!r} 必须是 1（向上）或 -1（向下），收到 {value}")
    return value


def _meta(candidate: Candidate) -> Dict[str, Any]:
    return dict(candidate.meta or {})


def _meta_number(meta: Mapping[str, Any], key: str) -> Optional[float]:
    value = meta.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_date(value: Any) -> Optional[dt.date]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return dt.date.fromisoformat(value.strip())
    except ValueError:
        return None


def _readings(candidate: Candidate) -> Dict[str, Any]:
    dim = candidate.dimension("technical")
    if dim is None:
        return {}
    readings = getattr(dim, "readings", None)
    return dict(readings) if isinstance(readings, Mapping) else {}


def _levels(readings: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = readings.get("levels")
    if not isinstance(raw, Mapping):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for level in LEVELS:
        item = raw.get(level)
        if isinstance(item, Mapping):
            out[level] = dict(item)
    return out


def _strength(readings: Mapping[str, Any]) -> Dict[str, Any]:
    raw = readings.get("strength")
    if isinstance(raw, Mapping):
        return dict(raw)
    as_dict = getattr(raw, "as_dict", None)
    if callable(as_dict):
        try:
            data = as_dict()
        except Exception:  # noqa: BLE001
            return {}
        return dict(data) if isinstance(data, Mapping) else {}
    return {}


def _strength_levels(readings: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = _strength(readings).get("levels")
    if not isinstance(raw, Mapping):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for level in LEVELS:
        item = raw.get(level)
        if isinstance(item, Mapping):
            out[level] = dict(item)
    return out


def _level_word(direction: Any) -> str:
    try:
        return direction_text(int(direction))
    except (TypeError, ValueError):
        return "无方向"


# ---------------------------------------------------------------------------
# 内置规则
# ---------------------------------------------------------------------------
class BarsMinBarsRule(Rule):
    rule_id = "bars.min_bars"
    version = "1.0.0"
    description = "行情根数下限（新股/停牌样本不足的直接剔除）"

    def evaluate(self, candidate: Candidate, params: Dict[str, Any]) -> RuleOutcome:
        values = _params_mapping(params, self.rule_id)
        min_bars = _param_int(values, "min_bars", self.rule_id, minimum=1)
        bars = _meta_number(_meta(candidate), "bars")
        if bars is None:
            return RuleOutcome(False, "缺少行情根数（bars），无法判定")
        if bars < min_bars:
            return RuleOutcome(False, f"行情仅 {int(bars)} 根，少于要求 {min_bars} 根")
        return RuleOutcome(True)


class BarsRecencyRule(Rule):
    rule_id = "bars.recency"
    version = "1.0.0"
    description = "数据新鲜度：行情截止日距分析日不超过 max_stale_days 天"

    def evaluate(self, candidate: Candidate, params: Dict[str, Any]) -> RuleOutcome:
        values = _params_mapping(params, self.rule_id)
        max_stale_days = _param_int(values, "max_stale_days", self.rule_id, minimum=0)
        meta = _meta(candidate)
        as_of = meta.get("as_of")
        if not isinstance(as_of, str) or not as_of.strip():
            return RuleOutcome(True, "")  # as_of 为空 → 规则跳过
        as_of_date = _parse_date(as_of)
        if as_of_date is None:
            return RuleOutcome(False, f"分析日 as_of 格式非法：{as_of!r}（应为 YYYY-MM-DD）")
        last_date = meta.get("last_date")
        last = _parse_date(last_date)
        if last is None:
            return RuleOutcome(False, "缺少行情截止日（last_date），无法判定数据新鲜度")
        stale_days = (as_of_date - last).days
        if stale_days < 0:
            return RuleOutcome(False, f"行情截止日 {last.isoformat()} 晚于分析日 {as_of_date.isoformat()}（未来数据）")
        if stale_days > max_stale_days:
            return RuleOutcome(
                False,
                f"行情已 {stale_days} 天未更新（最新 {last.isoformat()}，上限 {max_stale_days} 天）",
            )
        return RuleOutcome(True)


class PriceMinRule(Rule):
    rule_id = "price.min"
    version = "1.0.0"
    description = "收盘价下限（剔除低价股）"

    def evaluate(self, candidate: Candidate, params: Dict[str, Any]) -> RuleOutcome:
        values = _params_mapping(params, self.rule_id)
        min_price = _param_number(values, "min_price", self.rule_id, minimum=0.0)
        close = _meta_number(_meta(candidate), "close")
        if close is None:
            return RuleOutcome(False, "缺少收盘价（close），无法判定")
        if close < min_price:
            return RuleOutcome(False, f"收盘价 {close:.2f} 低于下限 {min_price:.2f}")
        return RuleOutcome(True)


class TechnicalResonanceRule(Rule):
    rule_id = "technical.resonance"
    version = "1.0.0"
    description = "四层方向与『势』同向（四项同向）且方向匹配"

    def evaluate(self, candidate: Candidate, params: Dict[str, Any]) -> RuleOutcome:
        values = _params_mapping(params, self.rule_id)
        direction = _param_direction(values, "direction", self.rule_id)
        strength = _strength(_readings(candidate))
        resonance = strength.get("resonance")
        resonance_dir = strength.get("resonance_dir")
        if resonance is None:
            return RuleOutcome(False, "缺少技术面力度共振读数（strength.resonance）")
        try:
            actual_dir = int(resonance_dir)
        except (TypeError, ValueError):
            actual_dir = 0
        if str(resonance) == "四项同向" and actual_dir == direction:
            return RuleOutcome(True)
        return RuleOutcome(
            False,
            f"四层未形成{direction_text(direction)}共振（当前：{resonance}）",
        )


class TechnicalLevelDirectionRule(Rule):
    rule_id = "technical.level_direction"
    version = "1.0.0"
    description = "指定层级（分型/笔/段/势）方向匹配"

    def evaluate(self, candidate: Candidate, params: Dict[str, Any]) -> RuleOutcome:
        values = _params_mapping(params, self.rule_id)
        level = _param_str(values, "level", self.rule_id, choices=LEVELS)
        direction = _param_direction(values, "direction", self.rule_id)
        levels = _levels(_readings(candidate))
        reading = levels.get(level)
        if not reading:
            return RuleOutcome(False, f"缺少「{level}」层方向读数（technical.readings.levels）")
        try:
            actual = int(reading.get("direction"))
        except (TypeError, ValueError):
            return RuleOutcome(False, f"「{level}」层方向读数非法：{reading.get('direction')!r}")
        if actual == direction:
            return RuleOutcome(True)
        return RuleOutcome(
            False,
            f"「{level}」方向{_level_word(actual)}，不满足{direction_text(direction)}",
        )


class TechnicalStrengthStateRule(Rule):
    rule_id = "technical.strength_state"
    version = "1.0.0"
    description = "指定层级力度状态不低于阈值（极强 > 强 > 中 > 弱 > 极弱）"

    def evaluate(self, candidate: Candidate, params: Dict[str, Any]) -> RuleOutcome:
        values = _params_mapping(params, self.rule_id)
        level = _param_str(values, "level", self.rule_id, choices=LEVELS)
        state_order = _state_order(values, self.rule_id)
        min_state = _param_str(values, "min_state", self.rule_id, choices=tuple(state_order))
        readings = _readings(candidate)
        strength_levels = _strength_levels(readings)
        reading = strength_levels.get(level)
        if not reading:
            return RuleOutcome(False, f"缺少「{level}」层力度读数（technical.readings.strength.levels）")
        state = reading.get("state")
        if not isinstance(state, str) or state not in state_order:
            return RuleOutcome(
                False,
                f"「{level}」层力度状态为「{state or '—'}」，缺少可比状态，低于要求「{min_state}」",
            )
        current_index = state_order.index(state)
        threshold_index = state_order.index(min_state)
        if current_index <= threshold_index:
            return RuleOutcome(True)
        return RuleOutcome(
            False,
            f"「{level}」层力度状态为「{state}」，低于要求「{min_state}」",
        )


def _state_order(params: Mapping[str, Any], rule_id: str) -> List[str]:
    """力度状态强弱序；允许规则参数覆盖（与力度规格的 state_labels 保持一致）。"""
    raw = params.get("state_order", DEFAULT_STATE_ORDER)
    if not isinstance(raw, (list, tuple)) or not raw:
        raise _param_error(rule_id, "参数 state_order 必须是非空字符串数组")
    order: List[str] = []
    for index, item in enumerate(raw):
        if not isinstance(item, str) or not item.strip():
            raise _param_error(rule_id, f"参数 state_order[{index}] 必须是非空字符串")
        order.append(item.strip())
    if "min_state" in params and isinstance(params["min_state"], str) and params["min_state"].strip() not in order:
        raise _param_error(
            rule_id,
            f"参数 min_state 必须是 {order} 之一，收到 {params['min_state']!r}",
        )
    return order


#: 内置规则（注册顺序 = CLI/清单默认顺序）
BUILTIN_RULES = (
    BarsMinBarsRule,
    BarsRecencyRule,
    PriceMinRule,
    TechnicalResonanceRule,
    TechnicalLevelDirectionRule,
    TechnicalStrengthStateRule,
)

#: 内置规则 id 列表
BUILTIN_RULE_IDS = tuple(cls.rule_id for cls in BUILTIN_RULES)


def builtin_rules() -> List[Rule]:
    """实例化内置规则（无状态，可重复构造）。"""
    return [cls() for cls in BUILTIN_RULES]


def register_builtin_rules(registry=None) -> List[str]:
    """幂等注册内置规则；已注册的跳过，返回本次实际注册的 rule_id 列表。"""
    if registry is None:
        from ..registry import RULES as registry  # 延迟 import：允许测试注入局部注册表
    added: List[str] = []
    for rule in builtin_rules():
        if rule.rule_id in registry:
            continue
        registry.register(rule.rule_id, rule)
        added.append(rule.rule_id)
    return added


def bootstrap(discover: bool = True) -> List[str]:
    """注册内置规则并发现第三方插件（entry point group ``tas.rules``）。"""
    from ..registry import RULES

    added = register_builtin_rules(RULES)
    if discover:
        added.extend(RULES.discover())
    return added


__all__ = [
    "DEFAULT_STATE_ORDER",
    "RuleOutcome",
    "Rule",
    "BarsMinBarsRule",
    "BarsRecencyRule",
    "PriceMinRule",
    "TechnicalResonanceRule",
    "TechnicalLevelDirectionRule",
    "TechnicalStrengthStateRule",
    "BUILTIN_RULES",
    "BUILTIN_RULE_IDS",
    "builtin_rules",
    "register_builtin_rules",
    "bootstrap",
]
