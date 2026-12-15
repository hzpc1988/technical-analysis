"""realtime_scan 的 Markdown / CSV 必须复用 HTML 卡片的分组与口径。"""
from __future__ import annotations

import copy

from scripts.selection_report import (
    CSV_HEADER,
    build_csv_rows,
    build_report_records,
    group_counts,
    render_markdown,
)


GROUP_LABELS = {
    "第1组": {"short": "势上段下·1组", "full": "势上段下·1组"},
    "第2组": {"short": "势上段下·2组", "full": "势上段下·2组"},
    "第3组": {"short": "势上段下·3组", "full": "势上段下·3组"},
    "新第1组": {"short": "势上段上·1组", "full": "势上段上·1组"},
    "新第2组": {"short": "势上段上·2组", "full": "势上段上·2组"},
    "新第3组": {"short": "势上段上·3组", "full": "势上段上·3组"},
}
GROUP_ORDER = ["第1组", "第2组", "第3组", "新第1组", "新第2组", "新第3组"]


def _sample():
    scan = {
        "requested": 345,
        "quoted": 345,
        "analyzed": 345,
        "hit_count": 2,
        "data_insufficient_count": 0,
        "errors": {},
        "hits": [
            {
                "symbol": "sh601872", "name": "招商轮船",
                "price": 14.53, "pct": -4.16,
                "quote_time": "2026-12-15T16:14:57+08:00",
            },
            {
                "symbol": "sh600176", "name": "中国巨石",
                "price": 28.48, "pct": -0.59,
                "quote_time": "2026-12-15T16:14:59+08:00",
            },
        ],
    }
    current = {
        "as_of": "20261215",
        "group_order": GROUP_ORDER,
        "group_labels": GROUP_LABELS,
        "meta": {
            "build_id": "2026.12.15-9:test",
            "mode": "local_tdx",
            "status": "ok",
            "financial_period": "unknown",
            "data_sources": ["tdx", "tencent"],
        },
        "rows": [
            {
                "symbol": "sh601872", "name": "招商轮船",
                "groups": ["新第2组"],
                "group_rows": [{
                    "group": "新第2组",
                    "tech": "128N↑ + JX_128N + 64N↑ + JX_64N + 32N↑ + 8N↓①/DBL_2N",
                }],
                "status": "TDX/东财全期一致", "restated": False,
                "ttm": [50.0, 60.0, 70.0, 80.0],
                "g": [30.0, 20.0, 10.0],
                "single": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                "g4": [300.0, 200.0, 100.0],
            },
            {
                "symbol": "sh600176", "name": "中国巨石",
                "groups": ["第2组"],
                "group_rows": [{
                    "group": "第2组",
                    "tech": "128N↑ + JX_128N + 64N↑ + JX_64N + 32N↓ + 8N↑（DBL_8N）/2N①↓",
                }],
                "status": "TDX/东财全期一致", "restated": False,
                "ttm": [30.0, 40.0, 50.0, 60.0],
                "g": [35.0, 25.0, 15.0],
                "single": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                "g4": [130.0, 120.0, 110.0],
            },
        ],
    }
    return scan, current


def test_markdown_uses_html_groups_rich_fields_and_no_quote_time():
    scan, current = _sample()
    text = render_markdown(scan, current)

    assert text.startswith("# 基础财务条件与技术条件选股\n")
    assert "技术截止：2026-12-15" in text
    assert "| 势上段下·1组 | 0 |" in text
    assert "| 势上段下·2组 | 1 |" in text
    assert "| 势上段上·2组 | 1 |" in text
    assert "新第2组" not in text
    assert "报价时间" not in text
    assert scan["hits"][0]["quote_time"] not in text

    down_heading = "## 势上段下·2组（1 只）"
    up_heading = "## 势上段上·2组（1 只）"
    assert down_heading in text and up_heading in text
    assert text.index(down_heading) < text.index(up_heading)
    down_section = text.split(down_heading, 1)[1].split("## ", 1)[0]
    assert "中国巨石" in down_section
    assert "招商轮船" not in down_section

    assert "128N↑ + JX_128N + 64N↑ + JX_64N + 32N↑ + 8N↓①/DBL_2N" in text
    assert "60.00 / 70.00 / 80.00" in text
    assert "10.0% / 20.0% / 30.0%" in text
    assert "100.0% / 200.0% / 300.0%" in text
    assert "| 14.53 | -4.2% |" in text


def test_csv_matches_html_order_groups_and_financial_columns():
    scan, current = _sample()
    rows = build_csv_rows(scan, current)
    assert len(rows) == 2
    assert "报价时间" not in CSV_HEADER
    assert "技术条件" in CSV_HEADER
    assert "TTM环比_本季(%)" in CSV_HEADER
    assert "单季同比_本季(%)" in CSV_HEADER

    first = dict(zip(CSV_HEADER, rows[0]))
    assert first["代码"] == "sh601872"
    assert first["名称"] == "招商轮船"
    assert first["命中组"] == "势上段上·2组"
    assert first["技术条件"] == "128N↑ + JX_128N + 64N↑ + JX_64N + 32N↑ + 8N↓①/DBL_2N"
    assert first["TTM_Q-2(亿元)"] == "60.00"
    assert first["TTM_Q-1(亿元)"] == "70.00"
    assert first["TTM_本季(亿元)"] == "80.00"
    assert [first[key] for key in ("TTM环比_Q-2(%)", "TTM环比_Q-1(%)", "TTM环比_本季(%)")] == ["10.0", "20.0", "30.0"]
    assert [first[key] for key in ("单季同比_Q-2(%)", "单季同比_Q-1(%)", "单季同比_本季(%)")] == ["100.0", "200.0", "300.0"]
    assert first["最新价"] == "14.53"
    assert first["涨跌幅(%)"] == "-4.2"
    assert first["数据状态"] == "TDX/东财全期一致"

    second = dict(zip(CSV_HEADER, rows[1]))
    assert second["名称"] == "中国巨石"
    assert second["命中组"] == "势上段下·2组"
    assert second["TTM_本季(亿元)"] == "60.00"


def test_multi_group_hit_is_counted_and_rendered_in_every_matched_group():
    scan, current = _sample()
    row = current["rows"][0]
    row["groups"] = ["第1组", "新第2组"]
    row["group_rows"][0]["group"] = "新第2组"
    row["group_rows"].append({"group": "第1组", "tech": "64N↑ + JX_64N + 32N↑ + JX_32N + 16N↓ + 4N↓/1N↓/DBL_4N/DBL_1N"})

    records = build_report_records(scan, current)
    counts = group_counts(records, GROUP_ORDER)
    assert len(records) == 3
    assert counts["第1组"] == 1
    assert counts["新第2组"] == 1

    text = render_markdown(scan, current)
    assert "## 势上段下·1组（1 只）" in text
    assert "## 势上段上·2组（1 只）" in text
    assert "共 **2** 只；同一标的命中多组时，在各组分别展示。" in text


def test_missing_financial_values_are_blank_not_fabricated():
    scan, current = _sample()
    minimal = copy.deepcopy(current)
    minimal["rows"] = [minimal["rows"][0]]
    minimal["rows"][0]["ttm"] = []
    minimal["rows"][0]["g"] = []
    minimal["rows"][0]["g4"] = []
    text = render_markdown(scan, minimal)
    assert "— / — / —" in text
    row = dict(zip(CSV_HEADER, build_csv_rows(scan, minimal)[0]))
    assert row["TTM_本季(亿元)"] == ""
    assert row["TTM环比_本季(%)"] == ""
    assert row["单季同比_本季(%)"] == ""
