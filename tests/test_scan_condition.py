"""条件扫描器测试：三组任一命中的纯函数逻辑 + 股票池解析（不联网）。"""
from __future__ import annotations

from scripts.scan_condition import evaluate_condition, load_universe


def _group(shi: int, duan: int, label: str = "") -> dict:
    return {
        "label": label,
        "levels": {
            "势": {"direction": shi},
            "段": {"direction": duan},
        },
        "status": "ok",
        "invalid_levels": [],
    }


def _readings(groups: dict, dbl: dict) -> dict:
    return {
        "groups": groups,
        "divergences": {
            "levels": {
                **{name: {"active": bool(active), "active_recent": [bool(active)], "status": "ok"} for name, active in dbl.items()},
                "DBL_1N": {"active": True, "active_recent": [True], "status": "ok"},
                "DBL_2N": {"active": True, "active_recent": [True], "status": "ok"},
                "DBL_4N": {"active": True, "active_recent": [True], "status": "ok"},
            }
        },
        # 新增且条件：JX + 低档方向；测试夹具默认全部成立
        "base_directions": {"1": -1, "2": -1, "4": -1, "8": -1, "16": -1, "32": 1, "64": 1, "128": 1},
        "ma_alignment": {
            "levels": {
                f"JX_{base}N": {"active": True}
                for base in (32, 64, 128, 256)
            }
        },
        "dbl_condition": {
            "第1组": {"dbL_hit": bool(dbl.get("DBL_4N")), "restriction_ok": True, "restriction_reason": ""},
            "第2组": {"dbL_hit": bool(dbl.get("DBL_8N")), "restriction_ok": True, "restriction_reason": ""},
            "第3组": {"dbL_hit": bool(dbl.get("DBL_16N")), "restriction_ok": True, "restriction_reason": ""},
        },
    }


def test_any_group_hit():
    groups = {
        "第1组": _group(-1, 1),
        "第2组": _group(1, -1),
        "第3组": _group(-1, 1),
    }
    result = evaluate_condition(_readings(groups, {"DBL_8N": True}))
    assert result["any"] is True
    assert result["matched_groups"] == ["第2组"]


def test_all_required_parts_must_match():
    groups = {
        "第1组": _group(1, -1),
        "第2组": _group(1, 1),
        "第3组": _group(-1, -1),
    }
    # DBL_4N 成立但第2组段不是向下；第3组势不是向上
    result = evaluate_condition(_readings(groups, {"DBL_4N": True, "DBL_16N": True}))
    assert result["any"] is True
    assert result["matched_groups"] == ["第1组"]


def test_no_hit():
    groups = {"第1组": _group(-1, -1), "第2组": _group(-1, 1), "第3组": _group(1, 1)}
    result = evaluate_condition(_readings(groups, {"DBL_4N": False, "DBL_8N": False, "DBL_16N": False}))
    assert result["any"] is False
    assert result["matched_groups"] == []


def test_missing_groups_fail_soft():
    result = evaluate_condition({"groups": {}, "divergences": {}})
    assert result["any"] is False
    assert set(result["groups"]) == {"第1组", "第2组", "第3组", "新第1组", "新第2组", "新第3组"}
    assert all(item["hit"] is False for item in result["groups"].values())


def test_load_universe_txt_csv_json(tmp_path):
    txt = tmp_path / "u.txt"
    txt.write_text("# 注释\n600519\n601318\n600519\n", encoding="utf-8")
    assert load_universe(str(txt)) == ["600519", "601318"]

    csv_file = tmp_path / "u.csv"
    csv_file.write_text("代码,名称\n600519,贵州茅台\n601318,中国平安\n", encoding="utf-8-sig")
    assert load_universe(str(csv_file)) == ["600519", "601318"]

    json_file = tmp_path / "u.json"
    json_file.write_text('[{"symbol": "600519"}, {"code": "601318"}]', encoding="utf-8")
    assert load_universe(str(json_file)) == ["600519", "601318"]
