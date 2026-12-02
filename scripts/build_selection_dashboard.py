#!/usr/bin/env python3
"""36 只选股 · 完整财务序列 HTML 仪表盘（浅色高可读版）。"""
from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/final_selection_20261201_plus"
SEL = OUT / "selected_36.json"
CAND = ROOT / "reports/fin_screen_all/financial_candidates.json"

GROUP_META = {
    "第1组": ("64N", "JX_64N", "32N", "JX_32N", "16N", "DBL_4N"),
    "第2组": ("128N", "JX_128N", "64N", "JX_64N", "32N", "DBL_8N"),
    "第3组": ("256N", "JX_256N", "128N", "JX_128N", "64N", "DBL_16N"),
}
TTM_DATES = ["2025FY", "2026Q1", "2026Q2", "2026Q3"]
SINGLE_DATES = ["2025Q1", "2025Q2", "2025Q3", "2026Q1", "2026Q2", "2026Q3"]
SINGLE_PRIOR = 3


def fmt_money(v: Any) -> str:
    return "—" if v is None else f"{float(v):.2f}"


def fmt_pct(v: Any) -> str:
    return "—" if v is None else f"{float(v):.1f}%"


def build_records() -> List[Dict[str, Any]]:
    selected = json.loads(SEL.read_text(encoding="utf-8"))["rows"]
    candidates = {x["symbol"]: x for x in json.loads(CAND.read_text(encoding="utf-8"))["candidates"]}
    out: List[Dict[str, Any]] = []
    for index, row in enumerate(selected, 1):
        fin = candidates.get(row["symbol"], {})
        ttm = list(fin.get("ttm") or [None] * 8)
        single = list(fin.get("single") or [None] * 7)
        g4 = list(fin.get("g4") or [None, None, None])
        # TTM: 2025FY, 2026Q1, 2026Q2, 2026Q3
        ttm_values = []
        for raw in (ttm[3], ttm[2], ttm[1], ttm[0]):
            ttm_values.append(None if raw is None else float(raw) / 1e4)
        # 单季：上一年 Q1/Q2/Q3 + 本年 Q1/Q2/Q3
        single_values = []
        for raw in (single[6], single[5], single[4], single[2], single[1], single[0]):
            single_values.append(None if raw is None else float(raw) / 1e8)
        groups = row["groups"].split("、")
        group_rows = []
        for group in groups:
            g = row["condition"]["groups"][group]
            spec = GROUP_META[group]
            group_rows.append({
                "group": group,
                "shi": f"{spec[0]} ↗ + {spec[1]}",
                "next_shi": f"{spec[2]} ↗ + {spec[3]}",
                "duan": f"{spec[4]} ↘",
                "dbl": spec[5],
            })
        out.append({
            "index": index,
            "symbol": row["symbol"],
            "code": row["symbol"][2:] if row["symbol"][:2] in ("sh", "sz") else row["symbol"],
            "name": row["name"],
            "groups": groups,
            "group_rows": group_rows,
            "status": row["status"],
            "restated": "重述" in row["status"],
            "ttm": ttm_values,
            "g": [fin.get("g1"), fin.get("g2"), fin.get("g3")],
            "single": single_values,
            "g4": g4,
            "tags": fin.get("tags") or [],
        })
    return out


