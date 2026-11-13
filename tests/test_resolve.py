"""标的解析测试：代码 / 别名 / 联网名称查询 / 多义列候选 / 不猜。

**全部离线**：联网查询函数通过 ``query=`` 注入假响应；真实端点只在手工冒烟时用。
"""
from __future__ import annotations

import pytest

from tas.contracts import DataError, InstrumentKind, Market
from tas.skill.resolve import (
    ALIASES,
    AmbiguousInstrument,
    InstrumentResolveError,
    looks_like_instrument,
    parse_suggest,
    resolve_instrument,
    resolve_local,
)

#: 腾讯 smartbox 的真实响应样例（已转义，与线上格式一致）
FIXTURE_MAOTAI = 'v_hint="sh~600519~\\u8d35\\u5dde\\u8305\\u53f0~gzmt~GP-A"'
FIXTURE_NDSD = (
    'v_hint="sz~300750~\\u5b81\\u5fb7\\u65f6\\u4ee3~ndsd~GP-A'
    '^hk~03750~\\u5b81\\u5fb7\\u65f6\\u4ee3~ndsd~GP"'
)
FIXTURE_HS300 = (
    'v_hint="sh~000300~\\u6caa\\u6df1300~hs300~ZS'
    '^sz~399300~\\u6caa\\u6df1300~hs300~ZS'
    '^sh~510300~\\u6caa\\u6df1300ETF\\u534e\\u6cf0\\u67cf\\u745e~hs300etfhtbr~ETF"'
)
FIXTURE_AMBIGUOUS = (
    'v_hint="sh~600123~\\u540c\\u540d\\u80a1~tmgg~GP-A'
    '^sz~000123~\\u540c\\u540d\\u80a1~tmgg~GP-A"'
)
FIXTURE_EMPTY = 'v_hint=""'


def _query(text: str) -> str:
    table = {
        "茅台": FIXTURE_MAOTAI,
        "贵州茅台": FIXTURE_MAOTAI,
        "宁德时代": FIXTURE_NDSD,
        "沪深300": FIXTURE_HS300,
        "同名股": FIXTURE_AMBIGUOUS,
    }
    return table.get(text, FIXTURE_EMPTY)


class TestParseSuggest:
    def test_parse_real_format(self):
        rows = parse_suggest(FIXTURE_MAOTAI)
        assert rows == [("sh", "600519", "贵州茅台", "gzmt", "GP-A")]

    def test_parse_multiple(self):
        rows = parse_suggest(FIXTURE_NDSD)
        assert len(rows) == 2
        assert rows[1][0] == "hk"

    def test_parse_empty_and_garbage(self):
        assert parse_suggest(FIXTURE_EMPTY) == []
        assert parse_suggest("") == []
        assert parse_suggest("not a response") == []


class TestResolveLocal:
    @pytest.mark.parametrize(
        "token,symbol",
        [
            ("600519", "sh600519"),
            ("sh600519", "sh600519"),
            ("sh000300", "sh000300"),
            ("510300", "sh510300"),
            ("茅台", "sh600519"),
            ("贵州茅台", "sh600519"),
            ("沪深300", "sh000300"),
            ("hs300", "sh000300"),
            ("创业板", "sz399006"),
            ("上证指数", "sh000001"),
        ],
    )
    def test_local_resolution(self, token, symbol):
        inst = resolve_local(token)
        assert inst is not None
        assert inst.symbol == symbol

    def test_local_unknown_returns_none(self):
        assert resolve_local("不存在的名字") is None
        assert resolve_local("帮助") is None

    def test_alias_table_covered_by_normalize(self):
        """内置别名必须都能被数据层解析（防止别名表写错格式）。"""
        for alias, (target, display) in ALIASES.items():
            inst = resolve_local(alias)
            assert inst is not None, f"别名 {alias} 无法解析为 {target}"
            assert inst.symbol == target, f"别名 {alias} 解析成 {inst.symbol}，期望 {target}"
            assert inst.name == display, f"别名 {alias} 展示名 {inst.name}，期望 {display}"


class TestResolveWithNetworkInjection:
    def test_name_resolution(self):
        inst = resolve_instrument("茅台", query=_query)
        assert inst.symbol == "sh600519"
        assert inst.name == "贵州茅台"

    def test_network_path_returns_code_and_name(self):
        """本地别名不认识的词走联网查询，命中后带中文名返回。"""
        inst = resolve_instrument("某只股票", query=lambda _: FIXTURE_MAOTAI)
        assert inst.symbol == "sh600519"
        assert inst.name == "贵州茅台"
        assert inst.market is Market.CN

    def test_prefers_a_share_over_hk(self):
        inst = resolve_instrument("宁德时代", query=_query)
        assert inst.symbol == "sz300750"
        assert inst.market is Market.CN
        assert inst.kind is InstrumentKind.STOCK

    def test_same_name_index_prefers_shanghai(self):
        inst = resolve_instrument("沪深300", query=lambda _: FIXTURE_HS300)
        assert inst.symbol == "sh000300"
        assert inst.kind is InstrumentKind.INDEX

    def test_ambiguous_lists_candidates_not_guess(self):
        with pytest.raises(AmbiguousInstrument) as exc:
            resolve_instrument("同名股", query=_query)
        message = str(exc.value)
        assert "sh600123" in message and "sz000123" in message
        assert "请改用代码" in message

    def test_no_result_gives_code_examples(self):
        with pytest.raises(DataError) as exc:
            resolve_instrument("完全没有的名字", query=_query)
        assert "600519" in str(exc.value)

    def test_offline_mode_does_not_call_network(self):
        calls = []

        def explode(text):
            calls.append(text)
            raise AssertionError("离线模式不应联网")

        with pytest.raises(DataError) as exc:
            resolve_instrument("某种名字", query=explode, use_network=False)
        assert calls == []
        assert "离线" in str(exc.value)

    def test_network_failure_message(self):
        def fail(text):
            raise TimeoutError("timeout")

        with pytest.raises(InstrumentResolveError) as exc:
            resolve_instrument("某个不认识的词", query=fail)
        assert "联网解析" in str(exc.value)


class TestLooksLikeInstrument:
    @pytest.mark.parametrize("token", ["600519", "sh000300", "茅台", "宁德时代", "AAPL", "^IXIC"])
    def test_recognized(self, token):
        assert looks_like_instrument(token) is True

    @pytest.mark.parametrize("token", ["帮助", "选股", "gti", "", "  "])
    def test_not_recognized(self, token):
        assert looks_like_instrument(token) is False
