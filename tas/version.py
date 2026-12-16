"""版本：技能的单一事实来源。

三个版本号各管一层，互不覆盖：

- ``SKILL_VERSION``：技能整体版本，与仓库根 ``VERSION`` 文件一致，发布闸门校验。
- ``CONTRACT_VERSION``：契约层版本。**字段增删改必须先升这个号**，
  下游（其它分析技能、外部脚本）据此判断能否直读。
- ``SPEC_API_VERSION``：规格文件（JSON）的解析 API 版本。规格是数据，不是代码，
  升版本意味着旧规格可能读不出来，必须走迁移。
"""
from __future__ import annotations

SKILL_VERSION = "2.30.10"
CONTRACT_VERSION = 2
SPEC_API_VERSION = 3

__all__ = ["SKILL_VERSION", "CONTRACT_VERSION", "SPEC_API_VERSION"]