def build_html(records: List[Dict[str, Any]]) -> str:
    payload = json.dumps(records, ensure_ascii=False)
    rows = []
    for r in records:
        tech = "".join(
            f'<div class="tech-line"><span class="g-chip">{escape(g["group"])}</span>'
            f'<span class="ok">{escape(g["shi"])}</span>'
            f'<span class="ok">{escape(g["next_shi"])}</span>'
            f'<span class="down">{escape(g["duan"])}</span>'
            f'<span class="dbl">{escape(g["dbl"])}</span></div>'
            for g in r["group_rows"]
        )
        ttm_cells = "".join(f'<td class="num">{fmt_money(v)}</td>' for v in r["ttm"])
        g_cells = "".join(f'<td class="num growth">{fmt_pct(v)}</td>' for v in r["g"])
        single_cells = []
        for i, v in enumerate(r["single"]):
            cls = "num prior" if i < SINGLE_PRIOR else "num current"
            single_cells.append(f'<td class="{cls}">{fmt_money(v)}</td>')
        g4_cells = "".join(f'<td class="num growth">{fmt_pct(v)}</td>' for v in r["g4"])
        badge = (
            '<span class="badge ok-b">全期一致</span>'
            if not r["restated"] else
            '<span class="badge re-b">巨潮原值 / 东财重述</span>'
        )
        rows.append(f"""
<tr data-groups="{' '.join(r['groups'])}" data-name="{escape(r['symbol'] + ' ' + r['name'])}" data-restated="{'1' if r['restated'] else '0'}">
  <td class="stock"><div class="code">{escape(r['symbol'])}</div><div class="name">{escape(r['name'])}</div></td>
  <td class="tech">{tech}</td>
  {ttm_cells}{g_cells}{''.join(single_cells)}{g4_cells}
  <td class="status">{badge}<div class="tags">{escape('、'.join(r['tags']) or '')}</div></td>
</tr>""")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>财务与技术条件选股 · 36 只</title>
<style>
:root{{
  --ink:#102033; --sub:#63748a; --line:#dce5f0; --line2:#edf2f8;
  --bg:#f4f7fb; --card:#ffffff; --teal:#0f766e; --teal-soft:#e7f5f2;
  --blue:#1f4fd8; --blue-soft:#eaf0ff; --amber:#a15c07; --amber-soft:#fff6e5;
  --green:#16794a; --red:#b42335; --shadow:0 18px 45px rgba(18,42,74,.08);
}}
*{{box-sizing:border-box}}
body{{margin:0;background:linear-gradient(180deg,#eef4fb 0,#f7f9fd 300px,#f4f7fb 100%);color:var(--ink);
  font:14px/1.6 "Microsoft YaHei","PingFang SC","Noto Sans SC",system-ui,sans-serif;}}
.wrap{{max-width:1920px;margin:0 auto;padding:26px 30px 64px}}
.top{{display:flex;justify-content:space-between;align-items:flex-end;gap:24px;flex-wrap:wrap;margin-bottom:22px}}
.eyebrow{{font-size:12px;letter-spacing:2px;color:var(--teal);font-weight:700;margin-bottom:8px}}
h1{{font-size:34px;line-height:1.15;margin:0 0 8px;letter-spacing:.2px}}
h1 span{{color:var(--teal)}}
.sub{{color:var(--sub);font-size:14px}}
.hero-right{{display:flex;align-items:baseline;gap:8px;background:var(--card);border:1px solid var(--line);border-radius:18px;padding:14px 20px;box-shadow:var(--shadow)}}
.hero-right b{{font-size:48px;line-height:1;color:var(--teal)}}
.hero-right small{{color:var(--sub)}}
.kpis{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin:18px 0}}
.kpi{{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 16px;box-shadow:0 8px 24px rgba(18,42,74,.04)}}
.kpi .k{{color:var(--sub);font-size:12px;letter-spacing:.4px}}
.kpi .v{{font-size:26px;font-weight:800;line-height:1.25;margin-top:2px}}
.kpi .v small{{font-size:12px;color:var(--sub);font-weight:500}}
.toolbar{{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:18px 0 10px;padding:10px;background:var(--card);border:1px solid var(--line);border-radius:14px;box-shadow:0 8px 22px rgba(18,42,74,.04)}}
button{{cursor:pointer;border:1px solid var(--line);background:#fff;color:var(--ink);padding:7px 13px;border-radius:9px;font-size:13px}}
button.active{{background:var(--teal);border-color:var(--teal);color:#fff;box-shadow:0 5px 14px rgba(15,118,110,.22)}}
input{{margin-left:auto;min-width:260px;background:#f8fafd;border:1px solid var(--line);border-radius:9px;padding:8px 12px;color:var(--ink);outline:none}}
input:focus{{border-color:var(--teal)}}
.tablewrap{{background:var(--card);border:1px solid var(--line);border-radius:16px;overflow:auto;box-shadow:var(--shadow)}}
table{{width:100%;border-collapse:separate;border-spacing:0;min-width:2300px}}
thead th{{background:#0e2438;color:#eef6ff;font-size:12px;letter-spacing:.3px;padding:9px 8px;border-bottom:1px solid #24445e;text-align:center;white-space:nowrap}}
thead th.group{{background:#123c50;color:#bdebe3}}
thead th.sub{{background:#173f53;font-weight:500;color:#d9edf9}}
td{{border-bottom:1px solid var(--line2);padding:9px 8px;vertical-align:middle;background:#fff}}
tbody tr:nth-child(even) td{{background:#fbfdff}}
tbody tr:hover td{{background:#f2f8fa}}
td.stock{{min-width:150px;white-space:nowrap}}
td.stock .code{{font-size:11px;letter-spacing:.5px;color:var(--sub)}}
td.stock .name{{font-weight:800;font-size:15px;color:var(--ink)}}
td.tech{{min-width:330px;line-height:1.6}}
.tech-line{{display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin:2px 0}}
.g-chip{{display:inline-block;background:var(--teal-soft);color:var(--teal);border:1px solid #b9e3da;border-radius:7px;padding:1px 6px;font-size:11px;font-weight:800}}
.ok{{color:var(--green);font-weight:700}}
.down{{color:var(--red);font-weight:700}}
.dbl{{background:var(--blue-soft);color:var(--blue);border:1px solid #c8d7ff;border-radius:6px;padding:1px 6px;font-size:11px;font-weight:700}}
.num{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}
.growth{{color:var(--teal);font-weight:700}}
.prior{{color:#8a99aa}}
.current{{font-weight:700}}
.badge{{display:inline-block;border-radius:7px;padding:2px 7px;font-size:11px;font-weight:700;white-space:nowrap}}
.ok-b{{background:var(--teal-soft);color:var(--teal);border:1px solid #b9e3da}}
.re-b{{background:var(--amber-soft);color:var(--amber);border:1px solid #f0d39c}}
.tags{{font-size:11px;color:var(--amber);margin-top:3px}}
.foot{{display:grid;grid-template-columns:1.15fr .85fr;gap:14px;margin-top:16px}}
.panel{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px;box-shadow:0 8px 22px rgba(18,42,74,.04)}}
.panel h2{{font-size:16px;margin:0 0 8px}}
.panel p,.panel li{{color:var(--sub);font-size:12.5px}}
.legend{{display:flex;flex-wrap:wrap;gap:12px;color:var(--sub);font-size:12px;margin-top:8px}}
.note{{color:var(--sub);font-size:12px;margin:10px 0 0}}
@media(max-width:1100px){{.kpis{{grid-template-columns:repeat(2,1fr)}}.foot{{grid-template-columns:1fr}}}}
@media(max-width:640px){{.wrap{{padding:16px}}h1{{font-size:26px}}.kpis{{grid-template-columns:1fr}}input{{margin-left:0;width:100%}}}}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <div class="eyebrow">FINANCIAL + TECHNICAL SCREEN</div>
      <h1>财务与技术条件<span>选股</span></h1>
      <div class="sub">新增 JX 且条件 · 财务 CWTJ · 巨潮原文校验 · 技术截止 2026-11-27 · 财务截止 2026-09-30</div>
    </div>
    <div class="hero-right"><b id="total">36</b><small>只命中</small></div>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="k">财务候选</div><div class="v">345 <small>只</small></div></div>
    <div class="kpi"><div class="k">技术 + 财务命中</div><div class="v">36 <small>只</small></div></div>
    <div class="kpi"><div class="k">分组命中</div><div class="v" style="font-size:18px">第1组 5 · 第2组 21 · 第3组 10</div></div>
    <div class="kpi"><div class="k">财务校验</div><div class="v" style="font-size:18px">34 全期一致 · 2 重述</div></div>
  </div>

  <div class="toolbar">
    <button class="active" data-f="all">全部 <span id="c-all">36</span></button>
    <button data-f="第1组">第1组</button>
    <button data-f="第2组">第2组</button>
    <button data-f="第3组">第3组</button>
    <button data-f="重述">重述口径</button>
    <input id="q" placeholder="搜索代码 / 名称 / 组别">
  </div>

  <div class="tablewrap">
    <table>
      <thead>
        <tr>
          <th rowspan="2">股票</th>
          <th rowspan="2">技术条件 / 命中组</th>
          <th class="group" colspan="4">扣非 TTM（亿元）</th>
          <th class="group" colspan="3">TTM 环比</th>
          <th class="group" colspan="6">单季扣非（亿元）</th>
          <th class="group" colspan="3">单季同比</th>
          <th rowspan="2">校验</th>
        </tr>
        <tr>
          <th class="sub">2025FY</th><th class="sub">2026Q1</th><th class="sub">2026Q2</th><th class="sub">2026Q3</th>
          <th class="sub">g1</th><th class="sub">g2</th><th class="sub">g3</th>
          <th class="sub">2025Q1</th><th class="sub">2025Q2</th><th class="sub">2025Q3</th>
          <th class="sub">2026Q1</th><th class="sub">2026Q2</th><th class="sub">2026Q3</th>
          <th class="sub">g4_1</th><th class="sub">g4_2</th><th class="sub">g4_3</th>
        </tr>
      </thead>
      <tbody id="rows"></tbody>
    </table>
  </div>
  <div class="note">同一行里：TTM 四个值是“基期 + 连续三季”；g1/g2/g3 是 TTM 环比；单季六个值是“上年同期 + 本年三季”；g4 是单季同比。空白以 — 表示。</div>

  <div class="foot">
    <div class="panel">
      <h2>技术条件</h2>
      <div class="legend">
        <span><b>第1组：</b>64N↗ + JX_64N · 32N↗ + JX_32N · 16N↘ · DBL_4N</span>
        <span><b>第2组：</b>128N↗ + JX_128N · 64N↗ + JX_64N · 32N↘ · DBL_8N</span>
        <span><b>第3组：</b>256N↗ + JX_256N · 128N↗ + JX_128N · 64N↘ · DBL_16N</span>
      </div>
      <p>三组任一命中；同一组内六项必须全部成立。最小数据量 1,026 根 = 4×256 最长均线 1,024 + 2 根方向预热。</p>
    </div>
    <div class="panel">
      <h2>财务条件</h2>
      <p><b>CWTJ</b> = 扣非 TTM 环比 AND 单季扣非同比。负基数分母取 |前值|；前值=0 不可定义。</p>
      <p>来源：通达信专业财务（原值）+ 东财 DMSK + 巨潮原文 v2 逐格对账。189 格 0 解析错误；1 格上市前 N/A。</p>
      <p>不评分、不预测收益、不构成投资建议。</p>
    </div>
  </div>
</div>

<script>
const DATA = {payload};
const tbody = document.getElementById('rows');
function money(v) {{ return v === null || v === undefined ? '—' : Number(v).toFixed(2); }}
function pct(v) {{ return v === null || v === undefined ? '—' : Number(v).toFixed(1) + '%'; }}
function render(rows) {{
  tbody.innerHTML = rows.map(r => {{
    const tech = r.group_rows.map(g => `<div class="tech-line"><span class="g-chip">${{g.group}}</span><span class="ok">${{g.shi}}</span><span class="ok">${{g.next_shi}}</span><span class="down">${{g.duan}}</span><span class="dbl">${{g.dbl}}</span></div>`).join('');
    const ttm = r.ttm.map(v => `<td class="num">${{money(v)}}</td>`).join('');
    const g = r.g.map(v => `<td class="num growth">${{pct(v)}}</td>`).join('');
    const s = r.single.map((v,i) => `<td class="num ${{i<3?'prior':'current'}}">${{money(v)}}</td>`).join('');
    const y = r.g4.map(v => `<td class="num growth">${{pct(v)}}</td>`).join('');
    const badge = r.restated ? '<span class="badge re-b">巨潮原值 / 东财重述</span>' : '<span class="badge ok-b">全期一致</span>';
    return `<tr data-groups="${{r.groups.join(' ')}}" data-name="${{r.symbol}} ${{r.name}}" data-restated="${{r.restated?1:0}}">
      <td class="stock"><div class="code">${{r.symbol}}</div><div class="name">${{r.name}}</div></td>
      <td class="tech">${{tech}}</td>${{ttm}}${{g}}${{s}}${{y}}
      <td class="status">${{badge}}<div class="tags">${{(r.tags||[]).join('、')}}</div></td></tr>`;
  }}).join('');
}}
let filter = 'all';
function apply() {{
  const q = document.getElementById('q').value.trim().toLowerCase();
  const rows = DATA.filter(r => {{
    const okF = filter === 'all' || (filter === '重述' ? r.restated : r.groups.includes(filter));
    const okQ = !q || (r.symbol + ' ' + r.name + ' ' + r.groups.join(' ')).toLowerCase().includes(q);
    return okF && okQ;
  }});
  render(rows); document.getElementById('total').textContent = rows.length;
}}
document.querySelectorAll('button[data-f]').forEach(btn => btn.onclick = () => {{
  document.querySelectorAll('button[data-f]').forEach(b => b.classList.remove('active'));
  btn.classList.add('active'); filter = btn.dataset.f; apply();
}});
document.getElementById('q').oninput = apply;
document.getElementById('total').textContent = DATA.length;
apply();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    recs = build_records()
    (OUT / "selected_36_full.html").write_text(build_html(recs), encoding="utf-8")
    (OUT / "selected_36_full.json").write_text(json.dumps({"count": len(recs), "rows": recs}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("written", OUT / "selected_36_full.html", len(recs))
