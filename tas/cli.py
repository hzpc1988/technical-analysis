"""TAS 命令行入口。

用户不用记命令——``SKILL.md`` 的触发词与裸标的路由由 :mod:`tas.skill.triggers` 负责；
本模块只实现四个动作：

    analyze  单标的/多标的技术面分析（终端摘要 + 可选单文件 HTML + JSON）
    screen   按声明式规格跑技术面选股（CSV/JSON/HTML 四件套）
    scan     一批标的的紧凑读数表（不做筛选结论）
    metacmd  dimensions / providers / spec / selftest / version

退出码约定：0 成功；1 运行失败（有可读中文原因）；2 用法错误。

**兼容性纪律**：本文件的命令名、参数名与输出文件名为对外接口；
改动须同步 SKILL.md / AGENTS.md / CHANGELOG 并升 SKILL_VERSION。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .bootstrap import bootstrap, status as bootstrap_status
from .contracts import (
    Candidate,
    DimensionStatus,
    Instrument,
    RunManifest,
    code_fingerprint,
    dump,
    new_run_id,
    sha256_json,
    direction_text,
)
from .dimensions.base import DimensionContext
from .dimensions.technical import TechnicalDimension, resolve_params
from .registry import DIMENSIONS
from .report import render_report, render_text
from .screening.outputs import write_outputs
from .screening.pipeline import analyze_instruments, run_screening
from .screening.spec import describe_spec, load_selection_spec, load_technical_spec
from .skill.triggers import SCREEN_TRIGGERS, describe_triggers, route
from .version import CONTRACT_VERSION, SKILL_VERSION

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TECH_SPEC = REPO_ROOT / "spec" / "technical" / "default.json"
DEFAULT_SELECTION_SPEC = REPO_ROOT / "spec" / "selection" / "technical_baseline.json"
REPORTS_DIR = REPO_ROOT / "reports"

KNOWN_COMMANDS = {
    "analyze",
    "分析",
    "screen",
    "选股",
    "筛选",
    "scan",
    "扫描",
    "dimensions",
    "providers",
    "spec",
    "selftest",
    "version",
    "-h",
    "--help",
}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _configure_stdout() -> None:
    """中文 Windows / 管道：统一 UTF-8，避免 GBK 编码崩在 emoji 或生僻字上。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - 老环境/重定向不支持就保持原样
            pass


def _now_iso() -> str:
    return dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _today() -> str:
    return dt.date.today().strftime("%Y-%m-%d")


