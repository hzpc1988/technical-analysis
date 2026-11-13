"""契约层 · 通用插件注册表。

为什么不用一个大的 if/elif 工厂：本技能要**为以后的基本面 / 基金指数 / 资金面预留接口**，
新增一个维度应当是“新增一个包 + 注册”，而不是“改核心代码”。注册表是唯一入口。

两类注册来源：

1. **内置**：``tas/dimensions/builtin.py`` 等模块在 ``bootstrap()`` 时显式注册。
2. **第三方**：Python 包通过 entry point 声明，例如::

       [project.entry-points."tas.dimensions"]
       fundamental = "fundamental_skill.dimension:register"

   ``register`` 是一个接收 ``Registry`` 的函数，在里面调 ``registry.register(...)``。
   本技能**不需要** import 对方代码，也不为对方写任何分支。

注册项一律携带 ``meta``（版本、状态、所属维度、说明），报告与运行清单据此可复现。
"""
from __future__ import annotations

import importlib.metadata as importlib_metadata
from typing import Any, Callable, Dict, Generic, Iterator, List, Optional, Tuple, TypeVar

from .errors import ContractError

T = TypeVar("T")

#: 注册项信息提取：优先 obj.manifest()，其次常用属性。
_META_KEYS = ("dimension_id", "factor_id", "rule_id", "section_id", "provider_id", "version", "status", "display_name", "description")


class Registry(Generic[T]):
    """按字符串键注册插件对象；支持第三方 entry point 发现。"""

    def __init__(
        self,
        name: str,
        entry_point_group: Optional[str] = None,
        meta_getter: Optional[Callable[[Any], Dict[str, Any]]] = None,
    ) -> None:
        self.name = name
        self.entry_point_group = entry_point_group
        self._meta_getter = meta_getter or self._default_meta
        self._items: Dict[str, T] = {}
        self._meta: Dict[str, Dict[str, Any]] = {}
        self._discovered = False

    # -- 注册 ---------------------------------------------------------------
    def register(self, key: str, item: T, *, meta: Optional[Dict[str, Any]] = None, replace: bool = False) -> T:
        key = str(key).strip()
        if not key:
            raise ContractError(f"注册表 {self.name}：key 不能为空")
        if key in self._items and not replace:
            raise ContractError(
                f"注册表 {self.name}：{key} 已注册，重复注册会掩盖插件冲突；"
                "确需覆盖请显式传 replace=True"
            )
        self._items[key] = item
        merged = dict(self._meta_getter(item))
        if meta:
            merged.update(meta)
        self._meta[key] = merged
        return item

    def unregister(self, key: str) -> None:
        """仅供测试与热插拔；生产代码不应依赖。"""
        self._items.pop(key, None)
        self._meta.pop(key, None)

    # -- 读取 ---------------------------------------------------------------
    def get(self, key: str) -> T:
        if key not in self._items:
            raise ContractError(
                f"注册表 {self.name} 没有 {key!r}；已注册：{sorted(self._items)}"
            )
        return self._items[key]

    def maybe(self, key: str) -> Optional[T]:
        return self._items.get(key)

    def __contains__(self, key: str) -> bool:
        return key in self._items

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def keys(self) -> List[str]:
        return list(self._items)

    def items(self) -> List[Tuple[str, T]]:
        return list(self._items.items())

    def values(self) -> List[T]:
        return list(self._items.values())

    def describe(self, key: str) -> Dict[str, Any]:
        return dict(self._meta.get(key, {}))

    # -- 发现第三方插件 -------------------------------------------------------
    def discover(self) -> List[str]:
        """扫描 entry point 并调用其 ``register(registry)``。

        返回本次新注册的 key。重复调用只需成功一次（之后直接返回空）；
        某个插件坏掉不应拖垮整个技能：记录在 ``self.last_discovery_errors`` 里继续。
        """
        if self._discovered or not self.entry_point_group:
            return []
        self._discovered = True
        new_keys: List[str] = []
        before = set(self._items)
        self.last_discovery_errors: List[str] = []
        try:
            eps = importlib_metadata.entry_points(group=self.entry_point_group)
        except Exception as exc:  # noqa: BLE001 - 老版本 Python / 环境损坏都降级
            self.last_discovery_errors.append(f"entry_points 不可用：{exc}")
            return []
        for ep in eps:
            try:
                loader = ep.load()
                loader(self)
            except Exception as exc:  # noqa: BLE001 - 单个插件失败不影响其它插件
                self.last_discovery_errors.append(f"{ep.name}: {type(exc).__name__} {exc}")
        new_keys = [k for k in self._items if k not in before]
        return new_keys

    # -- 清单 ---------------------------------------------------------------
    def snapshot(self) -> Dict[str, Dict[str, Any]]:
        """运行清单用：``{key: meta}``，可 JSON 化。"""
        return {key: dict(meta) for key, meta in self._meta.items()}

    def clear(self) -> None:
        self._items.clear()
        self._meta.clear()
        self._discovered = False

    # -- 内部 ---------------------------------------------------------------
    @staticmethod
    def _default_meta(item: Any) -> Dict[str, Any]:
        if hasattr(item, "manifest") and callable(item.manifest):
            try:
                data = item.manifest()
                if isinstance(data, dict):
                    return data
            except Exception:  # noqa: BLE001 - 元信息失败不该阻断注册
                pass
        meta: Dict[str, Any] = {}
        for attr in _META_KEYS:
            value = getattr(item, attr, None)
            if value is not None:
                meta[attr] = value
        return meta


__all__ = ["Registry"]
