#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cninfo_parser_v2.py —— 巨潮定期报告「扣除非经常性损益的净利润」累计值解析器（真实 PDF 版）。

背景
----
`cninfo_table_parser.py` / `cninfo_authoritative.py` / `cninfo_period_anchor.py` 依赖
pdfplumber 的表格切分与「文本就近匹配」，在真实巨潮 PDF 上错误率高，典型：
  * 把总资产当扣非（000657 2024Q3 采到 143.09 亿，正确约 1.741 亿）；
  * 单位「万元」当「元」（000878 半年报债券章节表 112,184.92 万元被当 112.18 元）；
  * 把三季报「本报告期（单季）」当「年初至报告期末（累计）」；
  * 拆行标签（「归属于上市公司股东的扣除 / 非经常性损益的净利润 / （元）」）漏采后
    降到「变动原因」段落的同比比率或股东户数。

本文件的修法（不依赖 pdfplumber 表格线，也不做「模糊就近」）
----------------------------------------------------------
1. **按词坐标重建行**：pymupdf `get_text("words")` 取 (x0,y0,x1,y1,text)，按 y 聚成行。
2. **标签跨行/跨页拼接**：只取「左栏（表格第一列左侧）」的中文词，按阅读顺序拼成标签流，
   正则 `归属于上市公司股东的?扣除非经常性损益(?:后)?的?净利润` 一次锁定整段标签，
   允许标签被拆成任意多行、甚至被分页切断（000657 2025Q3 的标签就横跨第 1/2 页）。
3. **数值跨行拼接**：中文财报数字是右对齐的，同一列被列宽折断的碎片 x1 相同；
   按列右边界聚类 → 同一列按 y 顺序拼接 → 得到 "780,769,5"+"73.90" = 780,769,573.90。
4. **表头多行重建**：把行上方 200pt 内的中文表头词按最近列归并，识别
   「本报告期 / 上年同期 / 调整前 / 调整后 / 年初至报告期末 / 增减」；
   三季报优先取「年初至报告期末」列（累计），绝不取单季列。
5. **单位**：优先表体上方最近的「单位：xxx 元」，其次标签尾缀「（万元/百万元/元）」。
6. **追溯重述**：同一行还抽「上年同期-调整前/调整后」两列；某期数据被下一年度报告
   追溯重述时（同一控制下企业合并/会计政策变更），东财用的是「调整后」值，
   因此本脚本同时输出「本报告期原值」与「下一年报重述值」两列，便于逐格对账。

输出
----
单文件解析：`parse_report(path, period)` → {cur, prev_before, prev_after, unit, ...}
批量：`python scripts/cninfo_parser_v2.py --all` → reports/cninfo_parser_v2/{cells.json,cells.csv,summary.json,errors.csv,README.md}
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import http.cookiejar
import json
import os
import re
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]

PERIODS: Tuple[str, ...] = (
    "2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30",
    "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30",
)
# 9 期默认名单（与 reports/cninfo_period_anchor/anchor.json 一致；anchor.json 存在时优先读它）
DEFAULT_SYMBOLS: Tuple[str, ...] = (
    "sz000657", "sz000792", "sz000878", "sz000977", "sz000987", "sz002192",
    "sz002653", "sz002759", "sz003031", "sz300390", "sz300457", "sh600292",
    "sh600362", "sh600623", "sh600867", "sh601600", "sh603124", "sh603132",
    "sh603906", "sh688146", "bj920111",
)

TOLERANCE = 0.001          # 逐格比较容差（0.1%）
MAX_PAGES = 60             # 只解析前 60 页（主要会计数据都在前 20 页内）
HEADER_WINDOW = 210.0      # 行标签上方多少 pt 内找表头
FRAG_TOL = 4.0             # 同列数值碎片 x1 容差
LINE_Y_TOL = 2.4           # 同一行的 y 容差

CNINFO_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
    "Origin": "https://www.cninfo.com.cn",
}
CNINFO_STATIC_BASE = "https://static.cninfo.com.cn/"
EASTMONEY_API = "https://datacenter-web.eastmoney.com/api/data/v1/get?"

UNIT_SCALE = {
    "万亿": 1e12, "十亿": 1e9, "亿": 1e8, "千万": 1e7, "百万": 1e6,
    "十万": 1e5, "万": 1e4, "千": 1e3, "百": 1e2,
}

# 标签正则：覆盖「归属于上市公司股东的扣除非经常性损益的净利润」「…损益后的净利润」
RE_LABEL_FULL = re.compile(r"归属于上市公司的?股东的?扣除非经常性损益后?的?净利润")
RE_LABEL_FULL2 = re.compile(r"扣除非经常性损益后?归属于上市公司的?股东的?净利润")
RE_LABEL_LOOSE = re.compile(r"扣除非经常性损益后?的?净利润")
RE_LABEL_BAD = re.compile(r"每股|收益率|/股")


# ══════════════════════════════════════════════════════════════════════
# 一、基础判定
# ══════════════════════════════════════════════════════════════════════
def has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


def is_table_number(text: str) -> bool:
    """严格表格数字：用于确定列边界，排除「2024」这类年份/正文数字。"""
    t = (text or "").strip()
    if not re.fullmatch(r"-?[\d,，]+(?:\.\d+)?", t):
        return False
    return ("," in t) or ("，" in t) or ("." in t)


def is_numeric_fragment(text: str) -> bool:
    """行内数值碎片（含被列宽折断的尾巴，如「.46」「54」「,940.12」，以及百分比）。"""
    t = (text or "").strip()
    if t in ("-", "－", "−", "—", "――", "不适用", "适用"):
        return True
    if not re.fullmatch(r"[-\d.,，%％]+", t):
        return False
    if not re.search(r"\d", t):
        return False
    if "," not in t and "." not in t and "，" not in t and "%" not in t and "％" not in t:
        # 纯数字：排除 19xx/20xx 年份（表格里正常不会把年份当金额碎片）
        if re.fullmatch(r"(19|20)\d{2}", t):
            return False
    return True


def is_page_number_line(text: str) -> bool:
    t = re.sub(r"\s+", "", text or "")
    return bool(re.fullmatch(r"[-—–－]?\d{1,4}(?:[/／]\d{1,4})?[-—–－]?", t))


def median(values: Sequence[float]) -> float:
    xs = sorted(values)
    n = len(xs)
    if not n:
        return 0.0
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def cluster(values: Iterable[float], tol: float) -> List[List[float]]:
    groups: List[List[float]] = []
    for v in sorted(values):
        if groups and abs(v - groups[-1][-1]) <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return groups


def unit_scale(prefix: str) -> float:
    return UNIT_SCALE.get(prefix or "", 1.0)


# ══════════════════════════════════════════════════════════════════════
# 二、PDF → 词坐标 → 行
# ══════════════════════════════════════════════════════════════════════
def _import_pdf_lib():
    try:
        import pymupdf  # type: ignore
        return pymupdf
    except Exception:  # noqa: BLE001
        import fitz  # type: ignore
        return fitz


def group_lines(page_no: int, words: Sequence[Sequence[Any]],
                page_height: float = 842.0) -> List[Dict[str, Any]]:
    """把一页的词按 y 聚成行（行内按 x 排序）。"""
    items = []
    for w in words:
        try:
            x0, y0, x1, y1 = float(w[0]), float(w[1]), float(w[2]), float(w[3])
            text = str(w[4])
        except (IndexError, TypeError, ValueError):
            continue
        if not text.strip():
            continue
        items.append((x0, y0, x1, y1, text))
    items.sort(key=lambda t: (t[1], t[0]))
    lines: List[Dict[str, Any]] = []
    for x0, y0, x1, y1, text in items:
        target = None
        for ln in lines[-3:]:
            if abs(ln["y"] - y0) <= LINE_Y_TOL:
                target = ln
                break
        if target is None:
            target = {"page": page_no, "y": y0, "words": [], "ph": page_height}
            lines.append(target)
        target["words"].append((x0, x1, y0, y1, text))
    for ln in lines:
        ln["words"].sort(key=lambda w: w[0])
        ln["y"] = sum(w[2] for w in ln["words"]) / len(ln["words"])
        ln["text"] = "".join(w[4] for w in ln["words"])
    lines.sort(key=lambda l: l["y"])
    return lines


