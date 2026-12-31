#!/usr/bin/env python3
"""基础财务条件与技术条件选股 · 卡片版 HTML（无横向滚动）。"""
from __future__ import annotations

import argparse
import html as html_lib
import json
from pathlib import Path
from typing import Any, Dict, List

from scripts._atomic import write_json_atomic, write_text_atomic  # noqa: E402
from tas.engine.condition import (  # noqa: E402
    MIN_BARS_FOR_GROUP_1,
    MIN_BARS_FOR_GROUP_2,
    MIN_BARS_FOR_GROUP_3,
)
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/realtime"
DATA = OUT / "current_full.json"
FILENAME = "基础财务条件与技术条件选股.html"


def money(v: Any) -> str:
    return "—" if v is None else f"{float(v):.2f}"


def pct(v: Any) -> str:
    return "—" if v is None else f"{float(v):.1f}%"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(DATA))
    ap.add_argument("--out-dir", default=str(OUT))
    args = ap.parse_args()
    raw = json.loads(Path(args.data).read_text(encoding="utf-8"))
    rows: List[Dict[str, Any]] = raw["rows"]
    meta = raw.get("meta") or {}
    as_of = str(raw.get("as_of") or "")
    as_of_text = f"{as_of[:4]}-{as_of[4:6]}-{as_of[6:8]}" if len(as_of) == 8 else "—"
    count = len(rows)
    group_order = list(raw.get("group_order") or ("第1组", "第2组", "第3组", "新第1组", "新第2组", "新第3组"))
    group_labels = raw.get("group_labels") or {}
    group_counts = {g: sum(g in r.get("groups", []) for r in rows) for g in group_order}

    def group_short(g: str) -> str:
        return str((group_labels.get(g) or {}).get("short") or g)

    def group_full(g: str) -> str:
        return str((group_labels.get(g) or {}).get("full") or g)

    buttons_html = "\n    ".join(
        f'<button data-f="{g}" title="{group_full(g)}">{group_short(g)}（{group_counts[g]}）</button>'
        for g in group_order
    )

    def sort_key(r: Dict[str, Any]):
        ttm = r.get("ttm") or [None, None, None, None]
        g = r.get("g") or [None, None, None]
        latest_ttm = ttm[3] if len(ttm) > 3 else None
        latest_g = g[0] if g else None
        return (
            latest_ttm is None,
            -(float(latest_ttm) if latest_ttm is not None else 0.0),
            latest_g is None,
            -(float(latest_g) if latest_g is not None else 0.0),
            -(float(g[1]) if len(g) > 1 and g[1] is not None else 0.0),
            -(float(g[2]) if len(g) > 2 and g[2] is not None else 0.0),
            str(r.get("symbol", "")),
        )

    rows = sorted(rows, key=sort_key)
    payload = json.dumps(rows, ensure_ascii=False)
    mode_labels = {
        "local_tdx": "本地通达信",
        "local_realtime": "本地实时扫描",
        "cloud_external": "云端外部源",
    }
    status_labels = {
        "ok": "正常",
        "empty": "空结果（正常）",
        "unknown": "部分完成（有错误）",
        "failed": "失败",
    }
    source_labels = {
        "tdx": "通达信",
        "tencent": "腾讯报价",
        "tencent_long_history": "腾讯长历史",
        "external_long_history": "外部长历史（腾讯优先，Baostock回退）",
        "eastmoney_dmsk": "东方财富财务",
    }
    mode_text = mode_labels.get(str(meta.get("mode") or ""), str(meta.get("mode") or "—"))
    status_text = status_labels.get(str(meta.get("status") or ""), str(meta.get("status") or "—"))
    sources_text = "、".join(
        source_labels.get(str(name), str(name)) for name in (meta.get("data_sources") or [])
    ) or "—"
    freshness = meta.get("local_data_freshness") or {}
    freshness_line = ""
    if freshness:
        fresh_text = {"fresh": "已确认", "unknown": "未能自动确认"}.get(
            str(freshness.get("status") or ""), str(freshness.get("status") or "—")
        )
        freshness_line = (
            '<div class="meta">行情检查：'
            + html_lib.escape(fresh_text)
            + " · "
            + html_lib.escape(str(freshness.get("detail") or ""))
            + "</div>"
        )

    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>基础财务条件与技术条件选股 · {count}只 · {as_of_text}</title>
