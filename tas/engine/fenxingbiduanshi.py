"""
分型笔段势：均线组、方向、力度
=========================
定义见 `定义/分型笔段势-均线组-方向-力度.md`。本文件按那份定义的顺序写：

  「组」是 3 个（第1/2/3组），每组给出 分型 / 笔 / 段 / 势 各用哪一组均线。
  组决定分型、笔、段、势各自的基准周期 p；p 定下来，三线就是 MA(C,p·N)、MA(C,2p·N)、MA(C,4p·N)。
  例如第 3 组的势：p=256，三线为 MA(C,256N)、MA(C,512N)、MA(C,1024N)。

一、均线组    9 组（1N…256N），基准取 1、2、4、8、16、32、64、128、256
              同一周期下取 3 组分型笔段势：1-4-16-64、2-8-32-128、4-16-64-256
二、方向      同高向上、同低向下、其余不动
三、完全分类  6 种排列 × 2 方向 = 8 类；另有「缺线」「重合」两种标记，不算类别
四、离差      DEV / SUM_DEV / MEAN_DEV，窗口随方向翻转重置

通达信原式见定义 §四，只作参考：

    UP := (F > S) AND (M > S);
    DN := (F < S) AND (M < S);
    D  := VALUEWHEN(UP OR DN, IF(UP, 1, -1));

`direction()` 就是这三行的逐根实现。数据上跑的是两套独立实现互证（逐根循环 vs
向量化锁存），2.24 亿根 0 处差异；与通达信的一致性由公式逐行等价保证。
原式只输出 `D`，不输出 F/M/S 的高低关系；要按排列归类，由 `perm()` 补。

移植说明：本文件是 v10 基线 `tdx_quant/fenxingbiduanshi.py` 的逐行移植，
只把包内导入改为 `from .indicators import ma`，并新增 `level_readings()` 别名；
其余函数、常量、字段与算法一律未改，供 `tests/test_engine_parity.py` 逐字段对拍。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

import numpy as np
import pandas as pd

# 用主图的「快慢中」与指标引擎同一个 MA，避免两套均线在浮点末位分岔
from .indicators import ma

# ---------------------------------------------------------------------------
# 一、均线组
# ---------------------------------------------------------------------------
GROUP_ORDER: Tuple[str, ...] = ("分型", "笔", "段", "势")

# 定义 §一 的 9 组均线，键是组名，值是该组快线的基准周期
GROUP_BASE: Dict[str, int] = {f"{b}N": b for b in (1, 2, 4, 8, 16, 32, 64, 128, 256)}

# 同一周期下取 3 组分型笔段势
GROUP_SETS: Dict[str, Dict[str, int]] = {
    "第1组": {"分型": 1, "笔": 4, "段": 16, "势": 64},
    "第2组": {"分型": 2, "笔": 8, "段": 32, "势": 128},
    "第3组": {"分型": 4, "笔": 16, "段": 64, "势": 256},
}

#: 三组的常用别名（对外口语）：键统一成规范名；2倍/4倍是相对第1组。
GROUP_ALIASES: Dict[str, str] = {
    "第1组": "第1组", "默认组": "第1组", "标准组": "第1组", "基准组": "第1组",
    "第2组": "第2组", "2倍组": "第2组", "两倍组": "第2组", "二倍组": "第2组",
    "第3组": "第3组", "4倍组": "第3组", "四倍组": "第3组",
}

#: 展示用标签：保留规范名 + 口语别名，避免报告里只剩“第1/2/3组”看不出关系。
GROUP_LABELS: Dict[str, str] = {
    "第1组": "第1组（默认/标准组）",
    "第2组": "第2组（2倍组）",
    "第3组": "第3组（4倍组）",
}

#: 三组固定顺序：每次分析都按此顺序检查，不因参数只算一组。
GROUP_ORDER_CANONICAL: Tuple[str, ...] = ("第1组", "第2组", "第3组")


def normalize_group_set(name: Any) -> str:
    """把组名/别名统一成规范名（第1组/第2组/第3组）；未知值报错。"""
    text = str(name).strip()
    canonical = GROUP_ALIASES.get(text)
    if canonical is None:
        raise ValueError(f"未知均线组：{text!r}；可选 {sorted(set(GROUP_ALIASES))}")
    return canonical


def group_label(name: str) -> str:
    """规范组名 → 报告标签，如「第2组（2倍组）」。"""
    return GROUP_LABELS.get(normalize_group_set(name), str(name))


GROUP_SPEC: Dict[str, Dict] = {
    g: {"fast": s, "mid": 2 * s, "slow": 4 * s}
    for g, s in GROUP_BASE.items()
}


def lines_by_base(close: np.ndarray, s: int, N: float = 1.0) -> Tuple[np.ndarray, ...]:
    """按均线组名直接取 F / M / S，s 是快线基准周期（1、2、4…256）。

    N 太小会把周期四舍五入成 0，那时三线全是空值，算不了方向。这类参数直接报错，
    不返回一串 NaN 让下游自己撞。
    """
    ks = (int(round(s * N)), int(round(2 * s * N)), int(round(4 * s * N)))
    if min(ks) < 1:
        raise ValueError(f"均线周期 {ks} 出现 0 或负数：N={N} 太小，s={s}")
    return tuple(ma(close, k) for k in ks)


def lines(close: np.ndarray, group: str, N: float = 1.0, set_: str = "第1组") -> Tuple[np.ndarray, ...]:
    """分型 / 笔 / 段 / 势 之一的 F / M / S。group 取 分型 / 笔 / 段 / 势，set_ 决定基准周期。"""
    return lines_by_base(close, GROUP_SETS[set_][group], N)


# ---------------------------------------------------------------------------
# 二、方向
# ---------------------------------------------------------------------------
#   同高：F > S 且 M > S   → 向上
#   同低：F < S 且 M < S   → 向下
#   其余（分居、相等）      → 不动，沿用上一根
#   开头尚未出现任何事件    → 0，此后不再出现


# 判等用的相对容差。价格精度是 0.01，1e-9 只会吃掉均线求和的浮点末位噪声，
# 不会把两根真实不等的线判成相等。不加这个容差，「数学上 F==S」的根会因为
# 两个窗口的求和舍入不同而误触发方向（实测 0.5% 的根）。
REL_EPS = 1e-9


def _sgn(x: float, base: float) -> int:
    """严格符号，带相对容差：> 为 +1，< 为 −1，容差内为 0（不触发事件）。"""
    eps = REL_EPS * max(abs(base), 1e-12)
    return 1 if x > eps else (-1 if x < -eps else 0)


def _sgn_arr(x: np.ndarray, base: np.ndarray) -> np.ndarray:
    eps = REL_EPS * np.maximum(np.abs(base), 1e-12)
    out = np.zeros_like(x, dtype=float)
    out[x > eps] = 1.0
    out[x < -eps] = -1.0
    return out


def signs(f, m, s) -> Dict[str, np.ndarray]:
    """三个比较的符号：b=F−S、c=M−S 定方向，a=F−M 只描述快线相对中线。"""
    return {"b": _sgn_arr(f - s, s), "c": _sgn_arr(m - s, s), "a": _sgn_arr(f - m, m)}


def direction(f: np.ndarray, m: np.ndarray, s: np.ndarray) -> np.ndarray:
    """锁存式方向：D_i 恒等于「最近一次同高 / 同低事件」的符号，返回 +1 / −1 / 0。

    同高与同低互斥，所以「最近一次」只需一个状态变量，不必分别累积。
    """
    n = f.size
    b = _sgn_arr(f - s, s)
    c = _sgn_arr(m - s, s)
    out = np.zeros(n, dtype=float)
    e = 0.0
    for i in range(n):
        if b[i] > 0 and c[i] > 0:      # 同高
            e = 1.0
        elif b[i] < 0 and c[i] < 0:    # 同低
            e = -1.0
        out[i] = e
    return out


def direction_bar(f: np.ndarray, m: np.ndarray, s: np.ndarray) -> np.ndarray:
    """通达信 VALUEWHEN 写法：事件当根赋值，其余取上一个事件值。用于对拍。"""
    n = f.size
    b = _sgn_arr(f - s, s)
    c = _sgn_arr(m - s, s)
    out = np.zeros(n, dtype=float)
    d = 0.0
    for i in range(n):
        if b[i] > 0 and c[i] > 0:
            d = 1.0
        elif b[i] < 0 and c[i] < 0:
            d = -1.0
        out[i] = d
    return out


# ---------------------------------------------------------------------------
# 三、完全分类：6 种排列 × 2 方向 = 8 类
# ---------------------------------------------------------------------------
def perm(f: float, m: float, s: float) -> str:
    """当根三线的高低排列。相等时排不出严格次序，返回「—」。

    判等用与方向相同的相对容差，否则会出现「方向按相等处理、排列按不等处理」
    的矛盾标签。
    """
    a = _sgn(f - m, m)          # F 对 M
    b = _sgn(f - s, s)          # F 对 S
    c = _sgn(m - s, s)          # M 对 S
    return {
        (1, 1, 1): "F>M>S",
        (-1, 1, 1): "M>F>S",
        (-1, -1, -1): "S>M>F",
        (1, -1, -1): "S>F>M",
        (1, 1, -1): "F>S>M",
        (-1, -1, 1): "M>S>F",
    }.get((a, b, c), "—")


def state_name(f: float, m: float, s: float, d: int) -> str:
    """当根所属的那一类，如「F>M>S·向上」「F>S>M·向下」。

    「—·缺线」= 样本还不够，某条线没有值；「—·重合·向上/向下」= 有两条线相等，
    排不出严格次序，但方向仍由 b、c 定。这两种都不是 8 类里的情形，8 类区间表里
    必须能区分，且重合那一档不能丢掉方向。
    """
    if not (np.isfinite(f) and np.isfinite(m) and np.isfinite(s)):
        return "—·缺线"
    txt = {1: "向上", -1: "向下", 0: "无方向"}[int(d)]
    p = perm(f, m, s)
    if p == "—":
        return f"—·重合·{txt}"
    return f"{p}·{txt}"


# ---------------------------------------------------------------------------
# 四、离差
# ---------------------------------------------------------------------------
#   离差   DEV      = 向上 MAX(F,M)−S；向下 MIN(F,M)−S
#   离差和 SUM_DEV  = 自方向翻转起累加 DEV，共 W 根
#   均离差 MEAN_DEV = SUM_DEV / W，W = 本段根数（含翻转当根）
#
# 方向未变而 |MEAN_DEV| 缩小 = 力度衰减。
def dev_series(f, m, s, d) -> Dict[str, np.ndarray]:
    """按方向口径算 DEV / SUM_DEV / MEAN_DEV / WINDOW。"""
    n = f.size
    up = d > 0
    dn = d < 0
    # 方向未定（d==0，只在开头出现）或三线缺线的根不算离差，留空
    dev = np.full(n, np.nan)
    dev[up] = np.maximum(f, m)[up] - s[up]
    dev[dn] = np.minimum(f, m)[dn] - s[dn]
    win = np.zeros(n, dtype=int)
    sd = np.full(n, np.nan)
    md = np.full(n, np.nan)
    k = 0
    for i in range(n):
        if i > 0 and d[i] != d[i - 1]:
            k = 0                        # 方向翻转，本段从这里重新起算
        k += 1                           # 本段根数，含当根
        win[i] = k
        if d[i] != 0:
            # W 就是本段根数：段内有 k 根，就加 k 根、除 k。翻转当根 k=1。
            v = float(np.nansum(dev[i - k + 1: i + 1]))
            sd[i] = v
            md[i] = v / k
    return {"DEV": dev, "SUM_DEV": sd, "MEAN_DEV": md, "WINDOW": win}


# ---------------------------------------------------------------------------
# 五、单根读数
# ---------------------------------------------------------------------------
@dataclass
class GroupState:
    """一组在最后一根上的读数。"""
    group: str
    p: int
    f: float
    m: float
    s: float
    b: int                  # F−S 的符号
    c: int                  # M−S 的符号
    a: int                  # F−M 的符号，只描述快线相对中线
    direction: int          # +1 向上 / −1 向下 / 0 尚未出现事件
    bars_since_flip: int
    flips: int
    dev: float
    sum_dev: float
    mean_dev: float
    momentum: str           # 增强 / 衰减 / 持平 / —
    valid: bool             # b、c 都不为 0 且方向已定

    @property
    def dir_txt(self) -> str:
        return {1: "向上", -1: "向下", 0: "无方向"}[self.direction]

    @property
    def perm(self) -> str:
        return perm(self.f, self.m, self.s)

    @property
    def state_txt(self) -> str:
        return state_name(self.f, self.m, self.s, self.direction)

    def as_dict(self) -> Dict:
        return {
            "group": self.group, "p": self.p,
            "f": self.f, "m": self.m, "s": self.s,
            "b": self.b, "c": self.c, "a": self.a,
            "direction": self.direction, "dir_txt": self.dir_txt,
            "perm": self.perm, "state_txt": self.state_txt,
            "dev": self.dev, "sum_dev": self.sum_dev, "mean_dev": self.mean_dev,
            "momentum": self.momentum, "bars_since_flip": self.bars_since_flip,
            "flips": self.flips, "valid": self.valid,
        }


def analyze(df: pd.DataFrame, N: float = 1.0, set_: str = "第1组") -> Dict[str, GroupState]:
    """一组的分型/笔/段/势一次算完，取最后一根的读数。set_ 取 第1组 / 第2组 / 第3组。"""
    c = np.asarray(df["close"].to_numpy(dtype=float))
    spec = GROUP_SETS[set_]
    out: Dict[str, GroupState] = {}
    for g in GROUP_ORDER:
        p = spec[g]
        f, m, s = lines_by_base(c, p, N)
        sg = signs(f, m, s)
        d = direction(f, m, s)
        dv = dev_series(f, m, s, d)

        i = len(c) - 1
        change = np.where(np.diff(d) != 0)[0]
        # 本段根数（含当根）。从未出现过方向时记 0，不拿总根数充数。
        since = int(i - change[-1]) if change.size else (i + 1 if d[i] != 0 else 0)

        md = dv["MEAN_DEV"]
        mom = "—"
        a_now, a_prev = abs(md[i]), abs(md[i - 1])
        if since > 0 and np.isfinite(a_now) and np.isfinite(a_prev):
            if a_now > a_prev:
                mom = "增强"
            elif a_now < a_prev:
                mom = "衰减"
            else:
                mom = "持平"

        out[g] = GroupState(
            group=g, p=p,
            f=float(f[i]), m=float(m[i]), s=float(s[i]),
            b=int(sg["b"][i]), c=int(sg["c"][i]), a=int(sg["a"][i]),
            direction=int(d[i]),
            bars_since_flip=since, flips=int(change.size),
            dev=float(dv["DEV"][i]), sum_dev=float(dv["SUM_DEV"][i]),
            mean_dev=float(md[i]), momentum=mom,
            valid=bool(sg["b"][i] != 0 and sg["c"][i] != 0 and d[i] != 0),
        )
    return out


def level_readings(df: pd.DataFrame, N: float = 1.0, set_: str = "第1组") -> Dict[str, GroupState]:
    """`analyze` 的语义化别名：一次性取四层在最后一根上的读数。

    API 契约要求同时保留旧名 `analyze`（基线签名）与这个更明确的名字，
    两者结果必须完全一致（由测试守护）。
    """
    return analyze(df, N=N, set_=set_)


def resonance(states: Dict[str, GroupState]) -> str:
    """分型/笔/段/势四个方向是否一致。"""
    dirs = {states[g].direction for g in GROUP_ORDER}
    if 0 in dirs:
        return "含无方向"
    return "四项同向" if len(dirs) == 1 else "分歧"


# ---------------------------------------------------------------------------
# 六、按 8 类分段
# ---------------------------------------------------------------------------
def class_series(close: np.ndarray, group: str, N: float = 1.0, set_: str = "第1组") -> np.ndarray:
    """逐根所属的 8 类标签，如「F>M>S·向上」；尚未定方向的根记「—·无方向」。"""
    f, m, s = lines(close, group, N, set_)
    d = direction(f, m, s)
    out = np.empty(f.size, dtype=object)
    for i in range(f.size):
        out[i] = state_name(float(f[i]), float(m[i]), float(s[i]), int(d[i]))
    return out


def segments(close: np.ndarray, group: str, N: float = 1.0, set_: str = "第1组") -> pd.DataFrame:
    """连续的同类合成一段。返回 start / end（位置）、label、bars、change%。

    change 为段内末根收盘相对段首收盘的涨跌幅，单根段记 0。
    """
    lab = class_series(close, group, N, set_)
    n = lab.size
    if n == 0:
        return pd.DataFrame(columns=["start", "end", "label", "bars", "change"])
    cuts = np.r_[0, np.where(lab[1:] != lab[:-1])[0] + 1, n]
    rows = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        chg = (close[b - 1] / close[a] - 1) * 100 if b - 1 > a else 0.0
        rows.append({"start": int(a), "end": int(b - 1),
                     "label": str(lab[a]), "bars": int(b - a), "change": float(chg)})
    return pd.DataFrame(rows)


__all__ = [
    "GROUP_ORDER",
    "GROUP_BASE",
    "GROUP_SETS",
    "GROUP_ALIASES",
    "GROUP_LABELS",
    "GROUP_ORDER_CANONICAL",
    "normalize_group_set",
    "group_label",
    "GROUP_SPEC",
    "REL_EPS",
    "GroupState",
    "lines_by_base",
    "lines",
    "signs",
    "direction",
    "direction_bar",
    "perm",
    "state_name",
    "dev_series",
    "analyze",
    "level_readings",
    "resonance",
    "class_series",
    "segments",
]