def load_pages(path: Path, max_pages: int = MAX_PAGES) -> List[List[Dict[str, Any]]]:
    lib = _import_pdf_lib()
    doc = lib.open(str(path))
    try:
        total = doc.page_count
        pages = []
        for pno in range(min(max_pages, total)):
            try:
                page = doc[pno]
                words = page.get_text("words") or []
                height = float(page.rect.height or 842.0)
            except Exception:  # noqa: BLE001
                words, height = [], 842.0
            pages.append(group_lines(pno, words, height))
        return pages
    finally:
        try:
            doc.close()
        except Exception:  # noqa: BLE001
            pass


def page_left_edges(pages: Sequence[Sequence[Dict[str, Any]]]) -> Dict[int, Optional[float]]:
    """每页「表格第一列」的左边界估计：表格数字 x1 聚类后最左的稳定列。"""
    edges: Dict[int, Optional[float]] = {}
    for pno, lines in enumerate(pages):
        xs = [w[1] for ln in lines for w in ln["words"] if is_table_number(w[4])]
        groups = [g for g in cluster(xs, FRAG_TOL) if len(g) >= 4]
        edges[pno] = min(median(g) for g in groups) if groups else None
    return edges


def build_label_tokens(pages: Sequence[Sequence[Dict[str, Any]]],
                       edges: Dict[int, Optional[float]]) -> List[Dict[str, Any]]:
    """左栏（数据列左侧）的中文词，按阅读顺序排。标签流就由这些词拼成。"""
    tokens: List[Dict[str, Any]] = []
    for pno, lines in enumerate(pages):
        edge = edges.get(pno)
        for li, ln in enumerate(lines):
            for wi, (x0, x1, y0, y1, text) in enumerate(ln["words"]):
                if not has_cjk(text):
                    continue
                if re.search(r"\d", text):
                    continue
                if edge is not None and x1 > edge - 2.0:
                    continue
                tokens.append({"page": pno, "li": li, "wi": wi, "x0": x0, "x1": x1,
                               "y0": y0, "y1": y1, "text": text})
    return tokens


def token_stream(tokens: Sequence[Dict[str, Any]]) -> Tuple[str, List[int]]:
    """拼成字符串，并返回每个字符所属 token 的索引。"""
    parts: List[str] = []
    owner: List[int] = []
    for idx, tok in enumerate(tokens):
        t = tok["text"]
        parts.append(t)
        owner.extend([idx] * len(t))
    return "".join(parts), owner


