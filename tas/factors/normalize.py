"""截面归一化：把不同量纲的因子值统一到 ``0..1``，供评分层做横向比较。

设计约束：

- **确定性**：无随机数、无浮点求和顺序依赖（先排序再算秩）；
- **不造假**：``None`` / ``NaN`` / ``inf`` 一律视为无效样本，输出 ``None``；
- **样本不足**：有效样本 < 3 时全部返回 ``None``（分位没有统计意义）；
- 并列取**平均秩**，映射 ``(秩-1)/(n-1)``，方向 -1 时取反（``1-p``）。
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

import numpy as np

#: 有效样本少于该值时不做截面分位（返回全 None）
MIN_SAMPLES = 3


def _finite_or_none(value: object) -> Optional[float]:
    """转成有限 float；非数值/NaN/inf 返回 None。布尔值不当数值。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


def percentile_rank(
    values: Dict[str, float | None],
    *,
    higher_is_better: bool = True,
) -> Dict[str, float | None]:
    """截面分位排名（0..1）。

    并列取平均秩；``p = (平均秩 - 1) / (n - 1)``；``higher_is_better=False`` 时取反。
    有效样本 < 3 → 全部 ``None``。输出键与输入键一致、顺序一致。
    """
    result: Dict[str, float | None] = {key: None for key in values}
    valid: List[Tuple[str, float]] = []
    for key, raw in values.items():
        num = _finite_or_none(raw)
        if num is not None:
            valid.append((key, num))
    n = len(valid)
    if n < MIN_SAMPLES:
        return result
    # 按 (数值, 键) 排序：键只用于并列内的稳定顺序，不影响平均秩
    valid.sort(key=lambda item: (item[1], item[0]))
    index = 0
    while index < n:
        end = index
        while end + 1 < n and valid[end + 1][1] == valid[index][1]:
            end += 1
        # 秩从 1 开始；并列样本共享平均秩
        average_rank = (index + 1 + end + 1) / 2.0
        score = (average_rank - 1.0) / (n - 1.0)
        if not higher_is_better:
            score = 1.0 - score
        for pos in range(index, end + 1):
            result[valid[pos][0]] = score
        index = end + 1
    return result


def winsorize(
    values: Dict[str, float],
    lower: float = 0.01,
    upper: float = 0.99,
) -> Dict[str, float]:
    """缩尾：把超出 ``[lower, upper]`` 分位的值夹到分位点（线性插值分位）。

    仅处理有限数值；非有限值原样保留（由调用方决定是否视为缺失）。
    返回键与输入一致、顺序一致。
    """
    if not 0.0 <= lower <= upper <= 1.0:
        raise ValueError(f"winsorize 分位参数非法：lower={lower!r}, upper={upper!r}（需 0 <= lower <= upper <= 1）")
    result: Dict[str, float] = dict(values)
    finite: List[Tuple[str, float]] = []
    for key, raw in values.items():
        num = _finite_or_none(raw)
        if num is not None:
            finite.append((key, num))
    if not finite:
        return result
    numbers = np.asarray([item[1] for item in finite], dtype=float)
    low_bound = float(np.quantile(numbers, lower, method="linear"))
    high_bound = float(np.quantile(numbers, upper, method="linear"))
    if high_bound < low_bound:
        low_bound, high_bound = high_bound, low_bound
    for key, num in finite:
        result[key] = min(max(num, low_bound), high_bound)
    return result


#: 支持的归一化方法（以后加新方法要在这里登记并写测试）
SUPPORTED_METHODS = ("percentile",)


def cross_sectional(
    values: Dict[str, float | None],
    method: str = "percentile",
    direction: int = 1,
) -> Dict[str, float | None]:
    """按方法做截面归一化；``direction=-1`` 表示越小越好（取反）。"""
    if direction not in (-1, 0, 1):
        raise ValueError(f"direction 必须是 -1 / 0 / +1，收到 {direction!r}")
    if method not in SUPPORTED_METHODS:
        raise ValueError(f"不支持的归一化方法：{method!r}；可用方法：{list(SUPPORTED_METHODS)}")
    # direction=0 为描述型因子：若被赋权，按数值大者优先排序（口径写在 API 文档）
    return percentile_rank(values, higher_is_better=(direction >= 0))


__all__ = [
    "MIN_SAMPLES",
    "SUPPORTED_METHODS",
    "percentile_rank",
    "winsorize",
    "cross_sectional",
]
