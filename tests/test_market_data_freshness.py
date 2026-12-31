"""本地日线新鲜度：必须至少到上一交易日，不能停在多天前。"""
from pathlib import Path

import scripts.realtime_scan as realtime_scan


def _setup(tmp_path, monkeypatch, local_last: str, quote_date: str, dates: list[str]):
    root = tmp_path / "tdx"
    index = root / "vipdoc" / "sh" / "lday" / "sh000001.day"
    index.parent.mkdir(parents=True)
    index.write_bytes(b"placeholder")
    monkeypatch.setattr(realtime_scan, "parse_day", lambda path: [{"datetime": local_last}])
    monkeypatch.setattr(
        realtime_scan, "fetch_quotes",
        lambda symbols: {"sh000001": {"quote_date": quote_date}},
    )
    monkeypatch.setattr(
        realtime_scan, "fetch_long_history",
        lambda symbol, end: [{"datetime": d} for d in dates],
    )
    return root


def test_local_history_must_reach_previous_trading_day(tmp_path: Path, monkeypatch):
    root = _setup(
        tmp_path, monkeypatch, "20261222", "20261230",
        ["20261225", "20261228", "20261229", "20261230"],
    )
    ok, detail = realtime_scan.check_local_data_freshness(root)
    assert ok is False
    assert "20261222" in detail and "20261229" in detail


def test_previous_session_is_accepted_for_intraday_or_after_close_refresh_pending(tmp_path: Path, monkeypatch):
    root = _setup(
        tmp_path, monkeypatch, "20261229", "20261230",
        ["20261225", "20261228", "20261229", "20261230"],
    )
    ok, detail = realtime_scan.check_local_data_freshness(root)
    assert ok is True
    assert "20261230" in detail
