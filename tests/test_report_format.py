"""报告层 · 格式与转义测试（离线、纯函数，不依赖 engine/data/pipeline）。

覆盖 ``tas/report/format.py``：数字/百分比/比例/整数格式化、NaN/None → —、
HTML 转义（``<script>`` 注入）、方向徽章、表格、通用短文本。
"""
from __future__ import annotations

import pytest

from tas.report.format import (
    DASH,
    Html,
    badge,
    compact_value,
    dir_chip,
    esc,
    fmt_bool,
    fmt_int,
    fmt_num,
    fmt_pct,
    fmt_ratio,
    fmt_signed,
    fmt_text,
    is_missing,
    kv_table,
    table,
)


# ---------------------------------------------------------------------------
# 数字格式
# ---------------------------------------------------------------------------
class TestNumberFormat:
    def test_fmt_num_two_digits_default(self):
        assert fmt_num(1.23456) == "1.23"
        assert fmt_num(-2.5) == "-2.50"
        assert fmt_num(0) == "0.00"
        assert fmt_num(1) == "1.00"
        assert fmt_num(3.14159, digits=4) == "3.1416"
        assert fmt_num(1.234, digits=0) == "1"

    @pytest.mark.parametrize(
        "missing",
        [None, float("nan"), float("inf"), float("-inf"), True, "不是数字"],
    )
    def test_fmt_num_missing_shows_dash(self, missing):
        assert fmt_num(missing) == DASH

    def test_fmt_num_custom_dash(self):
        assert fmt_num(None, dash="n/a") == "n/a"

    def test_fmt_pct(self):
        assert fmt_pct(3.14159) == "3.14%"
        assert fmt_pct(-0.5) == "-0.50%"
        assert fmt_pct(0) == "0.00%"
        assert fmt_pct(None) == DASH
        assert fmt_pct(float("nan")) == DASH

    def test_fmt_ratio(self):
        assert fmt_ratio(1.2) == "1.20"
        assert fmt_ratio(0.8) == "0.80"
        assert fmt_ratio(None) == DASH
        assert fmt_ratio(float("inf")) == DASH

    def test_fmt_int(self):
        assert fmt_int(3.0) == "3"
        assert fmt_int(3.7) == "4"
        assert fmt_int(None) == DASH
        assert fmt_int(float("nan")) == DASH

    def test_fmt_signed(self):
        assert fmt_signed(1) == "+1"
        assert fmt_signed(-1) == "-1"
        assert fmt_signed(0) == "+0"
        assert fmt_signed(None) == DASH

    def test_fmt_bool(self):
        assert fmt_bool(True) == "是"
        assert fmt_bool(False) == "否"
        assert fmt_bool(None) == DASH

    def test_fmt_text(self):
        assert fmt_text("向上") == "向上"
        assert fmt_text("") == DASH
        assert fmt_text(None) == DASH
        assert fmt_text(None, default="无") == "无"

    def test_is_missing(self):
        assert is_missing(None)
        assert is_missing(float("nan"))
        assert not is_missing(0.0)
        assert not is_missing(1)

    @pytest.mark.parametrize("missing", [None, float("nan"), float("inf"), float("-inf")])
    def test_missing_never_leaks_nan_or_none(self, missing):
        text = f"{fmt_num(missing)}{fmt_pct(missing)}{fmt_ratio(missing)}"
        assert "nan" not in text.lower()
        assert "inf" not in text.lower()
        assert "None" not in text


# ---------------------------------------------------------------------------
# 转义（注入防护）
# ---------------------------------------------------------------------------
class TestEscaping:
    def test_esc_escapes_script_tag(self):
        payload = '<script>alert("x")</script>'
        escaped = esc(payload)
        assert "<script>" not in escaped
        assert "&lt;script&gt;" in escaped

    def test_esc_escapes_quotes(self):
        escaped = esc('a"b\'c')
        assert "&quot;" in escaped
        assert "&#x27;" in escaped

    def test_esc_none_is_empty(self):
        assert esc(None) == ""

    def test_badge_escapes_text(self):
        html = badge('<script>alert(1)</script>', kind="danger")
        assert "<script>" not in html
        assert "&lt;script&gt;" in html
        assert "badge-danger" in html

    def test_badge_sanitizes_kind(self):
        html = badge("x", kind='a" onclick="alert(1)')
        assert " onclick=" not in html
        assert '<span class="badge' in html

    def test_dir_chip_has_no_dynamic_text(self):
        for direction in (1, -1, 0, 5):
            assert "<script" not in dir_chip(direction)


# ---------------------------------------------------------------------------
# 小部件
# ---------------------------------------------------------------------------
class TestChipsAndBadges:
    def test_dir_chip_directions(self):
        assert "向上" in dir_chip(1) and "up" in dir_chip(1)
        assert "向下" in dir_chip(-1) and "down" in dir_chip(-1)
        assert "无方向" in dir_chip(0) and "flat" in dir_chip(0)

    def test_dir_chip_unknown_value_is_flat(self):
        assert "无方向" in dir_chip(99)
        assert "无方向" in dir_chip(None)  # 坏值不能抛异常

    def test_dir_chip_returns_str(self):
        assert isinstance(dir_chip(1), str)

    def test_badge_returns_str(self):
        assert isinstance(badge("强"), str)


# ---------------------------------------------------------------------------
# 表格
# ---------------------------------------------------------------------------
class TestTable:
    def test_table_structure_and_wrap(self):
        html = table(["层级", "方向"], [["段", "向上"], ["势", "向上"]])
        assert "<table" in html
        assert "<thead>" in html and "<tbody>" in html
        assert "table-wrap" in html  # 横向滚动容器
        assert html.count("<tr>") == 3
        assert "&lt;" not in html

    def test_table_escapes_cells_and_headers(self):
        html = table(["<script>x</script>"], [['<img src="x" onerror="alert(1)">']])
        assert "<script>" not in html
        assert "<img" not in html
        assert "&lt;script&gt;" in html

    def test_table_formats_cells(self):
        html = table(["a", "b", "c"], [[None, float("nan"), 1.5]])
        assert "nan" not in html.lower()
        assert "None" not in html
        assert DASH in html
        assert "1.50" in html

    def test_table_empty_rows_shows_dash(self):
        html = table(["a", "b"], [])
        assert DASH in html
        assert "<tbody>" in html

    def test_table_keeps_safe_html_marker(self):
        html = table(["方向"], [[dir_chip(1)]])
        assert '<span class="chip up">向上</span>' in html
        assert "&lt;span" not in html

    def test_table_sanitizes_class(self):
        html = table(["a"], [["b"]], cls='x" onclick="alert(1)')
        assert " onclick=" not in html
        assert 'class="tbl' in html

    def test_kv_table(self):
        html = kv_table([["运行 id", "run-1"]])
        assert "运行 id" in html and "run-1" in html


# ---------------------------------------------------------------------------
# 通用短文本 / Html 标记
# ---------------------------------------------------------------------------
class TestCompactValue:
    def test_none(self):
        assert compact_value(None) == DASH

    def test_scalars(self):
        assert compact_value(1.234) == "1.23"
        assert compact_value(True) == "是"
        assert compact_value("文本") == "文本"

    def test_dict_is_sorted_and_short(self):
        text = compact_value({"b": 2, "a": 1})
        assert text.index('"a"') < text.index('"b"')  # 键排序保证确定性
        long_text = compact_value("x" * 500)
        assert len(long_text) <= 160
        assert long_text.endswith("…")

    def test_html_marker_is_str(self):
        assert isinstance(Html("<b>x</b>"), str)
