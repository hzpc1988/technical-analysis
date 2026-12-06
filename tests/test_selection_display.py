"""选股卡片分支文案回归：向下/向上分支不能混用。"""
from __future__ import annotations

from scripts.build_current_records import GROUP_DISPLAY, _branch_text, _tech_text


def test_down_branch_text():
    assert _branch_text("4N", "1N", {"big_dir": -1}) == "4N↓/1N↓/DBL_4N/DBL_1N"
    assert _branch_text("8N", "2N", {"big_dir": -1}) == "8N↓/2N↓/DBL_8N/DBL_2N"
    assert _branch_text("16N", "4N", {"big_dir": -1}) == "16N↓/4N↓/DBL_16N/DBL_4N"


def test_up_branch_text():
    assert _branch_text("4N", "1N", {"big_dir": 1}) == "4N↑（DBL_4N）/1N①↓"
    assert _branch_text("8N", "2N", {"big_dir": 1}) == "8N↑（DBL_8N）/2N①↓"
    assert _branch_text("16N", "4N", {"big_dir": 1}) == "16N↑（DBL_16N）/4N①↓"


def test_full_card_text():
    down = {"big_dir": -1}
    up = {"big_dir": 1}
    assert _tech_text("64N", "32N", "16N", "4N", "1N", down) == "64N↑ + JX_64N + 32N↑ + JX_32N + 16N↓ + 4N↓/1N↓/DBL_4N/DBL_1N"
    assert _tech_text("64N", "32N", "16N", "4N", "1N", up) == "64N↑ + JX_64N + 32N↑ + JX_32N + 16N↓ + 4N↑（DBL_4N）/1N①↓"
    assert _tech_text("128N", "64N", "32N", "8N", "2N", down) == "128N↑ + JX_128N + 64N↑ + JX_64N + 32N↓ + 8N↓/2N↓/DBL_8N/DBL_2N"
    assert _tech_text("128N", "64N", "32N", "8N", "2N", up) == "128N↑ + JX_128N + 64N↑ + JX_64N + 32N↓ + 8N↑（DBL_8N）/2N①↓"
    assert _tech_text("256N", "128N", "64N", "16N", "4N", down) == "256N↑ + JX_256N + 128N↑ + JX_128N + 64N↓ + 16N↓/4N↓/DBL_16N/DBL_4N"
    assert _tech_text("256N", "128N", "64N", "16N", "4N", up) == "256N↑ + JX_256N + 128N↑ + JX_128N + 64N↓ + 16N↑（DBL_16N）/4N①↓"


def test_new_group_card_text():
    down = {"case": "情形1", "big_dir": -1}
    up = {"case": "情形2", "big_dir": 1}
    assert _tech_text("64N", "32N", "16N", "4N", "1N", down, new=True) == "64N↑ + JX_64N + 32N↑ + JX_32N + 16N↑ + 4N↓①/DBL_1N"
    assert _tech_text("64N", "32N", "16N", "4N", "1N", up, new=True) == "64N↑ + JX_64N + 32N↑ + JX_32N + 16N↑ + 4N↑（前次4N↓为16N↑以来首次）/1N①↓"
    assert _tech_text("128N", "64N", "32N", "8N", "2N", down, new=True) == "128N↑ + JX_128N + 64N↑ + JX_64N + 32N↑ + 8N↓①/DBL_2N"
    assert _tech_text("256N", "128N", "64N", "16N", "4N", up, new=True) == "256N↑ + JX_256N + 128N↑ + JX_128N + 64N↑ + 16N↑（前次16N↓为64N↑以来首次）/4N①↓"


def test_group_short_and_full_labels():
    assert GROUP_DISPLAY["第1组"] == ("势上段下·1组", "势上段下·1组")
    assert GROUP_DISPLAY["第2组"] == ("势上段下·2组", "势上段下·2组")
    assert GROUP_DISPLAY["第3组"] == ("势上段下·3组", "势上段下·3组")
    assert GROUP_DISPLAY["新第1组"] == ("势上段上·1组", "势上段上·1组")
    assert GROUP_DISPLAY["新第2组"] == ("势上段上·2组", "势上段上·2组")
    assert GROUP_DISPLAY["新第3组"] == ("势上段上·3组", "势上段上·3组")