<style>
:root{{
  --ink:#122033;--muted:#718198;--line:#e3eaf3;--bg:#f4f7fb;--card:#ffffff;
  --teal:#14635b;--teal2:#e9f7f3;--blue:#3157d5;--blue2:#eef2ff;
  --amber:#a2610a;--amber2:#fff7e8;--red:#b42335;--green:#16794a;
  --shadow:0 2px 6px rgba(18,32,51,.04),0 14px 34px rgba(18,32,51,.07);
  --shadow2:0 4px 10px rgba(18,32,51,.06),0 22px 48px rgba(18,32,51,.12);
}}
*{{box-sizing:border-box}}
html,body{{overflow-x:hidden}}
body{{
  margin:0;color:var(--ink);
  background:
    radial-gradient(900px 400px at 8% -8%, #e4f4f1 0%, transparent 60%),
    radial-gradient(900px 500px at 100% 0%, #e9efff 0%, transparent 58%),
    linear-gradient(180deg,#f5f9fd 0%,var(--bg) 100%);
  font:14px/1.6 "Microsoft YaHei","PingFang SC","Noto Sans SC",system-ui,sans-serif;
}}
.wrap{{max-width:1500px;margin:0 auto;padding:24px 28px 42px}}
.page-head{{display:flex;justify-content:space-between;align-items:flex-end;gap:18px;flex-wrap:wrap;padding-bottom:13px;border-bottom:1px solid var(--line)}}
h1{{font-size:28px;line-height:1.2;margin:0 0 5px;letter-spacing:.2px}}
.meta{{color:var(--muted);font-size:12.5px}}
.toolbar{{position:sticky;top:8px;z-index:20;display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:12px 0 10px;padding:8px;background:rgba(255,255,255,.9);border:1px solid var(--line);border-radius:13px;box-shadow:var(--shadow);backdrop-filter:blur(10px)}}
button{{cursor:pointer;border:1px solid var(--line);background:#fff;color:var(--ink);padding:6px 11px;border-radius:8px;font-size:12.5px;transition:.15s ease}}
button:hover{{border-color:#b8cde0;transform:translateY(-1px)}}
button.active{{background:var(--teal);border-color:var(--teal);color:#fff;box-shadow:0 6px 16px rgba(15,118,110,.22)}}
input{{margin-left:auto;min-width:240px;background:#f8fbfe;border:1px solid var(--line);border-radius:8px;padding:7px 11px;outline:none;font-size:12.5px}}
input:focus{{border-color:var(--teal);box-shadow:0 0 0 3px #0f766e12}}
.count{{font-size:12px;color:var(--muted);white-space:nowrap;padding:0 4px}}
.count b{{color:var(--ink)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr));gap:11px}}
.card{{position:relative;background:var(--card);border:1px solid var(--line);border-top:3px solid var(--accent,var(--teal));border-radius:18px;padding:13px 15px 11px;box-shadow:var(--shadow);transition:.18s ease;overflow:hidden}}
.card:hover{{box-shadow:var(--shadow2);transform:translateY(-2px)}}
.card.g1{{--accent:#14635b;--accent-soft:var(--teal2)}}
.card.g2{{--accent:#3157d5;--accent-soft:var(--blue2)}}
.card.g3{{--accent:#7c3aed;--accent-soft:#f4efff}}
.head{{display:flex;justify-content:space-between;align-items:flex-start;gap:8px}}
.identity{{display:flex;align-items:center;gap:7px;flex-wrap:wrap;min-width:0}}
.rank{{display:grid;place-items:center;width:28px;height:28px;border-radius:9px;background:var(--accent-soft,var(--teal2));color:var(--accent,var(--teal));font-size:11px;font-weight:900;line-height:1;font-variant-numeric:tabular-nums;flex-shrink:0}}
.code{{font-size:11px;letter-spacing:.4px;color:var(--muted);font-weight:600}}
.name{{font-size:16.5px;font-weight:900;line-height:1.18;overflow-wrap:anywhere}}
.badge{{display:inline-block;border-radius:6px;padding:2px 6px;font-size:10.5px;font-weight:700;white-space:nowrap;flex-shrink:0}}
.re-b{{background:var(--amber2);color:var(--amber);border:1px solid #f0d39c}}
.tech{{margin:7px 0 2px;display:flex;flex-direction:column;gap:3px}}
.tech-line{{display:flex;gap:5px;align-items:flex-start;flex-wrap:wrap;font-size:11px;line-height:1.45}}
.tech-text{{font-weight:700;color:var(--green);min-width:0;overflow-wrap:anywhere}}
.chip{{background:var(--accent-soft,var(--teal2));color:var(--accent,var(--teal));border:1px solid #cfe1ee;border-radius:5px;padding:0 5px;font-weight:800;font-size:10.5px;cursor:help}}
.ok{{color:var(--green);font-weight:700}}
.down{{color:var(--red);font-weight:700}}
.dbl{{color:var(--blue);background:var(--blue2);border:1px solid #c8d7ff;border-radius:5px;padding:0 5px;font-weight:700;font-size:10.5px}}
.and{{color:#9aabba;font-weight:800;font-size:11px}}
.fin-title{{display:flex;justify-content:space-between;align-items:center;gap:6px;margin:6px 0 0;padding-top:5px;border-top:1px dashed #e1eaf3;font-size:10.5px;color:var(--muted);font-weight:700;line-height:1.3}}
.single-toggle{{padding:1px 6px;font-size:10px;border-radius:5px;color:var(--blue);border:1px solid #c8d7ff;background:var(--blue2);line-height:1.25}}
.fin{{margin-top:4px;display:grid;grid-template-columns:repeat(3,1fr);gap:6px}}
.cell{{background:#f8fbfe;border:1px solid #e4eef7;border-radius:8px;padding:5px 7px;min-width:0}}
.cell .lab{{font-size:10px;color:var(--muted);line-height:1.2}}
.cell .val{{font-size:15.5px;font-weight:900;font-variant-numeric:tabular-nums;white-space:nowrap;line-height:1.3}}
.cell .ring{{margin-top:1px;font-size:10.5px;font-weight:800;color:var(--teal);font-variant-numeric:tabular-nums;white-space:nowrap;line-height:1.2}}
.bottom{{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-top:5px;line-height:1.2}}
.tag{{font-size:10.5px;color:var(--amber);margin-left:2px}}
.tag:empty{{display:none}}
button.detail{{padding:2px 7px;font-size:10.5px;border-radius:5px;color:var(--blue);border-color:#c8d7ff;background:var(--blue2);flex-shrink:0;line-height:1.2}}
.detail{{display:none;margin-top:8px;padding-top:7px;border-top:1px dashed #e1eaf3}}
.detail.open{{display:block}}
.detail h4{{font-size:11px;margin:6px 0 3px;color:var(--muted);font-weight:700}}
.mini{{width:100%;border-collapse:collapse;table-layout:fixed}}
.mini th,.mini td{{padding:3px 3px;font-size:10px;border-bottom:1px solid #edf3f8;text-align:right;word-break:break-word}}
.mini th:first-child,.mini td:first-child{{text-align:left;color:var(--muted)}}
.mini th{{font-weight:500;color:var(--muted)}}
.foot{{color:var(--muted);font-size:11.5px;margin-top:14px;line-height:1.65}}
.empty{{grid-column:1/-1;background:var(--card);border:1px dashed var(--line);border-radius:14px;padding:34px 20px;text-align:center;color:var(--muted);font-size:13px}}
@media(max-width:1100px){{.page-head{{align-items:flex-start}}}}
@media(max-width:640px){{.wrap{{padding:14px}}h1{{font-size:23px}}input{{margin-left:0;width:100%}}.grid{{grid-template-columns:1fr}}}}
@media print{{body{{background:#fff}}button,input,.toolbar{{display:none}}.card{{break-inside:avoid;box-shadow:none}}}}
</style>
</head>
<body>
<div class="wrap">
  <div class="page-head">
    <div>
      <h1>基础财务条件与技术条件选股</h1>
      <div class="meta">技术数据日 {as_of_text} · 财务期 {meta.get("financial_period") or raw.get("financial_period") or "—"}</div>
      <div class="meta">版本 {meta.get("build_id") or "—"} · 环境 {html_lib.escape(mode_text)} · 状态 {html_lib.escape(status_text)} · 来源 {html_lib.escape(sources_text)}</div>
      {freshness_line}
    </div>
  </div>

  <div class="toolbar">
        {buttons_html}
    <input id="q" placeholder="搜索代码 / 名称 / 组别">
    <span class="count">共 <b id="total">{count}</b> 只</span>
  </div>

  <div class="grid" id="cards"></div>

  <div class="foot">技术条件：势上段下三组 OR 势上段上三组，任一组基础条件 + 对应分支全部成立。各组最少历史：第1组 {MIN_BARS_FOR_GROUP_1:,} 根、第2组 {MIN_BARS_FOR_GROUP_2:,} 根、第3组 {MIN_BARS_FOR_GROUP_3:,} 根；不足对应门槛的组不参与判断。财务：CWTJ = TTM 环比 AND 单季同比。</div>
</div>

<script>
const DATA = {payload};
const box = document.getElementById('cards');
const money = v => v === null || v === undefined ? '—' : Number(v).toFixed(2);
const pct = v => v === null || v === undefined ? '—' : Number(v).toFixed(1) + '%';
function gclass(groups) {{
  const g = (groups && groups[0]) ? groups[0] : '第1组';
  return 'g' + (g.match(/\\d+/) || ['1'])[0];
}}
function render(list) {{
  if (!list.length) {{ box.innerHTML = '<div class="empty">没有匹配的股票</div>'; return; }}
  box.innerHTML = list.map((r, idx) => {{
    const tech = r.group_rows.map(g => `<div class="tech-line"><span class="chip" title="${{g.group_full || g.group}}">${{g.group_short || g.group}}</span><span class="tech-text" title="① = 当前仍处于该级别转向上以来的第一次向下过程中">${{g.tech}}</span></div>`).join('');
    const badge = r.status ? `<span class="badge ${{r.restated ? 're-b' : ''}}">${{r.status}}</span>` : '';
    return `<div class="card ${{gclass(r.groups)}}" data-g="${{r.groups.join(' ')}}" data-n="${{r.symbol}} ${{r.name}}" data-re="${{r.restated?1:0}}">
      <div class="head">
        <div class="identity"><span class="rank">${{String(idx+1).padStart(2,'0')}}</span><span class="code">${{r.symbol}}</span><span class="name">${{r.name}}</span></div>
        ${{badge}}
      </div>
      <div class="tech">${{tech}}</div>
      <div class="fin-title">扣非 TTM（亿元）及环比（%）</div>
      <div class="fin">
        <div class="cell"><div class="lab">Q-2</div><div class="val">${{money(r.ttm[1])}}</div><div class="ring">${{pct(r.g[2])}}</div></div>
        <div class="cell"><div class="lab">Q-1</div><div class="val">${{money(r.ttm[2])}}</div><div class="ring">${{pct(r.g[1])}}</div></div>
        <div class="cell"><div class="lab">本季</div><div class="val">${{money(r.ttm[3])}}</div><div class="ring">${{pct(r.g[0])}}</div></div>
      </div>
      <div class="fin-title">扣非单季（亿元）及同比（%）<button class="single-toggle" id="b-${{idx}}" onclick="toggleSingle(${{idx}})">展开 ▾</button></div>
      <div class="fin" id="s-${{idx}}" style="display:none">
        <div class="cell"><div class="lab">Q-2</div><div class="val">${{money(r.single[3])}}</div><div class="ring">${{pct(r.g4[2])}}</div></div>
        <div class="cell"><div class="lab">Q-1</div><div class="val">${{money(r.single[4])}}</div><div class="ring">${{pct(r.g4[1])}}</div></div>
        <div class="cell"><div class="lab">本季</div><div class="val">${{money(r.single[5])}}</div><div class="ring">${{pct(r.g4[0])}}</div></div>
      </div>
      <div class="bottom"><div><span class="tag">${{(r.tags||[]).join('、')}}</span></div><button class="detail" onclick="toggle(${{idx}})">明细</button></div>
      <div class="detail" id="d-${{idx}}">
        <h4>TTM（亿元，旧 → 新）</h4>
        <table class="mini"><tr><th>前4期</th><th>Q-2</th><th>Q-1</th><th>本季</th></tr><tr>${{r.ttm.map(v=>`<td>${{money(v)}}</td>`).join('')}}</tr></table>
        <h4>单季（亿元，旧 → 新）</h4>
        <table class="mini"><tr><th>前7期</th><th>前6期</th><th>前5期</th><th>Q-2</th><th>Q-1</th><th>本季</th></tr><tr>${{r.single.map(v=>`<td>${{money(v)}}</td>`).join('')}}</tr></table>
        <h4>TTM 环比 / 单季同比（旧 → 新）</h4>
        <table class="mini"><tr><th>项目</th><th>Q-2</th><th>Q-1</th><th>本季</th></tr>
          <tr><td>TTM</td><td>${{pct(r.g[2])}}</td><td>${{pct(r.g[1])}}</td><td>${{pct(r.g[0])}}</td></tr>
          <tr><td>单季</td><td>${{pct(r.g4[2])}}</td><td>${{pct(r.g4[1])}}</td><td>${{pct(r.g4[0])}}</td></tr>
        </table>
      </div>
    </div>`;
  }}).join('');
}}
function toggle(i) {{ document.getElementById('d-'+i).classList.toggle('open'); }}
function toggleSingle(i) {{
  const box = document.getElementById('s-'+i), btn = document.getElementById('b-'+i);
  const open = box.style.display === 'none';
  box.style.display = open ? 'grid' : 'none';
  btn.textContent = open ? '收起 ▴' : '展开 ▾';
}}
let filter='all';
function apply() {{
  const q=document.getElementById('q').value.trim().toLowerCase();
  const list=DATA.filter(r=>{{
    const okF=filter==='all'||r.groups.includes(filter);
    const okQ=!q||(r.symbol+' '+r.name+' '+r.groups.join(' ')).toLowerCase().includes(q);
    return okF&&okQ;
  }});
  render(list); document.getElementById('total').textContent=list.length;
}}
document.querySelectorAll('button[data-f]').forEach(b=>b.onclick=()=>{{
  const same = filter === b.dataset.f;
  document.querySelectorAll('button[data-f]').forEach(x=>x.classList.remove('active'));
  if (same) {{ filter = 'all'; }} else {{ b.classList.add('active'); filter = b.dataset.f; }}
  apply();
}});
document.getElementById('q').oninput=apply;
apply();
</script>
</body>
</html>
"""
    out = Path(args.out_dir) / f"基础财务条件与技术条件选股_{count}只_{as_of_text}.html"
    write_text_atomic(out, html)
    print("written", out, "count", count)


if __name__ == "__main__":
    main()
