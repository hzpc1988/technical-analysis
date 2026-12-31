"""财务展示换算：期次顺序、单位与回退来源必须一致。"""
from scripts.financial_display import display_single, display_ttm


def test_ttm_takes_recent_four_old_to_new_in_yi():
    assert display_ttm([50000, 40000, 30000, 20000, 10000, 0, 0, 0]) == [2.0, 3.0, 4.0, 5.0]
    assert display_ttm([]) == [None, None, None, None]


def test_single_uses_correct_unit_per_source_and_skips_fiscal_year_slot():
    raw = [600_000_000, 500_000_000, 400_000_000, 300_000_000, 200_000_000, 100_000_000, 0]
    assert display_single(raw, "tdx-professional-financial") == [0.0, 1.0, 2.0, 4.0, 5.0, 6.0]

    east_raw = [600, 500, 400, 300, 200, 100, 0]
    assert display_single(east_raw, "eastmoney-dmsk") == [0.0, 0.01, 0.02, 0.04, 0.05, 0.06]
