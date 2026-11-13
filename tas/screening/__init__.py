"""选股管线层：声明式规格 → 硬过滤 → 评分 → 排序 → 输出。

对外入口（CLI / 报告 / 其它技能共用）：

- 规格：:func:`load_selection_spec` / :func:`load_technical_spec` /
  :func:`load_strength_spec` / :func:`validate_spec` / :func:`describe_spec`
- 规则：:class:`Rule` / :class:`RuleOutcome` / :func:`register_builtin_rules`
- 评分：:func:`score_candidates`
- 管线：:func:`analyze_instruments` / :func:`run_screening`
- 输出：:func:`write_outputs`

依赖纪律：只向下依赖 contracts / dimensions / factors；不 import engine / report；
选股池加载延迟 import ``tas.data.universe``（可注入替换）。import 本包不做注册、
不读文件、不联网。
"""
from __future__ import annotations

from .outputs import (
    REJECTED_FILE,
    REJECTED_HEADERS,
    RESULTS_FILE,
    SELECTED_FILE,
    SELECTED_HEADERS,
    SUMMARY_FILE,
    write_outputs,
)
from .pipeline import analyze_instruments, resolve_universe_path, run_screening
from .rules import (
    BUILTIN_RULE_IDS,
    BUILTIN_RULES,
    DEFAULT_STATE_ORDER,
    Rule,
    RuleOutcome,
    builtin_rules,
    register_builtin_rules,
)
from .scoring import COVERAGE_RULE_ID, NO_COMPONENTS_RULE_ID, score_candidates
from .spec import (
    DataSpec,
    DimensionSpec,
    FilterSpec,
    ScoringSpec,
    SelectSpec,
    SelectionSpec,
    UniverseSpec,
    describe_spec,
    load_selection_spec,
    load_strength_spec,
    load_technical_spec,
    validate_spec,
)

__all__ = [
    # 规格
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
    # 规则
    "RuleOutcome",
    "Rule",
    "BUILTIN_RULES",
    "BUILTIN_RULE_IDS",
    "builtin_rules",
    "register_builtin_rules",
    "DEFAULT_STATE_ORDER",
    # 评分
    "score_candidates",
    "COVERAGE_RULE_ID",
    "NO_COMPONENTS_RULE_ID",
    # 管线
    "analyze_instruments",
    "run_screening",
    "resolve_universe_path",
    # 输出
    "write_outputs",
    "SELECTED_HEADERS",
    "REJECTED_HEADERS",
    "SELECTED_FILE",
    "REJECTED_FILE",
    "RESULTS_FILE",
    "SUMMARY_FILE",
]
