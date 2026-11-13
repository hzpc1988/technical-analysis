"""分型 / 笔 / 段 / 势：均线组、方向、力度。

定义见 `分型笔段势-均线组-方向-力度.md`。
只做指标计算与读数，不含策略回测或收益评价。
"""
from .datafeed import DataFeed, UNIVERSE, expand_universe
from . import fenxingbiduanshi

__version__ = "2.1.0"
__all__ = ["DataFeed", "UNIVERSE", "expand_universe", "fenxingbiduanshi"]
