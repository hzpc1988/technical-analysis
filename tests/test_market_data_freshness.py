"""本地日线新鲜度：必须至少到上一交易日，不能停在多天前。"""
from pathlib import Path

import scripts.realtime_scan as realtime_scan


def _setup(tmp_path, monkeypatch, local_last: str, quote_date: str, dates: list[str]):
    root = tmp_path / "tdx"
    index = root / "vipdoc" / "sh" / "lday" / "sh000001.day"
    index.parent.mkdir(parents=True, exist_ok=True)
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
    ok, detail = realtime_scan.check_local_data_freshness(root, today="20261230")
    assert ok is False
    assert "20261222" in detail and "20261229" in detail


def test_previous_session_is_accepted_for_intraday_or_after_close_refresh_pending(tmp_path: Path, monkeypatch):
    root = _setup(
        tmp_path, monkeypatch, "20261229", "20261230",
        ["20261225", "20261228", "20261229", "20261230"],
    )
    ok, detail = realtime_scan.check_local_data_freshness(root, today="20261230")
    assert ok is True
    assert "20261230" in detail


def test_weekend_or_holiday_requires_the_latest_quote_date_not_one_day_earlier(tmp_path: Path, monkeypatch):
    root = _setup(
        tmp_path, monkeypatch, "20261229", "20261230",
        ["20261225", "20261228", "20261229", "20261230"],
    )
    ok, detail = realtime_scan.check_local_data_freshness(root, today="20270101")
    assert ok is False
    assert "应至少更新到 20261230" in detail

    root = _setup(
        tmp_path, monkeypatch, "20261230", "20261230",
        ["20261225", "20261228", "20261229", "20261230"],
    )
    ok, _ = realtime_scan.check_local_data_freshness(root, today="20270101")
    assert ok is True


def test_intraday_quote_not_yet_in_history_uses_previous_calendar_day(tmp_path: Path, monkeypatch):
    root = _setup(
        tmp_path, monkeypatch, "20261229", "20261230",
        ["20261225", "20261228", "20261229"],
    )
    ok, detail = realtime_scan.check_local_data_freshness(root, today="20261230")
    assert ok is True
    assert "20261229" in detail


def test_quote_fetch_exception_is_unknown_not_crash(tmp_path: Path, monkeypatch):
    root = _setup(
        tmp_path, monkeypatch, "20261229", "20261230",
        ["20261228", "20261229", "20261230"],
    )

    def broken_quotes(symbols):
        raise ValueError("非法报价字段")

    monkeypatch.setattr(realtime_scan, "fetch_quotes", broken_quotes)
    ok, detail = realtime_scan.check_local_data_freshness(root, today="20261230")
    assert ok is None
    assert "未取得上证指数报价" in detail


def test_future_local_date_fails_closed(tmp_path: Path, monkeypatch):
    root = _setup(
        tmp_path, monkeypatch, "20270102", "20261230",
        ["20261228", "20261229", "20261230"],
    )
    ok, detail = realtime_scan.check_local_data_freshness(root, today="20261231")
    assert ok is False
    assert "晚于今天" in detail
