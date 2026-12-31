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
