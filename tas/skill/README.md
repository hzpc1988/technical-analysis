# tas/skill —— 技能接口层

两层职责：

| 模块 | 职责 |
|---|---|
| `triggers.py` | 用户话术 → 意图（`analyze` / `screen` / `scan` / `help` / `unknown`） |
| `resolve.py` | 标的解析：代码 / 中文名 / 拼音简称 → `Instrument` |

## 触发词路由

- 选股类（`选股`/`筛选`/`选股器`/`技术面选股`/`筛一下`…）→ 选股管线；
- 扫描类（`扫描`/`批量读数`…）+ 多个标的 → 读数表；
- 动作词 + 标的（`分析`/`看下`/`跑`…）→ 单标的分析；
- 裸标的 → 单标的分析；认不出 → `unknown`（CLI 打用法，退出码 2，**不猜**）。

**SKILL.md 的触发词表与本模块元组由 `tests/test_triggers.py` 强制同步。**

## 标的解析三层（逐层降级，绝不猜）

1. **内置别名（离线）**：`ALIASES`，常用指数/龙头股/ETF 的中文名与拼音简称；
2. **代码归一（离线）**：交给 `tas.data.normalize`（A 股/ETF/指数/港股/美股/全球指数/可转债/期货）；
3. **名称联网查询**：腾讯 suggest（smartbox）；命中多个按
   “精确同名 → A股 → ETF → 指数 → 港美股”排序，仍并列 → `AmbiguousInstrument` 列候选。

**纪律**：

- 别名必须先于代码归一（否则 `hs300` 会被当美股 `HS300`）；
- 纯小写 1–5 字母不本地解析（防止把 `gti` 这类打错的命令拖进分析）；
- `--offline` / `use_network=False` 时只用前两层，名称查询报错并给代码写法；
- 同名沪深指数（`sh000300`/`sz399300`）默认取沪市并在报错信息中说明，需深市请显式输入代码。

## 用法

```python
from tas.skill.resolve import resolve_instrument

inst = resolve_instrument("茅台")          # 走内置别名；离线可用
inst = resolve_instrument("某只股票")       # 本地不认识 → 联网查询
inst = resolve_instrument("600519")         # 代码 → 数据层 normalize
```