def _resolve_path(value: str | Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    if (REPO_ROOT / path).exists():
        return REPO_ROOT / path
    return Path.cwd() / path


def _parse_adjust(value: str) -> str:
    return {"qfq": "qfq", "hfq": "hfq", "none": ""}.get(str(value).lower(), "qfq")


def _make_feed(args: argparse.Namespace):
    from .data.feed import DataFeed

    return DataFeed(
        cache_dir=getattr(args, "cache_dir", None),
        offline=bool(getattr(args, "offline", False)),
        synthetic=bool(getattr(args, "synthetic", False)),
        adjust=_parse_adjust(getattr(args, "adjust", "qfq")),
        verbose=bool(getattr(args, "verbose", False)),
    )


def _load_tech_config(path: str | Path) -> Dict[str, Any]:
    """读技术面规格；优先走 spec 层，规格层不可用时给等价的最小解析（便于排查）。"""
    resolved = _resolve_path(path)
    try:
        return load_technical_spec(resolved)
    except Exception:  # noqa: BLE001 - 规格层故障时降级到直接读 JSON，并保持同一结构
        data = json.loads(resolved.read_text(encoding="utf-8"))
        cfg: Dict[str, Any] = dict(data.get("params") or {})
        cfg["spec_id"] = str(data.get("spec_id", ""))
        cfg["spec_version"] = int(data.get("spec_version", 0))
        strength = cfg.get("strength_spec")
        if isinstance(strength, str):
            strength_path = _resolve_path(strength)
            cfg["strength_spec"] = json.loads(strength_path.read_text(encoding="utf-8")).get("params", {})
        return cfg


def _apply_overrides(cfg: Dict[str, Any], args: argparse.Namespace) -> Dict[str, Any]:
    out = dict(cfg)
    if getattr(args, "group_set", None):
        out["group_set"] = args.group_set
    if getattr(args, "N", None):
        out["N"] = float(args.N)
    if getattr(args, "min_bars", None):
        out["min_bars"] = int(args.min_bars)
    return out


def _fmt_score(score: Optional[float]) -> str:
    return "—" if score is None else f"{float(score):.1f}"


def _dir_word(direction: int) -> str:
    return direction_text(int(direction))


def _build_manifest(
    *,
    candidates: Sequence[Candidate],
    spec_id: str,
    spec_version: int,
    dimension_versions: Dict[str, str],
    data_sources: Sequence[str],
    as_of: str,
    degraded: Sequence[str],
    notes: Sequence[str] = (),
) -> RunManifest:
    from .contracts import sha256_json as _sha

    started = _now_iso()
    data_fp = _sha(
        [
            {
                "instrument": cand.instrument.key,
                "last_date": cand.meta.get("last_date", ""),
                "bars": cand.meta.get("bars", 0),
            }
            for cand in candidates
        ]
    )
    return RunManifest(
        run_id=new_run_id(),
        started_at=started,
        finished_at=_now_iso(),
        as_of=as_of,
        skill_version=SKILL_VERSION,
        contract_version=CONTRACT_VERSION,
        spec_id=spec_id,
        spec_version=spec_version,
        dimension_versions=dict(dimension_versions),
        data_sources=tuple(sorted(set(data_sources))),
        code_fingerprint=code_fingerprint(str(Path(__file__).resolve().parent)),
        data_fingerprint=data_fp,
        degraded=tuple(dict.fromkeys(degraded)),
        notes=tuple(notes),
    )


def _collect_degraded(candidates: Sequence[Candidate]) -> List[str]:
    out: List[str] = []
    for cand in candidates:
        for dimension_id, result in cand.dimensions.items():
            for item in result.degraded:
                out.append(f"{cand.instrument.symbol}/{dimension_id}: {item}")
    return out


# ---------------------------------------------------------------------------
# analyze / scan 共用：取数 → 维度分析 → Candidate
# ---------------------------------------------------------------------------
def _analyze_symbols(args: argparse.Namespace) -> Tuple[List[Candidate], Dict[str, Any]]:
    feed = _make_feed(args)
    base_cfg = _load_tech_config(getattr(args, "tech_spec", DEFAULT_TECH_SPEC))
    cfg = _apply_overrides(base_cfg, args)
    start = getattr(args, "start", None) or str(cfg.get("start") or "2018-01-01")
    as_of = getattr(args, "as_of", None)
    end = getattr(args, "end", None)
    dimension = TechnicalDimension()
    candidates: List[Candidate] = []
    data_sources: List[str] = []
    notes: List[str] = []
    if getattr(args, "synthetic", False):
        notes.append("合成数据（--synthetic）：仅用于验证计算链路，不是真实行情")

    symbols = list(getattr(args, "symbols", []) or [])
    for symbol in symbols:
        try:
            from .skill.resolve import resolve_instrument

            instrument = resolve_instrument(
                symbol,
                use_network=not bool(getattr(args, "offline", False)),
            )
        except Exception as exc:  # noqa: BLE001 - 识别失败不中断其余标的
            print(f"[错误] 无法识别标的 {symbol!r}：{exc}", file=sys.stderr)
            continue
        try:
            bars = feed.fetch(instrument, start=start, end=end, as_of=as_of)
        except Exception as exc:  # noqa: BLE001 - 取数失败不中断其余标的
            print(f"[错误] {instrument.key} 取数失败：{exc}", file=sys.stderr)
            continue
        ctx = DimensionContext(
            instrument=instrument,
            hub=feed.hub,
            as_of=as_of or bars.last_date,
            start=start,
            end=end,
            adjust=_parse_adjust(getattr(args, "adjust", "qfq")),
            config=cfg,
            bars=bars,
        )
        result = dimension.analyze(ctx)
        close = float(bars.frame["close"].iloc[-1]) if len(bars) else None
        candidate = Candidate(
            instrument=instrument,
            dimensions={dimension.dimension_id: result},
            score=result.score,
            factors=dict(result.factors),
            meta={
                "bars": len(bars),
                "first_date": bars.first_date,
                "last_date": bars.last_date,
                "close": close,
                "source": bars.source,
                "adjust": bars.adjust,
                "as_of": as_of or "",
                "data_synthetic": bool(bars.meta.get("synthetic")),
                "dimension_status": {dimension.dimension_id: result.status.value},
            },
        )
        candidates.append(candidate)
        data_sources.append(bars.source)
    manifest = _build_manifest(
        candidates=candidates,
        spec_id=str(cfg.get("spec_id", "")),
        spec_version=int(cfg.get("spec_version", 0) or 0),
        dimension_versions={dimension.dimension_id: dimension.version},
        data_sources=data_sources,
        as_of=as_of or (candidates[0].meta.get("last_date", "") if candidates else ""),
        degraded=_collect_degraded(candidates),
        notes=notes,
    )
    return candidates, {"manifest": manifest, "config": cfg, "feed": feed}


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------
def _cmd_analyze(args: argparse.Namespace) -> int:
    candidates, extra = _analyze_symbols(args)
    if not candidates:
        print("[失败] 没有任何标的分析成功；检查代码/网络/缓存，或用 --synthetic 验证链路。", file=sys.stderr)
        return 1
    manifest: RunManifest = extra["manifest"]
    for candidate in candidates:
        print()
        print(render_text(candidate))
    print()
    print(
        f"[清单] 技能 v{SKILL_VERSION} · 契约 v{CONTRACT_VERSION} · "
        f"数据源 {', '.join(manifest.data_sources) or '—'} · 运行 {manifest.run_id}"
    )
    if manifest.degraded:
        print(f"[降级] {len(manifest.degraded)} 项：")
        for item in manifest.degraded:
            print(f"  - {item}")
    html = getattr(args, "html", None)
    if html:
        payload: Any = candidates[0] if len(candidates) == 1 else candidates
        title = "技术面分析报告"
        path = render_report(
            payload,
            _resolve_path(html),
            manifest=manifest,
            spec=extra["config"],
            title=title,
        )
        print(f"[报告] {path}")
    json_out = getattr(args, "json_out", None)
    if json_out:
        payload = [candidate.as_dict() for candidate in candidates] if len(candidates) > 1 else candidates[0].as_dict()
        path = dump({"manifest": manifest.as_dict(), "candidates": payload} if len(candidates) > 1 else {"manifest": manifest.as_dict(), "candidate": payload}, _resolve_path(json_out))
        print(f"[JSON] {path}")
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    candidates, extra = _analyze_symbols(args)
    if not candidates:
        print("[失败] 没有任何标的扫描成功。", file=sys.stderr)
        return 1
    print("代码        名称        技术分  势   段   笔   分型  共振      段力度  数据截至")
    for candidate in candidates:
        tech = candidate.dimensions.get("technical")
        readings = (tech.readings if tech else {}) or {}
        levels = readings.get("levels", {})
        strength = (readings.get("strength") or {}).get("levels", {})
        res = (readings.get("strength") or {}).get("resonance", "—")
        seg_state = (strength.get("段") or {}).get("state", "—")
        print(
            f"{candidate.instrument.symbol:<11} {candidate.instrument.name[:6]:<8} "
            f"{_fmt_score(candidate.score):>6}  "
            f"{_dir_word(levels.get('势', {}).get('direction', 0)):<4}"
            f"{_dir_word(levels.get('段', {}).get('direction', 0)):<4}"
            f"{_dir_word(levels.get('笔', {}).get('direction', 0)):<4}"
            f"{_dir_word(levels.get('分型', {}).get('direction', 0)):<5}"
            f"{res:<8}{seg_state:<5}{candidate.meta.get('last_date', '—')}"
        )
    manifest: RunManifest = extra["manifest"]
    print(f"\n[清单] 数据源 {', '.join(manifest.data_sources) or '—'} · 降级 {len(manifest.degraded)} 项")
    for item in manifest.degraded:
        print(f"  - {item}")
    return 0


def _cmd_screen(args: argparse.Namespace) -> int:
    spec_path = _resolve_path(getattr(args, "spec", DEFAULT_SELECTION_SPEC))
    spec = load_selection_spec(spec_path)
    as_of_override = getattr(args, "as_of", None)
    if as_of_override:
        spec = replace(spec, data=replace(spec.data, as_of=as_of_override))
    feed = _make_feed(args)
    if getattr(args, "dry_run", False):
        print(describe_spec(spec))
        print("[dry-run] 未取数、未评分；去掉 --dry-run 执行。")
        return 0
    try:
        result = run_screening(
            spec,
            feed.hub,
            workers=int(getattr(args, "workers", None) or spec.data.workers or 4),
            now=_now_iso(),
        )
    except Exception as exc:  # noqa: BLE001 - 管线失败要给中文原因与退出码
        print(f"[失败] 选股运行失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    outdir = (
        _resolve_path(args.out)
        if getattr(args, "out", None)
        else REPORTS_DIR / f"screen_{_today()}"
    )
    paths = write_outputs(result, outdir)
    html_path = _resolve_path(args.html) if getattr(args, "html", None) else outdir / "report.html"
    report_path = render_report(
        result,
        html_path,
        manifest=result.manifest,
        spec=spec,
        title="技术面选股报告",
        csv_path=str(paths["selected"]),
    )
    print(describe_spec(spec))
    print()
    print(
        f"[结果] 股票池 {result.universe_size} 只 → 完成分析 {result.analyzed} 只 → "
        f"入选 {len(result.selected)} 只"
    )
    if result.selected:
        print("排名  代码        名称        技术分  势   段   笔   分型")
        for candidate in result.selected:
            tech = candidate.dimensions.get("technical")
            levels = ((tech.readings if tech else {}) or {}).get("levels", {})
            print(
                f"{candidate.rank if candidate.rank is not None else '—':<5} "
                f"{candidate.instrument.symbol:<11} {candidate.instrument.name[:6]:<8} "
                f"{_fmt_score(candidate.score):>6}  "
                f"{_dir_word(levels.get('势', {}).get('direction', 0)):<4}"
                f"{_dir_word(levels.get('段', {}).get('direction', 0)):<4}"
                f"{_dir_word(levels.get('笔', {}).get('direction', 0)):<4}"
                f"{_dir_word(levels.get('分型', {}).get('direction', 0)):<5}"
            )
    if result.degraded:
        print(f"\n[降级] {len(result.degraded)} 项（报告与 results.json 均有记录）")
        for item in result.degraded[:10]:
            print(f"  - {item}")
    print()
    print(f"[结果文件] {paths['selected']}")
    print(f"[明细文件] {paths['rejected']}")
    print(f"[JSON]     {paths['results']}")
    print(f"[报告]     {report_path}")
    return 0


def _cmd_dimensions(args: argparse.Namespace) -> int:
    snapshot = bootstrap_status()
    if getattr(args, "json", False):
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        return 0
    dimensions = snapshot["registries"]["dimensions"]
    print(f"技能 v{snapshot['skill_version']} · 契约 v{snapshot['contract_version']} · 已注册维度 {len(dimensions)}：")
    print()
    for dimension_id, meta in dimensions.items():
        print(f"- {dimension_id:<12} {meta.get('display_name', ''):<8} 状态 {meta.get('status', 'available'):<10} 版本 {meta.get('version', '')}")
        caps = meta.get("required_capabilities") or []
        if caps:
            print(f"    需要能力：{', '.join(caps)}")
        if meta.get("description"):
            print(f"    {meta['description']}")
    print()
    print("说明：planned 维度是已冻结的接口占位（基本面 / 基金指数 / 资金面），")
    print("      选股规格里启用后会自动跳过并在结果中标注降级，不会产出假数据。")
    return 0


def _cmd_providers(args: argparse.Namespace) -> int:
    feed = _make_feed(args)
    try:
        described = feed.hub.describe()
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] 读取供应方清单失败：{exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps(described, ensure_ascii=False, indent=2))
        return 0
    print("数据能力与供应方：")
    for capability, providers in described.items():
        print(f"\n[{capability}]")
        if not providers:
            print("  （无可用供应方）")
            continue
        for item in providers:
            available = "可用" if item.get("available") else "未启用"
            reason = item.get("reason") or ""
            print(f"  - {item.get('provider_id', '?'):<10} 优先级 {item.get('priority', '?')}  {available}  {reason}")
    print()
    print("预留能力（基本面/资金面/基金档案/指数成分/宏观/一致预期/新闻）当前无供应方；")
    print("接入方式见 tas/contracts/capabilities.py 与 架构论证方案.md §十。")
    return 0


