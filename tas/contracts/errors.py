"""契约层异常。

分层约定：**每一层只抛本层异常类型**，上层按类型决定降级还是终止。
用户可见信息一律用中文；技术细节放 ``detail``。
"""
from __future__ import annotations


class TASError(Exception):
    """本技能所有可预期错误的基类。"""


class ContractError(TASError):
    """契约被破坏：字段缺失、类型不符、PIT 越界、JSON 不可序列化等。"""


class CapabilityNotAvailable(TASError):
    """当前没有可用供应方满足某项数据能力（预留：基本面/资金面/基金档案等）。

    ``capability`` 是 ``Capability`` 的字符串值；``dimension`` 是请求方维度 id。
    上层（维度/管线/报告）据此降级，不许静默当作空数据。
    """

    def __init__(self, capability: str, dimension: str = "", hint: str = ""):
        self.capability = capability
        self.dimension = dimension
        self.hint = hint
        msg = f"能力不可用：{capability}"
        if dimension:
            msg += f"（请求方：{dimension}）"
        if hint:
            msg += f"。{hint}"
        super().__init__(msg)


class SpecError(TASError):
    """规格文件（技术面参数/力度阈值）不合法：字段未知、数值非法、版本不兼容等。"""


class DataError(TASError):
    """取数失败或数据质量不满足契约（行数不足、字段缺失、停牌空洞等）。"""


class IntegrityError(TASError):
    """发布完整性闸门失败：VERSION / manifest / 文档哈希不一致。"""


__all__ = [
    "TASError",
    "ContractError",
    "CapabilityNotAvailable",
    "SpecError",
    "DataError",
    "IntegrityError",
]
