"""离线验证工具层：事件研究、跨市场一致性、组合描述、性能基准、背离告警。

只依赖 ``tas.engine``（可离线复用），不参与生产分析路径。
"""
from .event_study import event_study, forward_return, summarize_event_study  # noqa: F401

__all__ = ["event_study", "forward_return", "summarize_event_study"]
