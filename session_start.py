"""会话开场自检：一条命令确认“技能能跑、数据链路通、口径版本对”。

给 AI 执行者用：新对话/新终端/第一次接手，先跑这个再干活。

    python session_start.py

只做离线检查（注册表、版本、合成数据全链路），**不联网**；真实行情由具体命令再取。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _check(name: str, fn) -> bool:
    try:
        detail = fn()
        print(f"[OK]   {name}" + (f"：{detail}" if detail else ""))
        return True
    except Exception as exc:  # noqa: BLE001 - 开场自检要汇总所有失败
        print(f"[FAIL] {name}：{type(exc).__name__}: {exc}")
        return False


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    print("=" * 60)
    print("TAS 技术面分析与选股技能 · 会话开场自检")
    print("=" * 60)

    ok = True

    def env() -> str:
        import numpy
        import pandas

        return f"Python {sys.version.split()[0]} · numpy {numpy.__version__} · pandas {pandas.__version__}"

    ok &= _check("运行环境", env)

    def versions() -> str:
        from tas.version import CONTRACT_VERSION, SKILL_VERSION

        return f"技能 v{SKILL_VERSION} · 契约 v{CONTRACT_VERSION}"

    ok &= _check("版本", versions)

    def registry() -> str:
        from tas.bootstrap import bootstrap
        from tas.registry import DIMENSIONS, FACTORS, REPORT_SECTIONS, RULES

        bootstrap()
        planned = [key for key in DIMENSIONS.keys() if DIMENSIONS.describe(key).get("status") == "planned"]
        return (
            f"维度 {len(DIMENSIONS)}（planned: {', '.join(planned)}）· "
            f"因子 {len(FACTORS)} · 规则 {len(RULES)} · 报告段落 {len(REPORT_SECTIONS)}"
        )

    ok &= _check("插件注册表", registry)

    def pipeline() -> str:
        """离线合成数据跑一遍：取数 → 技术面维度 → 报告。"""
        import argparse

        from tas.cli import _analyze_symbols
        from tas.report import render_report

        ns = argparse.Namespace(
            symbols=["sh600519"],
            tech_spec=str(ROOT / "spec" / "technical" / "default.json"),
            group_set=None,
            N=None,
            min_bars=300,
            start="2018-01-01",
            end=None,
            as_of=None,
            adjust="qfq",
            offline=True,
            synthetic=True,
            cache_dir=None,
            verbose=False,
        )
        candidates, extra = _analyze_symbols(ns)
        if not candidates:
            raise RuntimeError("合成数据未产出候选")
        candidate = candidates[0]
        out = ROOT / "reports" / "session_start.html"
        render_report(candidate, out, manifest=extra["manifest"], spec=None, title="开场自检", generated_at="2026-01-01T00:00:00")
        return f"技术状态分 {candidate.score:.1f}，报告 {out.relative_to(ROOT)}"

    ok &= _check("离线全链路（合成数据 → 维度 → 单文件报告）", pipeline)

    print()
    if ok:
        print("状态：可以开工。用法：python analyze.py <标的> / python screen.py / python scan.py <标的...>")
    else:
        print("状态：有失败项，先按上面 [FAIL] 修复；环境缺少 numpy/pandas 时先 pip install -e .")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