def _cmd_spec(args: argparse.Namespace) -> int:
    path = _resolve_path(args.path)
    try:
        spec = load_selection_spec(path)
    except Exception as exc:  # noqa: BLE001 - 规格错误要清楚报出来
        print(f"[失败] 规格不合法：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps(spec.as_dict(), ensure_ascii=False, indent=2))
        return 0
    print(describe_spec(spec))
    return 0


def _cmd_selftest(args: argparse.Namespace) -> int:
    """离线自检：注册表 + 合成数据全链路 + 报告生成。不联网。"""
    failures: List[str] = []

    def check(name: str, fn) -> None:
        try:
            detail = fn()
            print(f"[OK]   {name}" + (f"：{detail}" if detail else ""))
        except Exception as exc:  # noqa: BLE001 - 自检要汇总所有失败项
            failures.append(name)
            print(f"[FAIL] {name}：{type(exc).__name__}: {exc}")

    check("注册表：维度", lambda: f"{len(DIMENSIONS)} 个：{', '.join(DIMENSIONS.keys())}")
    check("注册表：因子/规则/报告段落", lambda: _registry_counts())

    ns = argparse.Namespace(
        symbols=["sh600519"],
        tech_spec=str(DEFAULT_TECH_SPEC),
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
    holder: Dict[str, Any] = {}

    def step_analyze() -> str:
        candidates, extra = _analyze_symbols(ns)
        if not candidates:
            raise RuntimeError("合成数据未产出候选")
        candidate = candidates[0]
        result = candidate.dimensions["technical"]
        if result.status not in (DimensionStatus.OK, DimensionStatus.DEGRADED):
            raise RuntimeError(f"维度状态异常：{result.status.value} {result.degraded}")
        holder["candidates"] = candidates
        holder["manifest"] = extra["manifest"]
        return f"技术状态分 {_fmt_score(candidate.score)}，证据 {len(result.evidence)} 条"

    check("合成数据全链路（取数→维度）", step_analyze)

    def step_report() -> str:
        candidates = holder.get("candidates") or []
        if not candidates:
            raise RuntimeError("缺少候选，无法生成报告")
        out = Path(args.out) if getattr(args, "out", None) else REPO_ROOT / "reports" / "selftest_report.html"
        path = render_report(candidates[0], _resolve_path(out), manifest=holder.get("manifest"), spec=None, title="技术面自检报告", generated_at="2026-01-01T00:00:00")
        text = path.read_text(encoding="utf-8")
        if "http://" in text or "https://" in text:
            raise RuntimeError("报告含外部资源引用（应为单文件离线）")
        return f"{path}（{len(text)} 字节）"

    check("单文件报告（无外部资源）", step_report)
    print()
    if failures:
        print(f"[失败] 自检未通过 {len(failures)} 项：{', '.join(failures)}")
        return 1
    print("[通过] 自检全部通过（离线、合成数据）")
    return 0


def _registry_counts() -> str:
    from .registry import FACTORS, REPORT_SECTIONS, RULES

    return f"因子 {len(FACTORS)} / 规则 {len(RULES)} / 报告段落 {len(REPORT_SECTIONS)}"


def _cmd_version(args: argparse.Namespace) -> int:
    print(f"TAS 技术面分析与选股技能")
    print(f"技能版本   {SKILL_VERSION}")
    print(f"契约版本   {CONTRACT_VERSION}")
    print(f"仓库根     {REPO_ROOT}")
    print(describe_triggers())
    return 0


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------
def _add_io_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--adjust", choices=["qfq", "hfq", "none"], default="qfq", help="复权方式（默认前复权）")
    parser.add_argument("--offline", action="store_true", help="只用本地缓存/本地文件，不联网")
    parser.add_argument("--synthetic", action="store_true", help="合成数据（验证链路；报告会标注）")
    parser.add_argument("--cache-dir", default=None, help="缓存目录（默认 ~/.cache/tas 或 TAS_CACHE）")
    parser.add_argument("--workers", type=int, default=None, help="取数并发（默认 4）")
    parser.add_argument("--verbose", action="store_true", help="打印取数过程")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tas",
        description="技术面分析与选股技能：分型/笔/段/势 · 均线组 · 方向 · 力度 · 可扩展选股管线",
        epilog="也可以直接说：tas 600519（分析）；tas 选股（跑基线选股）；tas 扫描 600519 000001",
    )
    parser.add_argument("--version", action="version", version=f"tas {SKILL_VERSION}（契约 {CONTRACT_VERSION}）")
    sub = parser.add_subparsers(dest="command", metavar="<command|触发词|标的>")

    p_analyze = sub.add_parser("analyze", aliases=["分析"], help="单标的/多标的技术面分析")
    p_analyze.add_argument("symbols", nargs="+", help="代码/名称，如 600519、sh000300、AAPL")
    _add_io_options(p_analyze)
    p_analyze.add_argument("--group-set", choices=["第1组", "第2组", "第3组"], default=None)
    p_analyze.add_argument("--N", type=float, default=None, help="均线倍率（默认 1）")
    p_analyze.add_argument("--start", default=None, help="起始日 YYYY-MM-DD")
    p_analyze.add_argument("--end", default=None, help="结束日 YYYY-MM-DD")
    p_analyze.add_argument("--as-of", dest="as_of", default=None, help="PIT 截止日 YYYY-MM-DD")
    p_analyze.add_argument("--min-bars", type=int, default=None)
    p_analyze.add_argument("--tech-spec", default=str(DEFAULT_TECH_SPEC), help="技术面规格 JSON")
    p_analyze.add_argument("--html", default=None, help="生成单文件 HTML 报告")
    p_analyze.add_argument("--json", dest="json_out", default=None, help="结果 JSON 落盘")

    p_scan = sub.add_parser("scan", aliases=["扫描"], help="一批标的的紧凑读数表")
    p_scan.add_argument("symbols", nargs="+")
    _add_io_options(p_scan)
    p_scan.add_argument("--group-set", choices=["第1组", "第2组", "第3组"], default=None)
    p_scan.add_argument("--N", type=float, default=None)
    p_scan.add_argument("--start", default=None)
    p_scan.add_argument("--end", default=None)
    p_scan.add_argument("--as-of", dest="as_of", default=None)
    p_scan.add_argument("--min-bars", type=int, default=None)
    p_scan.add_argument("--tech-spec", default=str(DEFAULT_TECH_SPEC))

    p_screen = sub.add_parser("screen", aliases=["选股", "筛选"], help="按声明式规格跑选股管线")
    p_screen.add_argument("--spec", default=str(DEFAULT_SELECTION_SPEC), help="选股规格 JSON")
    p_screen.add_argument("--out", default=None, help="输出目录（默认 reports/screen_<日期>）")
    p_screen.add_argument("--html", default=None, help="HTML 报告路径（默认 <out>/report.html）")
    p_screen.add_argument("--dry-run", action="store_true", help="只校验规格并打印，不取数")
    _add_io_options(p_screen)
    p_screen.add_argument("--as-of", dest="as_of", default=None, help="PIT 截止日（覆盖规格）")

    p_dim = sub.add_parser("dimensions", help="列出分析维度与接口状态（含 planned 路线图）")
    p_dim.add_argument("--json", action="store_true", help="输出 JSON 快照")

    p_prov = sub.add_parser("providers", help="列出数据能力与供应方")
    p_prov.add_argument("--json", action="store_true")
    _add_io_options(p_prov)

    p_spec = sub.add_parser("spec", help="校验/说明一个选股规格")
    p_spec.add_argument("path")
    p_spec.add_argument("--json", action="store_true")

    p_self = sub.add_parser("selftest", help="离线自检（注册表 + 合成数据全链路 + 报告）")
    p_self.add_argument("--out", default=None, help="自检报告输出路径")

    sub.add_parser("version", help="版本与用法")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdout()
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] not in KNOWN_COMMANDS:
        intent, rest = route(raw)
        if intent == "analyze":
            raw = ["analyze", *rest]
        elif intent == "screen":
            raw = ["screen", *rest]
        elif intent == "scan":
            raw = ["scan", *rest]
        elif intent == "help":
            raw = ["--help"]
        else:
            print(f"[用法] 认不出 {raw[0]!r} 是什么。{describe_triggers()}", file=sys.stderr)
            print("      用 `tas --help` 看全部命令。", file=sys.stderr)
            return 2
    bootstrap()
    parser = build_parser()
    args = parser.parse_args(raw)
    command = getattr(args, "command", None)
    if command is None:
        parser.print_help()
        return 0
    dispatch = {
        "analyze": _cmd_analyze,
        "分析": _cmd_analyze,
        "scan": _cmd_scan,
        "扫描": _cmd_scan,
        "screen": _cmd_screen,
        "选股": _cmd_screen,
        "筛选": _cmd_screen,
        "dimensions": _cmd_dimensions,
        "providers": _cmd_providers,
        "spec": _cmd_spec,
        "selftest": _cmd_selftest,
        "version": _cmd_version,
    }
    handler = dispatch.get(command)
    if handler is None:
        parser.print_help()
        return 2
    return int(handler(args) or 0)


if __name__ == "__main__":  # pragma: no cover - 由 tas/__main__.py 或脚本入口调用
    raise SystemExit(main())