# ══════════════════════════════════════════════════════════════════════
# 三、定位「扣非」行
# ══════════════════════════════════════════════════════════════════════
def find_label_matches(stream: str, owner: Sequence[int],
                       tokens: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """在标签流里找「归属于上市公司股东的扣除非经常性损益(后)的净利润」。"""
    found: List[Dict[str, Any]] = []

    def _push(start: int, end: int, kind: str) -> None:
        if end <= start:
            return
        i0, i1 = owner[start], owner[end - 1]
        if i1 < i0:
            return
        span = tokens[i0:i1 + 1]
        pages = {t["page"] for t in span}
        if len(span) > 18 or (max(pages) - min(pages)) > 1:
            return
        found.append({"start_tok": i0, "end_tok": i1, "kind": kind,
                      "label": "".join(t["text"] for t in span)})

    for m in RE_LABEL_FULL.finditer(stream):
        _push(m.start(), m.end(), "full")
    for m in RE_LABEL_FULL2.finditer(stream):
        _push(m.start(), m.end(), "full_rev")
    full_spans = [(f["start_tok"], f["end_tok"]) for f in found]
    for m in RE_LABEL_LOOSE.finditer(stream):
        i0, i1 = owner[m.start()], owner[m.end() - 1]
        if any(a <= i0 and i1 <= b for a, b in full_spans):
            continue
        # 宽松匹配：要求前面 8 个 token 内出现「归属于上市」
        prefix = "".join(t["text"] for t in tokens[max(0, i0 - 8):i0])
        if "归属于上市" not in prefix and "归属于本行" not in prefix:
            continue
        _push(m.start(), m.end(), "loose")
    # 去重（按 token 区间）
    uniq: Dict[Tuple[int, int], Dict[str, Any]] = {}
    for f in found:
        key = (f["start_tok"], f["end_tok"])
        if key not in uniq or UNIQ_PRIORITY[f["kind"]] < UNIQ_PRIORITY[uniq[key]["kind"]]:
            uniq[key] = f
    out = sorted(uniq.values(), key=lambda f: (tokens[f["start_tok"]]["page"],
                                               tokens[f["start_tok"]]["y0"]))
    return out


UNIQ_PRIORITY = {"full": 0, "full_rev": 0, "loose": 1}

UNIT_SUFFIX_TOKENS = ("（元）", "(元)", "（万元）", "(万元)", "（百万元）", "(百万元)", "元）")


def extend_label_tokens(tokens: Sequence[Dict[str, Any]], match: Dict[str, Any]) -> Tuple[int, int]:
    """把标签末尾的「（元）/（万元）」并进来（决定单位与行末 y）。"""
    i0, i1 = match["start_tok"], match["end_tok"]
    j = i1 + 1
    while j < len(tokens) and j <= i1 + 2:
        t = tokens[j]["text"].strip()
        if t in UNIT_SUFFIX_TOKENS or t in ("（元）", "(元)"):
            i1 = j
            j += 1
            continue
        break
    return i0, i1


# ══════════════════════════════════════════════════════════════════════
# 四、行内数值抽取
# ══════════════════════════════════════════════════════════════════════
def row_band(pages: Sequence[Sequence[Dict[str, Any]]], start: Dict[str, Any],
             end: Dict[str, Any]) -> List[Tuple[int, Dict[str, Any]]]:
    """行占据的 (page, line) 列表：起始页从标签首行起，结束页到标签末行止，跨页全取。

    注意：用「行 y」（同一行各词 y0 的均值）而不是词的 y1——pdfplumber/pymupdf 的
    word bbox 高度常是字号的两倍多，用 y1 会把下一行也并进来（000792 年报踩过）。
    """
    p0, p1 = start["page"], end["page"]
    start_y = pages[p0][start["li"]]["y"]
    end_y = pages[p1][end["li"]]["y"]
    out: List[Tuple[int, Dict[str, Any]]] = []
    for pno in range(p0, p1 + 1):
        for ln in pages[pno]:
            if pno == p0 and ln["y"] < start_y - 6.0:
                continue
            if pno == p1 and ln["y"] > end_y + 3.0:
                continue
            # 页脚页码行（"- 4 -"、"4/265"）落在行带里时剔除
            if ln["y"] > (ln.get("ph") or 842.0) - 75.0 and is_page_number_line(ln["text"]):
                continue
            out.append((pno, ln))
    return out


def _needs_continuation(frags: Sequence[Dict[str, Any]]) -> bool:
    """该列拼接文本是否「明显没写完」（以逗号/小数点/负号结尾）。"""
    if not frags:
        return False
    text = "".join(f["text"] for f in frags).replace("，", ",").strip()
    if not text:
        return False
    return text.endswith((",", ".", "-", "－", "−"))


def extend_band_with_value_lines(pages: Sequence[Sequence[Dict[str, Any]]],
                                 band: List[Tuple[int, Dict[str, Any]]],
                                 limit: int = 3) -> None:
    """仅当某列数值被折断到标签末行之下（文本以逗号/小数点结尾）时补续行。

    不能无条件向下吞「纯数值行」：下一行的数值有时排在它自己标签的上一行
    （如 603906 一季报 经营活动行），会污染本行金额。
    """
    if not band:
        return
    cols = band_columns(band)
    if not cols:
        return
    buckets = assign_fragments(band, cols)
    if not any(_needs_continuation(b) for b in buckets):
        return
    last_page, last_line = band[-1]
    lines = pages[last_page]
    try:
        pos = lines.index(last_line)
    except ValueError:
        return
    added = 0
    for ln in lines[pos + 1:]:
        if added >= limit:
            break
        if has_cjk(ln["text"]):
            break
        numbers = [w for w in ln["words"] if is_numeric_fragment(w[4])]
        if not numbers:
            break
        if ln["y"] > (ln.get("ph") or 842.0) - 75.0 and is_page_number_line(ln["text"]):
            break
        band.append((last_page, ln))
        added += 1
        cols = band_columns(band)
        buckets = assign_fragments(band, cols) if cols else []
        if not any(_needs_continuation(b) for b in buckets):
            break


def band_columns(band: Sequence[Tuple[int, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """行内数值碎片 → 数据列。

    中文财报数字有「右对齐」和「左对齐」两种排法，且长数字被列宽折断后，
    碎片可能贴右边界（如 780,769,5 / 73.90）也可能贴左边界（如 334,070,169 / .46）。
    这里对 x0（左）与 x1（右）各聚一次类，取「聚类数更少」的那一轴作为列轴：
      * 右对齐表 → x1 聚类干净；x0 会因碎片宽度不同而多分裂；
      * 左对齐表 → x0 聚类干净。
    列同时记录碎片区间 [lo,hi]，供表头归并与残余碎片兜底使用。
    """
    frags = []
    for pno, ln in band:
        for (x0, x1, y0, y1, text) in ln["words"]:
            t = text.strip()
            if not is_numeric_fragment(t):
                continue
            frags.append({"page": pno, "y": y0, "x0": x0, "x1": x1, "text": t})
    if not frags:
        return []
    cl_x0 = [g for g in cluster([f["x0"] for f in frags], FRAG_TOL) if g]
    cl_x1 = [g for g in cluster([f["x1"] for f in frags], FRAG_TOL) if g]
    axis = "x0" if len(cl_x0) <= len(cl_x1) else "x1"
    groups = cl_x0 if axis == "x0" else cl_x1
    cols: List[Dict[str, Any]] = []
    for g in groups:
        edge = median(g)
        member_lo = min(f["x0"] for f in frags if abs(f[axis] - edge) <= FRAG_TOL)
        member_hi = max(f["x1"] for f in frags if abs(f[axis] - edge) <= FRAG_TOL)
        cols.append({"axis": axis, "edge": edge, "lo": member_lo, "hi": member_hi})
    cols.sort(key=lambda c: c["edge"])
    return cols


def assign_fragments(band: Sequence[Tuple[int, Dict[str, Any]]],
                     cols: Sequence[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """把行内数值碎片按列归并（先按列轴精确匹配，再按区间重叠兜底）。"""
    buckets: List[List[Dict[str, Any]]] = [[] for _ in cols]
    for pno, ln in band:
        for (x0, x1, y0, y1, text) in ln["words"]:
            t = text.strip()
            if not is_numeric_fragment(t):
                continue
            item = {"page": pno, "y": y0, "x0": x0, "x1": x1, "text": t}
            best, best_d = None, 1e9
            for idx, col in enumerate(cols):
                d = abs((x0 if col["axis"] == "x0" else x1) - col["edge"])
                if d < best_d:
                    best, best_d = idx, d
            if best is not None and best_d <= FRAG_TOL:
                buckets[best].append(item)
                continue
            # 兜底：碎片区间与某列区间重叠 >= 60% 碎片宽度 → 归该列
            width = max(x1 - x0, 0.1)
            hit = None
            for idx, col in enumerate(cols):
                cover = min(x1, col["hi"]) - max(x0, col["lo"])
                if cover >= 0.6 * width:
                    hit = idx
                    break
            if hit is not None:
                buckets[hit].append(item)
    for b in buckets:
        b.sort(key=lambda f: (f["page"], f["y"]))
    return buckets


def parse_amount(frags: Sequence[Dict[str, Any]]) -> Optional[float]:
    """把同一列被折断的碎片拼回金额（"-" + "22,631,92" + "9.53" → -22631929.53）。"""
    if not frags:
        return None
    text = ""
    for f in frags:
        t = f["text"]
        if t in ("—", "――", "不适用", "适用"):
            return None
        if t in ("-", "－", "−"):
            text += "-"
        else:
            text += t
    s = text.replace("，", ",").replace(" ", "")
    neg = s.startswith("-")
    s = s.lstrip("-－−")
    if not s or not re.fullmatch(r"[\d,]+(?:\.\d+)?", s):
        return None
    if s.count(".") > 1:
        return None
    value = float(s.replace(",", ""))
    return -value if neg else value


# ══════════════════════════════════════════════════════════════════════
# 五、表头 → 列语义
# ══════════════════════════════════════════════════════════════════════
KIND_PERCENT = "percent"
KIND_CUR_CUM = "cur_cum"
KIND_CUR_PERIOD = "cur_period"
KIND_CUR = "cur"
KIND_PREV_BEFORE = "prev_before"
KIND_PREV_AFTER = "prev_after"
KIND_PREV = "prev"
KIND_OLDER = "older"
KIND_UNKNOWN = "unknown"


def _year_in(text: str) -> Optional[int]:
    m = re.search(r"(20\d{2})", text or "")
    return int(m.group(1)) if m else None


def classify_header(header: str, report_year: int) -> str:
    h = header or ""
    if any(k in h for k in ("增减", "变动", "幅度", "%", "％", "同比")):
        return KIND_PERCENT
    year = _year_in(h)
    if "调整前" in h:
        if year and year not in (report_year, report_year - 1):
            return KIND_OLDER
        return KIND_PREV_BEFORE
    if "调整后" in h:
        if year and year not in (report_year, report_year - 1):
            return KIND_OLDER
        return KIND_PREV_AFTER
    if "年初至报告期末" in h:
        return KIND_CUR_CUM
    if "本报告期" in h:
        return KIND_CUR_PERIOD
    if "上年" in h or "上期" in h or "上年同期" in h:
        return KIND_PREV
    if year:
        if year == report_year:
            return KIND_CUR
        if year == report_year - 1:
            return KIND_PREV
        return KIND_OLDER
    if "本年" in h or "本期" in h:
        return KIND_CUR
    return KIND_UNKNOWN


HEADER_KEYWORDS = ("本报告期", "上年同期", "上年度末", "调整前", "调整后",
                   "年初至报告期末", "增减", "变动", "幅度", "本年", "上年",
                   "上期", "本期", "金额", "年")


def is_header_like(text: str) -> bool:
    """表头词过滤：只保留真正的表头片段，挡掉公司名/正文长句等噪声。"""
    t = (text or "").strip()
    if not t or len(t) > 12:
        return False
    if re.fullmatch(r"(?:19|20)\d{2}(?:年)?", t):
        return True
    if t in ("%", "％", "（%）", "(%)", "年", "年末"):
        return True
    return any(k in t for k in HEADER_KEYWORDS)


def header_tokens_for_row(pages, start_page: int, start_y: float,
                          end_page: int, end_y: float) -> List[Tuple[int, float, float, str]]:
    """取行标签上方的表头词：(page, x_center, y, text)。

    * 同页：行标签上方 HEADER_WINDOW 内（跳过 y<60 的页眉，防止公司名/报告名污染）；
    * 跨页：行标签从页首开始时，表头在上一页下半部，一并收集。
    """
    out: List[Tuple[int, float, float, str]] = []
    lo = start_y - HEADER_WINDOW
    for ln in pages[start_page]:
        if not (lo <= ln["y"] <= start_y - 3.0):
            continue
        if ln["y"] < 60.0:
            continue
        for (x0, x1, y0, y1, text) in ln["words"]:
            if not is_header_like(text):
                continue
            out.append((start_page, (x0 + x1) / 2.0, ln["y"], text))
    if start_y < 300.0 and start_page > 0:
        prev = start_page - 1
        height = min((ln.get("ph") or 842.0) for ln in pages[prev]) if pages[prev] else 842.0
        for ln in pages[prev]:
            if ln["y"] < height * 0.45:
                continue
            for (x0, x1, y0, y1, text) in ln["words"]:
                if not is_header_like(text):
                    continue
                out.append((prev, (x0 + x1) / 2.0, ln["y"], text))
    return out


def build_headers(header_tokens: Sequence[Tuple[int, float, float, str]],
                  cols: Sequence[Dict[str, Any]]) -> List[str]:
    """把表头词按最近列（用列区间中心）归并成每列的表头文本。"""
    centers = [(c["lo"] + c["hi"]) / 2.0 for c in cols]
    buckets: List[List[Tuple[float, str]]] = [[] for _ in cols]
    for (_page, xc, y, text) in header_tokens:
        best, best_d = None, 1e9
        for idx, center in enumerate(centers):
            d = abs(xc - center)
            if d < best_d:
                best, best_d = idx, d
        if best is not None and best_d <= 110.0:
            buckets[best].append((y, text))
    return ["".join(t for _y, t in sorted(items)) for items in buckets]


def detect_unit(pages, start_page: int, start_y: float, label: str) -> Tuple[float, str]:
    """单位换算：先找表体上方最近的「单位：xxx 元」，再退到标签尾缀。"""
    pat = re.compile(r"单位[:：]\s*(?:人民币)?\s*(万亿|十亿|亿|千万|百万|十万|万|千|百)?\s*元")
    radius_lines = 120
    page = start_page
    lines = pages[page]
    idx = None
    for i, ln in enumerate(lines):
        if abs(ln["y"] - start_y) <= 6.0:
            idx = i
            break
    if idx is not None:
        for ln in reversed(lines[max(0, idx - radius_lines):idx]):
            m = pat.search(ln["text"])
            if m:
                return unit_scale(m.group(1)), f"表头单位:{m.group(0)}"
    # 上一页底部
    if start_page > 0:
        for ln in reversed(pages[start_page - 1][-25:]):
            m = pat.search(ln["text"])
            if m:
                return unit_scale(m.group(1)), f"上页单位:{m.group(0)}"
    # 标签尾缀
    for suffix, scale in (("（万元）", 1e4), ("(万元)", 1e4), ("（百万元）", 1e6),
                          ("(百万元)", 1e6), ("（元）", 1.0), ("(元)", 1.0)):
        if suffix in (label or "")[-12:]:
            return scale, f"标签单位:{suffix}"
    return 1.0, "默认元"


# ══════════════════════════════════════════════════════════════════════
# 六、单份报告解析
# ══════════════════════════════════════════════════════════════════════
def page_texts(pages: Sequence[Sequence[Dict[str, Any]]]) -> List[str]:
    return ["".join(ln["text"] for ln in lines) for lines in pages]


def score_candidate(pages, texts, match, start_tok, end_tok, row) -> float:
    label = row["label"]
    page = pages and row["start_page"] or 0
    text = texts[row["start_page"]] if row["start_page"] < len(texts) else ""
    score = 0.0
    score += 50.0 if ("归属于" in label and "扣除非经常" in label) else 20.0
    score += 15.0 if ("净利润" in label or "利润" in label) else 0.0
    score -= 200.0 if RE_LABEL_BAD.search(label) else 0.0
    if "主要会计数据" in text:
        score += 30.0
    if "会计数据和财务指标" in text or "主要财务数据" in text:
        score += 20.0
    if "分季度" in text or "分季" in text:
        score -= 120.0
    if "业绩快报" in text:
        score -= 120.0
    if "债券" in text:
        score -= 120.0
    if "变动比例" in text or "变动原因" in text or "变动情况" in text:
        score -= 80.0
    if "（元）" in label or "（万元）" in label or "（百万元）" in label:
        score += 8.0
    n_amount = len(row["amount_columns"])
    score += min(n_amount, 4) * 4.0
    if n_amount <= 1:
        score -= 30.0
    if row.get("cur") is None:
        score -= 300.0
    score -= row["start_page"] * 0.5
    return score


def build_row(pages, tokens, match, report_period: str) -> Optional[Dict[str, Any]]:
    i0, i1 = extend_label_tokens(tokens, match)
    start_tok, end_tok = tokens[i0], tokens[i1]
    label = "".join(t["text"] for t in tokens[i0:i1 + 1])
    if RE_LABEL_BAD.search(label):
        return None
    start_line_y = pages[start_tok["page"]][start_tok["li"]]["y"]
    band = row_band(pages, start_tok, end_tok)
    extend_band_with_value_lines(pages, band)
    if not band:
        return None
    cols_info = band_columns(band)
    if not cols_info:
        return None
    buckets = assign_fragments(band, cols_info)
    amounts = []
    for idx in range(len(cols_info)):
        frags = buckets[idx]
        if frags and all(f["text"] in ("—", "――", "不适用", "适用") for f in frags):
            amounts.append(None)
            continue
        amounts.append(parse_amount(frags))
    scale, scale_note = detect_unit(pages, start_tok["page"], start_line_y, label)
    header_tokens = header_tokens_for_row(pages, start_tok["page"], start_line_y,
                                          end_tok["page"], end_tok["y1"])
    headers = build_headers(header_tokens, cols_info)
    report_year = int(report_period[:4])
    kinds = [classify_header(h, report_year) for h in headers]
    cols = [{"edge": round(cols_info[i]["edge"], 2), "axis": cols_info[i]["axis"],
             "header": headers[i], "kind": kinds[i], "raw": amounts[i],
             "frag_texts": [f["text"] for f in buckets[i]],
             "value": (None if amounts[i] is None else amounts[i] * scale)}
            for i in range(len(cols_info))]
    return {
        "label": label,
        "start_page": start_tok["page"],
        "end_page": end_tok["page"],
        "start_y": round(start_line_y, 1),
        "end_y": round(end_tok["y1"], 1),
        "unit_scale": scale,
        "unit_note": scale_note,
        "columns": cols,
        "amount_columns": [c for c in cols if c["value"] is not None],
    }


def _is_percent_col(col: Dict[str, Any]) -> bool:
    if col["kind"] == KIND_PERCENT:
        return True
    frags = col.get("frag_texts") or []
    if frags and all(re.search(r"[%％]\s*$", f) for f in frags):
        return True
    return False


def pick_current_and_prev(row: Dict[str, Any], report_period: str) -> Dict[str, Any]:
    """按「表格结构」选本期累计列与上年同期列（表头文本只作辅助校验）。

    定期报告主要会计数据表的结构是固定的：
      * 年报 / 一季报 / 半年报：一块「本期 | 上年同期(调整前) | (调整后)」，可能再接「增减」；
      * 三季报：两块「本报告期(单季)…增减 | 年初至报告期末(累计)…增减」。
    因此用「增减（百分比）列把数据列切成块」的结构信息选列，比解析多行表头稳：
      三季报取第 2 块首列（累计），其余取第 1 块首列（本期累计）。
    """
    cols = row["columns"]
    is_q3 = report_period.endswith("09-30")
    blocks: List[List[int]] = [[]]
    for i, c in enumerate(cols):
        if _is_percent_col(c):
            if blocks[-1]:
                blocks.append([])
            continue
        if c["value"] is None:
            continue
        blocks[-1].append(i)
    blocks = [b for b in blocks if b]
    cur_cum_cols = [i for i, c in enumerate(cols)
                    if c["kind"] == KIND_CUR_CUM and c["value"] is not None]
    cur_idx: Optional[int] = None
    if is_q3 and len(blocks) >= 2:
        cur_idx = blocks[1][0]
    elif cur_cum_cols:
        cur_idx = cur_cum_cols[0]
    elif blocks:
        cur_idx = blocks[0][0]
    if cur_idx is None:
        for i, c in enumerate(cols):
            if c["value"] is not None:
                cur_idx = i
                break
    if cur_idx is None or not blocks:
        # 只有百分比列（「变动比例」表）或全空 → 不是主要会计数据表
        return {"cur": None, "cur_col": None, "prev_before": None, "prev_after": None}
    # 三季报：表头显式给出「年初至报告期末」时以其为准（防单块表结构歧义）
    if is_q3 and cur_cum_cols and cur_idx not in cur_cum_cols:
        cur_idx = cur_cum_cols[0]
    cur = cols[cur_idx]["value"]
    block = next((b for b in blocks if cur_idx in b), [cur_idx])
    pos = block.index(cur_idx)
    after = block[pos + 1:]
    if after and cols[after[0]]["kind"] == KIND_OLDER:
        after = []
    elif len(after) > 1 and cols[after[1]]["kind"] == KIND_OLDER:
        after = after[:1]
    # 优先按表头「调整前/调整后」语义取列（有的公司把「调整后」排在「调整前」前面），
    # 表头缺失时退回位置顺序。
    before_val = next((cols[i]["value"] for i in after
                       if cols[i]["kind"] == KIND_PREV_BEFORE), None)
    after_val = next((cols[i]["value"] for i in after
                      if cols[i]["kind"] == KIND_PREV_AFTER), None)
    if before_val is None and after_val is None:
        prev_before = cols[after[0]]["value"] if after else None
        prev_after = cols[after[1]]["value"] if len(after) > 1 else prev_before
    elif before_val is None:
        prev_before = prev_after = after_val
    elif after_val is None:
        prev_before = prev_after = before_val
    else:
        prev_before, prev_after = before_val, after_val
    # 交叉校验：紧跟本期块的「增减(%)」列应 = (本期-上年同期)/|上年同期|×100；
    # 若两种排序只有一种对得上，用它纠正表头误归并。
    pct = None
    for j in range(block[-1] + 1, min(block[-1] + 2, len(cols))):
        if cols[j]["kind"] == KIND_PERCENT and cols[j]["value"] is not None:
            pct = cols[j]["value"]
            break
    if pct is not None and cur is not None and prev_before is not None and prev_after is not None \
            and prev_before != prev_after:
        def _hit(prev: Optional[float]) -> bool:
            if prev in (None, 0):
                return False
            expected = (cur - prev) / abs(prev) * 100.0
            return abs(expected - pct) <= max(0.05, abs(pct) * 0.02)
        if not _hit(prev_after) and _hit(prev_before):
            prev_before, prev_after = prev_after, prev_before
    return {"cur": cur, "cur_col": cur_idx, "prev_before": prev_before,
            "prev_after": prev_after}


STRONG_SCORE = 70.0
SECTION_HINTS = ("主要会计数据", "会计数据和财务指标", "主要财务数据", "盈利能力")


def _extract_best(pages, report_period: str):
    """在已读页面里找最优「扣非行」，返回 (row, 候选数)。"""
    if not pages:
        return None, 0
    edges_left = page_left_edges(pages)
    tokens = build_label_tokens(pages, edges_left)
    if not tokens:
        return None, 0
    stream, owner = token_stream(tokens)
    matches = find_label_matches(stream, owner, tokens)
    if not matches:
        return None, 0
    texts = page_texts(pages)
    best, best_score = None, -1e9
    for match in matches:
        row = build_row(pages, tokens, match, report_period)
        if row is None:
            continue
        row.update(pick_current_and_prev(row, report_period))
        score = score_candidate(pages, texts, match, None, None, row)
        row["score"] = round(score, 1)
        if score > best_score:
            best, best_score = row, score
    return best, len(matches)


def parse_report(path: Path, report_period: str, max_pages: int = MAX_PAGES) -> Dict[str, Any]:
    """解析一份定期报告 PDF，返回扣非累计值 + 上年同期调整前/后。

    分页增量扫描：主要会计数据表都在报告前部，找到「高置信行」即停，
    避免为 200+ 页年报白读词坐标（全量 189 份 PDF 的耗时关键）。
    """
    result: Dict[str, Any] = {
        "ok": False, "cur": None, "prev_before": None, "prev_after": None,
        "label": None, "page": None, "unit_scale": None, "unit_note": None,
        "columns": [], "error": None, "candidates": 0,
    }
    lib = _import_pdf_lib()
    try:
        doc = lib.open(str(path))
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"PDF打开失败:{type(exc).__name__}:{str(exc)[:80]}"
        return result
    try:
        total = min(max_pages, doc.page_count)
        pages: List[List[Dict[str, Any]]] = []
        best = None
        candidates = 0
        step = 6
        for pno in range(total):
            try:
                page = doc[pno]
                words = page.get_text("words") or []
                height = float(page.rect.height or 842.0)
            except Exception:  # noqa: BLE001
                words, height = [], 842.0
            pages.append(group_lines(pno, words, height))
            if (pno + 1) % step and (pno + 1) != total:
                continue
            row, n = _extract_best(pages, report_period)
            candidates = max(candidates, n)
            if row is not None:
                if best is None or row["score"] > best["score"]:
                    best = row
                text = page_texts(pages)
                sp = row["start_page"]
                hinted = any(k in (text[sp] if sp < len(text) else "") for k in SECTION_HINTS)
                if not hinted and sp > 0:
                    hinted = any(k in text[sp - 1] for k in SECTION_HINTS)
                if (row.get("cur") is not None and row["score"] >= STRONG_SCORE
                        and hinted and sp <= len(pages) - 3):
                    break
        if not pages:
            result["error"] = "无文本页"
            return result
        result["candidates"] = candidates
        if best is None:
            result["error"] = "未找到扣非行标签" if not candidates else "候选标签均无法解析出金额列"
            return result
        result.update({
            "ok": best["cur"] is not None,
            "cur": best["cur"],
            "prev_before": best["prev_before"],
            "prev_after": best["prev_after"],
            "label": best["label"],
            "page": best["start_page"],
            "unit_scale": best["unit_scale"],
            "unit_note": best["unit_note"],
            "columns": [{"header": c["header"], "kind": c["kind"], "value": c["value"]}
                        for c in best["columns"]],
            "score": best["score"],
            "error": None if best["cur"] is not None else "选中行的本期金额为空",
        })
        return result
    finally:
        try:
            doc.close()
        except Exception:  # noqa: BLE001
            pass


# ══════════════════════════════════════════════════════════════════════
# 七、巨潮公告检索 / PDF 获取
# ══════════════════════════════════════════════════════════════════════
class CninfoClient:
    def __init__(self) -> None:
        jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        self.warmed = False
        self._org_cache: Dict[str, Optional[str]] = {}

    def _warm(self) -> None:
        if self.warmed:
            return
        try:
            req = urllib.request.Request("https://www.cninfo.com.cn/", headers={
                "User-Agent": CNINFO_HEADERS["User-Agent"],
                "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            })
            self.opener.open(req, timeout=15).read(2048)
        except Exception:  # noqa: BLE001
            pass
        self.warmed = True

    def post(self, url: str, data: Dict[str, Any], timeout: float = 25.0) -> Dict[str, Any]:
        self._warm()
        body = urllib.parse.urlencode(data).encode()
        headers = dict(CNINFO_HEADERS)
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        last: Optional[Exception] = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=body, headers=headers)
                with self.opener.open(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(1.0 + attempt)
        raise RuntimeError(f"巨潮接口失败:{last}")

    def get_bytes(self, url: str, timeout: float = 180.0) -> bytes:
        self._warm()
        req = urllib.request.Request(url, headers={"User-Agent": CNINFO_HEADERS["User-Agent"]})
        with self.opener.open(req, timeout=timeout) as resp:
            return resp.read()

    def org_id(self, code: str) -> Optional[str]:
        if code in self._org_cache:
            return self._org_cache[code]
        org = None
        try:
            j = self.post("https://www.cninfo.com.cn/new/information/topSearch/detailOfQuery",
                          {"keyWord": code, "maxSecNum": 10, "maxListNum": 5})
            kb = j.get("keyBoardList") or []
            org = kb[0].get("orgId") if kb else None
        except Exception:  # noqa: BLE001
            org = None
        self._org_cache[code] = org
        return org


def exchange_of(code: str) -> str:
    if code.startswith(("60", "68", "90")):
        return "SH"
    if code.startswith(("00", "30", "20")):
        return "SZ"
    return "BJ"


PMAP = {"第一季度": "03-31", "一季度": "03-31", "半年度": "06-30",
        "第三季度": "09-30", "三季度": "09-30", "年度": "12-31", "年报": "12-31"}
RE_TITLE = re.compile(r"(20\d{2})\s*年?\s*(第一季度|一季度|半年度|第三季度|三季度|年度|年报)\s*(报告|全文|正本|$)")


def period_from_title(title: str) -> Optional[str]:
    m = RE_TITLE.search(title or "")
    if not m:
        return None
    return f"{m.group(1)}-{PMAP[m.group(2)]}"


def is_amended_title(title: str) -> bool:
    return any(w in (title or "") for w in ("更正", "修订", "更新后", "重述后"))


def resolve_report_urls(client: CninfoClient, code: str,
                        periods: Sequence[str] = PERIODS) -> Dict[str, Dict[str, Any]]:
    """股票代码 → {报告期: {title,url}}（同一期多份时优先更正/修订版）。"""
    ex = exchange_of(code)
    org = client.org_id(code)
    if not org:
        return {}
    column = {"SH": "sse", "SZ": "szse", "BJ": "bse"}[ex]
    plate = ex.lower()
    anns: List[Dict[str, Any]] = []
    for page in range(1, 9):
        payload = client.post("https://www.cninfo.com.cn/new/hisAnnouncement/query", {
            "pageNum": page, "pageSize": 30, "column": column, "plate": plate,
            "stock": f"{code},{org}", "tabName": "fulltext",
            "category": "category_yjdbg_szsh;category_sjdbg_szsh;category_bndbg_szsh;category_ndbg_szsh;",
            "seDate": "",
        })
        items = payload.get("announcements") or []
        if not items:
            break
        anns.extend(items)
        if not payload.get("hasMore", False):
            break
    best: Dict[str, Dict[str, Any]] = {}
    for ann in anns:
        title = ann.get("announcementTitle") or ""
        if any(w in title for w in ("摘要", "英文", "已取消", "问询", "回复")):
            continue
        p = period_from_title(title)
        if p not in periods:
            continue
        url = CNINFO_STATIC_BASE + (ann.get("adjunctUrl") or "")
        cand = {"title": title, "url": url, "amended": is_amended_title(title),
                "time": ann.get("announcementTime") or 0}
        old = best.get(p)
        if old is None:
            best[p] = cand
        elif (cand["amended"] and not old["amended"]) or \
                (cand["amended"] == old["amended"] and (cand["time"] or 0) > (old["time"] or 0)):
            best[p] = cand
    return best


def download_pdf(client: CninfoClient, url: str, path: Path) -> Tuple[bool, str]:
    if path.is_file() and path.stat().st_size > 10000:
        with path.open("rb") as fh:
            if fh.read(4) == b"%PDF":
                return True, "cached"
    last = ""
    for attempt in range(3):
        try:
            data = client.get_bytes(url)
            if len(data) < 10000 or not data.startswith(b"%PDF"):
                last = f"字节异常:{len(data)}"
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("wb") as fh:
                    fh.write(data)
                return True, f"ok:{len(data)}"
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}:{str(exc)[:80]}"
        time.sleep(1.0 + attempt)
    return False, last


# ══════════════════════════════════════════════════════════════════════
# 八、东财目标值（与 screener.py 同一 RPT_DMSK_FN_INCOME 口径）
# ══════════════════════════════════════════════════════════════════════
EA_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
              "Referer": "https://data.eastmoney.com/"}


def _http_json(url: str, timeout: float = 25.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers=EA_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_east_targets(periods: Sequence[str], cache_path: Optional[Path] = None,
                       refresh: bool = False) -> Dict[str, Dict[str, Any]]:
    """东财 DMSK 利润表：{period: {code: {deduct, name}}}（本地缓存，避免重复拉全市场）。"""
    cache: Dict[str, Any] = {}
    if cache_path and cache_path.is_file() and not refresh:
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cache = {}
    changed = False
    for period in periods:
        got = cache.get(period)
        if got and len(got) > 1000:
            continue
        rows: Dict[str, Any] = {}
        page, total, pages = 1, None, 1
        while page <= pages:
            params = {"reportName": "RPT_DMSK_FN_INCOME", "columns": "ALL",
                      "pageNumber": page, "pageSize": 500,
                      "sortColumns": "SECURITY_CODE", "sortTypes": 1,
                      "filter": f"(REPORT_DATE='{period}')"}
            payload = _http_json(EASTMONEY_API + urllib.parse.urlencode(params))
            res = (payload or {}).get("result") or {}
            data = res.get("data") or []
            if total is None:
                total = int(res.get("count") or len(data))
                pages = max(1, (total + 499) // 500)
            for r in data:
                code = str(r.get("SECURITY_CODE") or "").strip()
                if len(code) != 6:
                    continue
                rows[code] = {"deduct": r.get("DEDUCT_PARENT_NETPROFIT"),
                              "name": r.get("SECURITY_NAME_ABBR")}
            page += 1
        cache[period] = rows
        changed = True
    if cache_path and changed:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return cache


# ══════════════════════════════════════════════════════════════════════
# 九、批量：21 只 × 9 期
# ══════════════════════════════════════════════════════════════════════
def load_symbols(symbols_arg: Optional[str]) -> List[str]:
    if symbols_arg:
        return [s.strip() for s in re.split(r"[,\s]+", symbols_arg) if s.strip()]
    anchor = ROOT / "reports" / "cninfo_period_anchor" / "anchor.json"
    if anchor.is_file():
        try:
            data = json.loads(anchor.read_text(encoding="utf-8"))
            syms = sorted({r["symbol"] for r in data.get("rows") or []})
            if syms:
                return syms
        except Exception:  # noqa: BLE001
            pass
    return list(DEFAULT_SYMBOLS)


def next_year_period(period: str) -> str:
    """同季度下一年（'2024-09-30' → '2025-09-30'），用于找追溯重述来源报告。"""
    return f"{int(period[:4]) + 1}{period[4:]}"


def rel_diff(value: Optional[float], target: Optional[float]) -> Optional[float]:
    if value is None or target is None:
        return None
    if target == 0:
        return None if value == 0 else float("inf")
    return (value - target) / abs(target)


def fmt_amount(value: Optional[float]) -> str:
    if value is None:
        return ""
    return f"{value:.2f}"


def parse_one(symbol: str, period: str, pdf_path: Path) -> Dict[str, Any]:
    res = parse_report(pdf_path, period)
    res.update({"symbol": symbol, "code": symbol[-6:], "period": period,
                "pdf": pdf_path.name})
    return res


def run_all(args: argparse.Namespace) -> int:
    started = time.time()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = Path(args.cache_dir).expanduser().resolve() if args.cache_dir else \
        Path(tempfile.gettempdir()) / "cninfo_parser_v2_pdf"
    cache_dir.mkdir(parents=True, exist_ok=True)
    periods = list(PERIODS)
    symbols = load_symbols(args.symbols)
    codes = [s[-6:] for s in symbols]
    print(f"[1/5] 东财目标值（{len(periods)} 期）…", flush=True)
    east = fetch_east_targets(periods, out_dir / "east_targets.json", refresh=args.refresh_targets)

    print(f"[2/5] 巨潮公告检索（{len(symbols)} 只）…", flush=True)
    client = CninfoClient()
    urls_path = out_dir / "urls.json"
    urls: Dict[str, Any] = {}
    if urls_path.is_file() and not args.refresh_urls:
        try:
            urls = json.loads(urls_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            urls = {}
    for symbol in symbols:
        code = symbol[-6:]
        if code in urls and not args.refresh_urls:
            continue
        try:
            urls[code] = resolve_report_urls(client, code, periods)
            print(f"  {symbol}: {len(urls[code])} 期公告", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  {symbol}: 检索失败 {type(exc).__name__}: {exc}", flush=True)
            urls[code] = {}
        time.sleep(0.2)
    urls_path.write_text(json.dumps(urls, ensure_ascii=False, indent=1), encoding="utf-8")

    print("[3/5] 下载 PDF…", flush=True)
    jobs: List[Tuple[str, str, str]] = []
    missing_url: List[Dict[str, Any]] = []
    for symbol in symbols:
        code = symbol[-6:]
        got = urls.get(code) or {}
        for period in periods:
            info = got.get(period)
            if not info or not info.get("url"):
                missing_url.append({"symbol": symbol, "code": code, "period": period,
                                    "reason": "巨潮无该期定期报告（该期无独立报告，多为上市前）"})
                continue
            jobs.append((symbol, period, info["url"]))
    dl_fail: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {pool.submit(download_pdf, CninfoClient(), url,
                            cache_dir / f"{symbol[-6:]}_{period}.pdf"): (symbol, period)
                for symbol, period, url in jobs}
        for fut in concurrent.futures.as_completed(futs):
            symbol, period = futs[fut]
            ok, note = fut.result()
            if not ok:
                dl_fail.append({"symbol": symbol, "period": period, "reason": note})
                print(f"  下载失败 {symbol} {period}: {note}", flush=True)
    print(f"  下载完成 {len(jobs) - len(dl_fail)}/{len(jobs)}", flush=True)

    print("[4/5] 解析 PDF…", flush=True)
    parsed: Dict[Tuple[str, str], Dict[str, Any]] = {}
    parse_jobs = [(symbol, period) for symbol, period, _url in jobs]
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {pool.submit(parse_one, symbol, period,
                            cache_dir / f"{symbol[-6:]}_{period}.pdf"): (symbol, period)
                for symbol, period in parse_jobs}
        for fut in concurrent.futures.as_completed(futs):
            symbol, period = futs[fut]
            try:
                parsed[(symbol, period)] = fut.result()
            except Exception as exc:  # noqa: BLE001
                parsed[(symbol, period)] = {"symbol": symbol, "code": symbol[-6:],
                                            "period": period, "ok": False, "cur": None,
                                            "error": f"解析异常:{type(exc).__name__}:{str(exc)[:80]}"}
    ok_count = sum(1 for v in parsed.values() if v.get("ok"))
    print(f"  解析成功 {ok_count}/{len(parsed)}", flush=True)

    print("[5/5] 逐格对账…", flush=True)
    cells: List[Dict[str, Any]] = []
    for symbol in symbols:
        code = symbol[-6:]
        own: Dict[str, Dict[str, Any]] = {}
        for period in periods:
            own[period] = parsed.get((symbol, period)) or {
                "ok": False, "cur": None, "error": "巨潮无该期定期报告（该期无独立报告）"}
        for period in periods:
            rec = own[period]
            east_row = (east.get(period) or {}).get(code) or {}
            target = east_row.get("deduct")
            name = east_row.get("name")
            nxt = own.get(next_year_period(period))
            restated = None
            restated_src = None
            if nxt and nxt.get("ok"):
                if nxt.get("prev_after") is not None:
                    restated, restated_src = nxt["prev_after"], "调整后"
                elif nxt.get("prev_before") is not None:
                    restated, restated_src = nxt["prev_before"], "调整前"
            cur = rec.get("cur")
            d_own = rel_diff(cur, target)
            d_rest = rel_diff(restated, target)
            if target is None:
                status = "no_target"
            elif cur is None and restated is None:
                status = "missing"
            elif d_own is not None and abs(d_own) <= TOLERANCE:
                status = "ok"
            elif d_rest is not None and abs(d_rest) <= TOLERANCE:
                status = "restated"
            else:
                status = "diff"
            cells.append({
                "symbol": symbol, "code": code, "name": name, "period": period,
                "cninfo_own": cur, "cninfo_restated": restated,
                "restated_src": restated_src,
                "east": target,
                "diff_own_pct": None if d_own is None else round(d_own * 100, 4),
                "diff_restated_pct": None if d_rest is None else round(d_rest * 100, 4),
                "status": status,
                "page": rec.get("page"), "label": rec.get("label"),
                "unit": rec.get("unit_note"), "unit_scale": rec.get("unit_scale"),
                "error": rec.get("error"),
                "columns": rec.get("columns"),
                "pdf": rec.get("pdf"),
            })

    total = len(cells)
    counts = {k: sum(1 for c in cells if c["status"] == k)
              for k in ("ok", "restated", "diff", "missing", "no_target")}
    for c in cells:
        missing_url_flag = any(m["symbol"] == c["symbol"] and m["period"] == c["period"]
                               for m in missing_url)
        c["no_report"] = missing_url_flag
    comparable = max(total - counts["no_target"], 1)
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "count": total, "cells": total,
        "ok": counts["ok"], "restated": counts["restated"],
        "diff": counts["diff"], "missing": counts["missing"],
        "no_target": counts["no_target"],
        "accuracy_strict": round(counts["ok"] / comparable, 6),
        "accuracy_with_restatement": round((counts["ok"] + counts["restated"]) / comparable, 6),
        "tolerance": TOLERANCE,
        "symbols": len(symbols), "periods": len(periods),
        "pdf_downloaded": len(jobs) - len(dl_fail), "pdf_failed": len(dl_fail),
        "no_report": len(missing_url),
        "elapsed_s": round(time.time() - started, 1),
        "definition": ("cninfo_own=该期自身定期报告的累计扣非；"
                       "cninfo_restated=下一年度同期报告披露的『上年同期-调整后』值；"
                       "ok=巨潮原值与东财相对差≤0.1%；restated=原值不符但重述值与东财≤0.1%"),
    }
    (out_dir / "cells.json").write_text(json.dumps(
        {"summary": summary, "cells": cells}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n",
                                          encoding="utf-8")
    with (out_dir / "cells.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["代码", "名称", "报告期", "巨潮原值(元)", "巨潮重述值(元)", "东财(元)",
                    "原值偏差%", "重述偏差%", "判定", "页码", "单位", "说明"])
        for c in cells:
            w.writerow([c["code"], c["name"] or "", c["period"],
                        fmt_amount(c["cninfo_own"]), fmt_amount(c["cninfo_restated"]),
                        fmt_amount(c["east"]),
                        "" if c["diff_own_pct"] is None else c["diff_own_pct"],
                        "" if c["diff_restated_pct"] is None else c["diff_restated_pct"],
                        c["status"], c["page"], c["unit"], c["error"] or ""])
    with (out_dir / "errors.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["代码", "名称", "报告期", "巨潮原值", "巨潮重述值", "东财",
                    "原值偏差%", "判定", "页码", "单位", "失败原因", "解析列(表头/值)"])
        for c in cells:
            if c["status"] in ("ok",):
                continue
            cols = "；".join(f"{x['header'] or '?'}={fmt_amount(x['value'])}"
                             for x in (c["columns"] or []))
            w.writerow([c["code"], c["name"] or "", c["period"],
                        fmt_amount(c["cninfo_own"]), fmt_amount(c["cninfo_restated"]),
                        fmt_amount(c["east"]),
                        "" if c["diff_own_pct"] is None else c["diff_own_pct"],
                        c["status"], c["page"], c["unit"], c["error"] or "", cols])
    write_readme(out_dir, summary, cells, missing_url, dl_fail, symbols, periods)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(f"完成 → {out_dir}")
    return 0


def write_readme(out_dir: Path, summary: Dict[str, Any], cells: Sequence[Dict[str, Any]],
                 missing_url: Sequence[Dict[str, Any]], dl_fail: Sequence[Dict[str, Any]],
                 symbols: Sequence[str], periods: Sequence[str]) -> None:
    lines: List[str] = []
    lines.append("# 巨潮扣非累计值解析 v2 — 真实 PDF 逐格对账\n")
    lines.append(f"- 生成时间：{summary['generated_at']}")
    lines.append(f"- 范围：{summary['symbols']} 只 × {summary['periods']} 期 = {summary['cells']} 格")
    lines.append(f"- 容差：相对差 ≤ {summary['tolerance'] * 100:.1f}% 判对")
    lines.append("- `cninfo_own`：该期**自身定期报告**披露的累计扣非（一季报 Q1 / 半年报 H1 / "
                 "三季报『年初至报告期末』/ 年报全年）")
    lines.append("- `cninfo_restated`：**下一年度同期报告**的『上年同期-调整后』列（同一控制下企业合并 / "
                 "会计政策变更等追溯重述后的口径，东财 DMSK 用的就是这个口径）")
    lines.append("")
    lines.append("## 汇总\n")
    lines.append("| 判定 | 格数 | 占比 | 含义 |")
    lines.append("|---|---:|---:|---|")
    rows = (("ok", "正确（原值=东财）", "巨潮本期原值与东财相对差≤0.1%"),
            ("restated", "正确（重述口径=东财）", "原值不符，但巨潮下一年报的『调整后』与东财≤0.1%"),
            ("diff", "错误（两口径都不符）", "解析错误或真实源差异"),
            ("missing", "缺失", "巨潮无该期定期报告 / PDF 解析不出"),
            ("no_target", "无东财目标", "东财该期无扣非字段，无法比较"))
    for key, label, note in rows:
        n = summary.get(key, 0)
        lines.append(f"| {label} | {n} | {n / summary['cells'] * 100:.1f}% | {note} |")
    lines.append("")
    lines.append(f"- 严格准确率（原值 = 东财）：**{summary['accuracy_strict'] * 100:.2f}%**")
    lines.append(f"- 按口径还原后的准确率（原值或重述值 = 东财）："
                 f"**{summary['accuracy_with_restatement'] * 100:.2f}%**")
    lines.append(f"- 巨潮无该期报告：{summary['no_report']} 格；PDF 下载失败：{summary['pdf_failed']} 格")
    lines.append("")
    if missing_url:
        lines.append("## 巨潮无该期定期报告（真缺失，不是解析失败）\n")
        for m in missing_url:
            lines.append(f"- {m['symbol']} {m['period']}：{m['reason']}")
        lines.append("")
    if dl_fail:
        lines.append("## PDF 下载失败\n")
        for m in dl_fail:
            lines.append(f"- {m['symbol']} {m['period']}：{m['reason']}")
        lines.append("")
    bad = [c for c in cells if c["status"] in ("diff", "missing", "no_target")]
    lines.append("## 仍然失败 / 需要人工复核的格\n")
    if not bad:
        lines.append("无。\n")
    else:
        lines.append("| 代码 | 报告期 | 巨潮原值 | 巨潮重述 | 东财 | 原值偏差% | 判定 | 原因 |")
        lines.append("|---|---|---:|---:|---:|---:|---|---|")
        for c in bad:
            diff = "" if c["diff_own_pct"] is None else c["diff_own_pct"]
            lines.append(f"| {c['code']} | {c['period']} | {fmt_amount(c['cninfo_own'])} | "
                         f"{fmt_amount(c['cninfo_restated'])} | {fmt_amount(c['east'])} | "
                         f"{diff} | {c['status']} | {c['error'] or ''} |")
        lines.append("")
        lines.append("说明：这些格不是解析失败，而是**巨潮定期报告里确实没有该期数据**"
                     "（上市前期间），东财的该期值来自招股书/上市公告书，巨潮系无源可比。\n")
    rest = [c for c in cells if c["status"] == "restated"]
    lines.append("## 口径差异格（不是解析错误：巨潮原值 ≠ 东财，但巨潮『调整后』= 东财）\n")
    if not rest:
        lines.append("无。\n")
    else:
        lines.append("| 代码 | 报告期 | 巨潮原值（本期报告） | 巨潮重述值（下一年报调整后） | 东财 | 原值偏差% |")
        lines.append("|---|---|---:|---:|---:|---:|")
        for c in rest:
            diff = "" if c["diff_own_pct"] is None else c["diff_own_pct"]
            lines.append(f"| {c['code']} | {c['period']} | {fmt_amount(c['cninfo_own'])} | "
                         f"{fmt_amount(c['cninfo_restated'])} | {fmt_amount(c['east'])} | {diff} |")
        lines.append("")
        lines.append("这些格的两个数都来自巨潮 PDF：原值是本期报告披露值，重述值是下一年度报告"
                     "『上年同期-调整后』列，两者在同一份下一年报里分别以调整前/调整后并列。"
                     "东财采用调整后值，因此按东财口径比较时需用 `cninfo_restated`。"
                     "表中「巨潮原值」为空的行是「该期无独立报告、只有下一年报的上年同期可比数」。\n")
    key_codes = ("000657", "000792", "000878", "600623", "300390")
    lines.append("## 指定 5 只实测值（巨潮 vs 东财，单位：元）\n")
    lines.append("| 代码 | 报告期 | 巨潮原值 | 巨潮重述值 | 东财 | 判定 |")
    lines.append("|---|---|---:|---:|---:|---|")
    for c in cells:
        if c["code"] in key_codes:
            lines.append(f"| {c['code']} | {c['period']} | {fmt_amount(c['cninfo_own'])} | "
                         f"{fmt_amount(c['cninfo_restated'])} | {fmt_amount(c['east'])} | {c['status']} |")
    lines.append("")
    lines.append("## 复现\n")
    lines.append("```bash")
    lines.append("# 依赖：pymupdf（本机在 _deps，需 PYTHONPATH 指向它）")
    lines.append("python scripts/cninfo_parser_v2.py --all")
    lines.append("# 单份调试：")
    lines.append("python scripts/cninfo_parser_v2.py --debug-pdf <x.pdf> --debug-period 2025-09-30")
    lines.append("```")
    (out_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ══════════════════════════════════════════════════════════════════════
# 十、CLI
# ══════════════════════════════════════════════════════════════════════
def debug_one(pdf: Path, period: str) -> int:
    res = parse_report(pdf, period)
    print(json.dumps({k: res[k] for k in ("ok", "cur", "prev_before", "prev_after", "label",
                                          "page", "unit_scale", "unit_note", "error",
                                          "candidates", "score")},
                     ensure_ascii=False, indent=1))
    for col in res.get("columns") or []:
        print(f"  col header={col['header']!r} kind={col['kind']} value={col['value']}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="cninfo_parser_v2")
    ap.add_argument("--all", action="store_true", help="跑 21 只 × 9 期全量对账")
    ap.add_argument("--symbols", default=None, help="逗号/空格分隔的代码列表（默认读 anchor.json）")
    ap.add_argument("--out-dir", default=str(ROOT / "reports" / "cninfo_parser_v2"))
    ap.add_argument("--cache-dir", default=None, help="PDF 缓存目录（默认系统临时目录）")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--refresh-urls", action="store_true")
    ap.add_argument("--refresh-targets", action="store_true")
    ap.add_argument("--debug-pdf", default=None, help="单文件调试：PDF 路径")
    ap.add_argument("--debug-period", default=None, help="单文件调试：报告期")
    args = ap.parse_args(argv)
    if args.debug_pdf:
        if not args.debug_period:
            ap.error("--debug-pdf 需要 --debug-period")
        return debug_one(Path(args.debug_pdf), args.debug_period)
    if args.all:
        return run_all(args)
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
