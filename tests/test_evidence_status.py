"""证据状态不得把无证据或差异显示成“一致”。"""
from scripts.evidence_status import summarize_evidence


def test_evidence_status_is_honest_about_missing_and_diff():
    assert summarize_evidence([]) == ("未核验（无巨潮证据）", False)
    assert summarize_evidence(["missing", "ok"])[0] == "巨潮证据：不完整"
    assert summarize_evidence(["no_target", "ok"])[0] == "巨潮证据：不完整"
    assert summarize_evidence(["diff", "ok"])[0] == "巨潮证据：有差异"


def test_evidence_status_distinguishes_original_and_restated():
    assert summarize_evidence(["ok", "ok"]) == ("巨潮证据：原值通过", False)
    assert summarize_evidence(["restated", "ok"]) == ("巨潮证据：含重述口径", True)
    assert summarize_evidence(["weird"])[0] == "巨潮证据：状态未知"


def test_double_check_used_only_when_cninfo_evidence_is_absent():
    assert summarize_evidence([], True) == ("同源双查一致（TDX/东财）", False)
    assert summarize_evidence([], False) == ("同源双查有差异（待巨潮核验）", False)
    assert summarize_evidence([], validation_status="incomplete") == ("同源双查覆盖不完整（待补历史）", False)
    assert summarize_evidence([], validation_status="not_applicable") == ("未做独立双查（财务来自东财回退）", False)
    assert summarize_evidence(["restated", "ok"], False) == ("巨潮证据：含重述口径", True)
