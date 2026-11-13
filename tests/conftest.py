"""pytest 共享夹具：合成行情 + 临时缓存 + 标的样本。

**测试全部离线、确定性**：任何用例都不许联网；需要真实响应的解析测试
一律用 `tests/fixtures/` 下冻结的响应 JSON。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tas.contracts import BarFrame, Instrument, InstrumentKind, Market  # noqa: E402


def make_close(n: int = 1500, seed: int = 20260101) -> np.ndarray:
    """确定性收盘价：若干“趋势 + 震荡”regime 拼接，保证四层都有翻转、8 类都能出现。"""
    rng = np.random.default_rng(seed)
    rets = np.empty(n)
    i = 0
    while i < n:
        length = int(rng.integers(60, 220))
        drift = float(rng.choice([-0.0012, -0.0004, 0.0, 0.0005, 0.0013]))
        vol = float(rng.choice([0.006, 0.012, 0.02]))
        chunk = rng.normal(drift, vol, size=min(length, n - i))
        rets[i:i + len(chunk)] = chunk
        i += len(chunk)
    close = 100.0 * np.exp(np.cumsum(np.clip(rets, -0.09, 0.09)))
    return close.astype(float)


def make_df(close: np.ndarray, start: str = "2020-01-02") -> pd.DataFrame:
    """由收盘价构造 OHLCV：日期取工作日，开=昨收，高低按幅度外扩，量随机。"""
    n = close.size
    rng = np.random.default_rng(7)
    index = pd.bdate_range(start=start, periods=n)
    prev = np.r_[close[0], close[:-1]]
    open_ = prev * (1.0 + rng.normal(0.0, 0.002, n))
    high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0.0, 0.004, n)))
    low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0.0, 0.004, n)))
    volume = rng.integers(50_000, 500_000, n).astype(float)
    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "amount": volume * close,
        },
        index=index,
    )


@pytest.fixture(scope="session")
def synthetic_close() -> np.ndarray:
    return make_close()


@pytest.fixture(scope="session")
def synthetic_df(synthetic_close) -> pd.DataFrame:
    return make_df(synthetic_close)


@pytest.fixture(scope="session")
def synthetic_bars(synthetic_df) -> BarFrame:
    return BarFrame(
        instrument=Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台"),
        frame=synthetic_df,
        source="synthetic",
        adjust="qfq",
        meta={"synthetic": True},
    )


@pytest.fixture()
def instruments() -> list:
    """覆盖不同市场/品种，用于注册表与数据层路由测试。"""
    return [
        Instrument("sh600519", Market.CN, InstrumentKind.STOCK, "贵州茅台"),
        Instrument("sh000001", Market.CN, InstrumentKind.INDEX, "上证指数"),
        Instrument("510300", Market.CN, InstrumentKind.ETF, "沪深300ETF"),
        Instrument("00700", Market.HK, InstrumentKind.STOCK, "腾讯控股"),
        Instrument("AAPL", Market.US, InstrumentKind.STOCK, "苹果"),
    ]


@pytest.fixture()
def tmp_cache(tmp_path) -> Path:
    return tmp_path / "cache"


@pytest.fixture()
def repo_root() -> Path:
    return ROOT


# ---------------------------------------------------------------------------
# Windows 沙箱兼容：覆盖 pytest 内置 tmp_path / tmp_path_factory
# ---------------------------------------------------------------------------
# 本机（Windows + DSH 文件沙箱）实测：用 0o700 创建的目录随后会 PermissionError
# （WinError 5），而 pytest 的 tmp_path 走 `mode=0o700`。这里改用默认权限创建
# 仓库下 `.pytest_tmp/`，测试仍不写用户目录，且跨平台可用。
import itertools  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import uuid  # noqa: E402

_TMP_BASE = ROOT / ".pytest_tmp"
_TMP_COUNTER = itertools.count()


def _safe_mkdir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)  # 默认权限：避开 0o700 的沙箱 ACL 问题
    return path


class _WinSafeTmpPathFactory:
    """替代 pytest 的 TempPathFactory：同样的 mkdtemp/mktemp/getbasetemp 语义。"""

    def __init__(self) -> None:
        self._base = _safe_mkdir(_TMP_BASE)
        self._counter = itertools.count()

    def getbasetemp(self) -> Path:
        return _safe_mkdir(self._base)

    def mktemp(self, name: str, numbered: bool = True) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name))[:60] or "tmp"
        index = next(self._counter)
        suffix = f"-{index}" if numbered else ""
        path = self._base / f"{safe}{suffix}-{os.getpid()}-{uuid.uuid4().hex[:6]}-{next(_TMP_COUNTER)}"
        return _safe_mkdir(path)

    def mkdtemp(self, basename: str = "pytest-", numbered: bool = True) -> Path:
        return self.mktemp(basename, numbered)


@pytest.fixture(scope="session")
def tmp_path_factory() -> _WinSafeTmpPathFactory:
    return _WinSafeTmpPathFactory()


@pytest.fixture()
def tmp_path(tmp_path_factory, request) -> Path:
    path = tmp_path_factory.mktemp(getattr(request.node, "name", "case") or "case")
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)

