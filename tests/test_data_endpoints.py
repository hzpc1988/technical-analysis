"""腾讯行情双域名互备（Lead 集成测试，离线）。

实测 2026-11-13：``https://web.ifzq.gtimg.cn`` 偶发 HTTP 501（CDN/限流差异），
``https://ifzq.gtimg.cn`` 同一接口可用。供应方内部按顺序互为备用；
本测试用 monkeypatch 模拟“第一个域名失败、第二个成功”，不发真实网络请求。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tas.contracts import DataError, Instrument, InstrumentKind, Market
from tas.data import TENCENT_ENDPOINTS, TencentBarProvider
from tas.data import providers as providers_module

FIXTURE = Path(__file__).parent / "fixtures" / "tencent_600519.json"


def _maotai() -> Instrument:
    return Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台")


def test_endpoint_fallback_first_host_fails(monkeypatch):
    calls: list[str] = []

    def fake_http_get(url: str, timeout: float = 15.0, retries: int = 2):  # noqa: ARG001
        calls.append(url)
        if "web.ifzq.gtimg.cn" in url:
            raise DataError("腾讯行情请求失败：HTTPError: HTTP Error 501: Not Implemented")
        return FIXTURE.read_bytes()

    monkeypatch.setattr(providers_module, "_http_get", fake_http_get)
    bar = TencentBarProvider().fetch_bars(_maotai(), start="2025-08-15", end="2026-11-13")
    assert bar.source == "tencent"
    assert len(calls) >= 2
    assert "web.ifzq.gtimg.cn" in calls[0]
    assert "ifzq.gtimg.cn" in calls[-1]
    assert TENCENT_ENDPOINTS[0].startswith("https://web.ifzq.gtimg.cn")
    assert TENCENT_ENDPOINTS[1].startswith("https://ifzq.gtimg.cn")


def test_endpoint_all_fail_gives_actionable_error(monkeypatch):
    calls: list[str] = []

    def fake_http_get(url: str, timeout: float = 15.0, retries: int = 2):  # noqa: ARG001
        calls.append(url)
        raise DataError("腾讯行情请求失败：HTTPError: HTTP Error 501")

    monkeypatch.setattr(providers_module, "_http_get", fake_http_get)
    with pytest.raises(DataError) as exc:
        TencentBarProvider().fetch_bars(_maotai(), start="2025-08-15", end="2026-11-13")
    message = str(exc.value)
    assert "全部端点失败" in message
    assert len(calls) == len(TENCENT_ENDPOINTS)


def test_fixture_is_tencent_payload():
    """fixture 必须是真实腾讯响应结构（qm 键名正确），防 fixture 被替换成手写假数据。"""
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert payload["code"] == 0
    rows = payload["data"]["sh600519"]["qfqday"]
    assert len(rows) >= 100
    assert len(rows[0]) >= 6
    assert rows[0][0].count("-") == 2  # date
