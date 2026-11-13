"""因子插件基类。

**扩展点**：新增一个截面因子只需三步：

1. 建一个类继承 :class:`Factor`，声明 ``factor_id`` / ``dimension`` / ``direction``，
   实现 :meth:`compute` 返回一个标量或 ``None``；
2. 在 ``tas/factors/builtin.py`` 注册（本仓库内置因子），或在自己的包里用 entry point
   ``tas.factors = "your_pkg:register"``（第三方因子，本技能核心不用改一行）；
3. 在选股规格的 ``scoring.factor_weights`` 里给它权重即可参与评分。

因子只读 ``Candidate``（已算好的维度结果）：**不许自己取数、不许联网**。
缺数据一律返回 ``None``（由评分层按缺失策略处理），**不许用 0 冒充**。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

from ..contracts import Candidate


class Factor(ABC):
    """截面因子协议。

    子类必须设置：

    - ``factor_id``：稳定 id（如 ``technical.power_ratio_same``），**改名即破坏规格兼容**；
    - ``dimension``：所属维度 id（因子只消费该维度的结果）；
    - ``direction``：``+1`` 越大越好 / ``-1`` 越小越好 / ``0`` 仅描述（不参与权重时忽略）。
    """

    factor_id: str = ""
    dimension: str = ""
    version: str = "1.0.0"
    direction: int = 1
    description: str = ""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if not cls.factor_id:
            raise TypeError(f"{cls.__name__} 必须声明 factor_id")
        if not cls.dimension:
            raise TypeError(f"{cls.__name__} 必须声明 dimension")
        if cls.direction not in (-1, 0, 1):
            raise TypeError(f"{cls.__name__}.direction 必须是 -1 / 0 / +1，收到 {cls.direction!r}")

    # -- 元信息 -------------------------------------------------------------
    def manifest(self) -> Dict[str, Any]:
        """运行清单用：因子 id/版本/方向/维度，可 JSON 化。"""
        return {
            "factor_id": self.factor_id,
            "dimension": self.dimension,
            "version": self.version,
            "direction": self.direction,
            "description": self.description,
        }

    # -- 计算 ---------------------------------------------------------------
    @abstractmethod
    def compute(self, candidate: Candidate) -> Optional[float]:
        """对单个候选计算标量；缺数据返回 ``None``。不得抛异常、不得修改候选。"""


__all__ = ["Factor"]
