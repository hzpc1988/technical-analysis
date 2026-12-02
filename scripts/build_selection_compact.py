#!/usr/bin/env python3
"""36 只选股 · 紧凑版 HTML：主表只看最近3季TTM/环比，单季/同比折叠。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/final_selection_20261201_plus"
DATA = OUT / "selected_36_full.json"


def m(v: Any) -> str:
    return "—" if v is None else f"{float(v):.2f}"


def p(v: Any) -> str:
    return "—" if v is None else f"{float(v):.1f}%"


def main() -> None:
    records: List[Dict[str, Any]] = json.loads(DATA.read_text(encoding="utf-8"))["rows"]
    payload = json.dumps(records, ensure_ascii=False)
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>选股 · 36 只 · 紧凑版</title>
<style>
:root{{--ink:#102033;--sub:#6b7a90;--line:#dce5f0;--bg:#f4f7fb;--card:#fff;--teal:#0f766e;--teal2:#e7f5f2;--blue:#1f4fd8;--blue2:#eaf0ff;--amber:#a15c07;--amber2:#fff6e5;--red:#b42335;--green:#16794a;--shadow:0 14px 34px rgba(18,42,74,.07)}}
*{{box-sizing:border-box}}
body{{margin:0;background:linear-gradient(180deg,#edf4fb,#f7f9fd 260px,#f4f7fb);color:var(--ink);font:14px/1.6 "Microsoft YaHei","PingFang SC",system-ui,sans-serif}}
.wrap{{max-width:1560px;margin:0 auto;padding:24px 28px 56px}}
.top{{display:flex;justify-content:space-between;align-items:flex-end;gap:20px;flex-wrap:wrap;margin-bottom:16px}}
.eyebrow{{font-size:12px;letter-spacing:2px;color:var(--teal);font-weight:800}}
h1{{font-size:32px;margin:4px 0 6px;line-height:1.2}} h1 span{{color:var(--teal)}}
.sub{{color:var(--sub);font-size:13px}}
.hero-right{{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:12px 18px;box-shadow:var(--shadow);display:flex;align-items:baseline;gap:8px}}
.hero-right b{{font-size:44px;color:var(--teal);line-height:1}} .hero-right small{{color:var(--sub)}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:14px 0}}
.kpi{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 14px;box-shadow:0 6px 18px rgba(18,42,74,.04)}}
.kpi .k{{color:var(--sub);font-size:12px}} .kpi .v{{font-size:23px;font-weight:800;line-height:1.3}} .kpi small{{font-size:12px;color:var(--sub)}}
.toolbar{{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:14px 0 10px;padding:9px;background:var(--card);border:1px solid var(--line);border-radius:13px;box-shadow:0 6px 18px rgba(18,42,74,.04)}}
button{{cursor:pointer;border:1px solid var(--line);background:#fff;color:var(--ink);padding:7px 12px;border-radius:8px;font-size:13px}}
button.active{{background:var(--teal);border-color:var(--teal);color:#fff}}
input{{margin-left:auto;min-width:240px;background:#f8fafd;border:1px solid var(--line);border-radius:8px;padding:8px 11px;outline:none}}
input:focus{{border-color:var(--teal)}}
.tablewrap{{background:var(--card);border:1px solid var(--line);border-radius:15px;overflow:auto;box-shadow:var(--shadow)}}
table{{width:100%;border-collapse:collapse;min-width:1320px}}
thead th{{background:#0e2438;color:#eef6ff;font-size:11.5px;letter-spacing:.2px;padding:8px 8px;border-bottom:1px solid #24445e;text-align:center;white-space:nowrap}}
thead th.group{{background:#123c50;color:#bdebe3}}
td{{border-bottom:1px solid #edf2f8;padding:8px 8px;vertical-align:middle;background:#fff}}
tbody tr:nth-child(4n+1) td{{background:#fbfdff}}
tbody tr:hover td{{background:#f4fafb}}
.stock{{min-width:145px;white-space:nowrap}} .stock .code{{font-size:11px;color:var(--sub);letter-spacing:.4px}} .stock .name{{font-weight:800;font-size:15px}}
.tech{{min-width:300px;line-height:1.5}} .tech-line{{display:flex;gap:5px;flex-wrap:wrap;align-items:center;margin:1px 0}}
.chip{{background:var(--teal2);color:var(--teal);border:1px solid #b9e3da;border-radius:6px;padding:1px 5px;font-size:10.5px;font-weight:800}}
.ok{{color:var(--green);font-weight:700}} .down{{color:var(--red);font-weight:700}}
.dbl{{background:var(--blue2);color:var(--blue);border:1px solid #c8d7ff;border-radius:5px;padding:1px 5px;font-size:10.5px;font-weight:700}}
.num{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}} .growth{{color:var(--teal);font-weight:700}}
.pass{{display:inline-block;background:var(--teal2);color:var(--teal);border:1px solid #b9e3da;border-radius:6px;padding:1px 6px;font-size:11px;font-weight:700;white-space:nowrap}}
.badge{{display:inline-block;border-radius:6px;padding:2px 6px;font-size:10.5px;font-weight:700;white-space:nowrap}}
.ok-b{{background:var(--teal2);color:var(--teal);border:1px solid #b9e3da}}
.re-b{{background:var(--amber2);color:var(--amber);border:1px solid #f0d39c}}
button.detail{{padding:3px 8px;font-size:11px;border-radius:6px;color:var(--blue);border-color:#c8d7ff;background:var(--blue2)}}
tr.detail-row td{{background:#f7fbfb;padding:0;border-bottom:1px solid var(--line)}}
.detail-box{{padding:14px 16px;display:grid;grid-template-columns:1.2fr 1.5fr 1fr;gap:14px}}
.detail-box h4{{font-size:12.5px;margin:0 0 6px;color:var(--ink)}}
.mini{{width:100%;border-collapse:collapse;min-width:0}} .mini th,.mini td{{padding:4px 6px;font-size:11.5px;border-bottom:1px solid #e4edf5;text-align:right}} .mini th:first-child,.mini td:first-child{{text-align:left;color:var(--sub)}} .mini th{{background:transparent;color:var(--sub);font-weight:600}}
.foot{{color:var(--sub);font-size:12px;margin-top:14px;line-height:1.8}}
@media(max-width:1100px){{.kpis{{grid-template-columns:repeat(2,1fr)}}.detail-box{{grid-template-columns:1fr}}}}
@media(max-width:640px){{.wrap{{padding:16px}}h1{{font-size:26px}}.kpis{{grid-template-columns:1fr}}input{{margin-left:0;width:100%}}}}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <div class="eyebrow">COMPACT FINANCIAL + TECHNICAL SCREEN</div>
      <h1>选股 · <span>36 只</span></h1>
      <div class="sub">主表只看最近三季 TTM / 环比；单季 / 同比点“明细”展开 · 技术截止 2026-11-27 · 财务截止 2026-09-30</div>
    </div>
    <div class="hero-right"><b id="total">36</b><small>只</small></div>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="k">财务候选</div><div class="v">345<small> 只</small></div></div>
    <div class="kpi"><div class="k">技术+财务</div><div class="v">36<small> 只</small></div></div>
    <div class="kpi"><div class="k">分组</div><div class="v" style="font-size:16px">第1组 5 · 第2组 21 · 第3组 10</div></div>
    <div class="kpi"><div class="k">财务校验</div><div class="v" style="font-size:16px">34 一致 · 2 重述</div></div>
  </div>

  <div class="toolbar">
    <button class="active" data-f="all">全部</button>
    <button data-f="第1组">第1组</button>
    <button data-f="第2组">第2组</button>
    <button data-f="第3组">第3组</button>
    <button data-f="重述">重述口径</button>
    <input id="q" placeholder="搜索代码 / 名称 / 组别">
  </div>

  <div class="tablewrap">
    <table>
      <thead><tr>
        <th rowspan="2">股票</th><th rowspan="2">技术条件 / 命中组</th>
        <th class="group" colspan="3">扣非 TTM（亿元）</th><th class="group" colspan="3">TTM 环比</th>
        <th rowspan="2">单季同比</th><th rowspan="2">校验</th><th rowspan="2">财务明细</th>
      </tr><tr>
        <th>2026Q1</th><th>2026Q2</th><th>2026Q3</th><th>g1</th><th>g2</th><th>g3</th>
      </tr></thead>
      <tbody id="rows"></tbody>
    </table>
  </div>
  <div class="foot">g1/g2/g3 为 TTM 环比；g3 的基期是 2025FY，展开明细可见。单季同比在明细里给出 2025Q1-Q3 与 2026Q1-Q3 及 g4_1..g4_3。数据来源：通达信本地财务 + 东财 DMSK + 巨潮原文 v2 对账。不评分、不预测收益、不构成投资建议。</div>
</div>

<script>
const DATA = {payload};
const rows = document.getElementById('rows');
const money = v => v === null || v === undefined ? '—' : Number(v).toFixed(2);
const pct = v => v === null || v === undefined ? '—' : Number(v).toFixed(1) + '%';
function mini(headers, values, cls='') {{
  return `<table class="mini"><tr>${{headers.map(h=>`<th>${{h}}</th>`).join('')}}</tr><tr>${{values.map((v,i)=>`<td class="${{i<3&&cls?'prior':''}}">${{money(v)}}</td>`).join('')}}</tr></table>`;
}}
function render(list) {{
  rows.innerHTML = list.map((r, idx) => {{
    const tech = r.group_rows.map(g => `<div class="tech-line"><span class="chip">${{g.group}}</span><span class="ok">${{g.shi}}</span><span class="ok">${{g.next_shi}}</span><span class="down">${{g.duan}}</span><span class="dbl">${{g.dbl}}</span></div>`).join('');
    const badge = r.restated ? '<span class="badge re-b">巨潮原值 / 东财重述</span>' : '<span class="badge ok-b">全期一致</span>';
    const ttm = [r.ttm[1],r.ttm[2],r.ttm[3]];
    const detail = `<tr class="detail-row" id="d-${{idx}}" style="display:none"><td colspan="11"><div class="detail-box">
      <div><h4>TTM 扣非（亿元）</h4><table class="mini"><tr><th>2025FY</th><th>2026Q1</th><th>2026Q2</th><th>2026Q3</th></tr><tr>${{r.ttm.map(v=>`<td>${{money(v)}}</td>`).join('')}}</tr></table>
      <h4 style="margin-top:10px">TTM 环比</h4><table class="mini"><tr><th>g1</th><th>g2</th><th>g3</th></tr><tr>${{r.g.map(v=>`<td>${{pct(v)}}</td>`).join('')}}</tr></table></div>
      <div><h4>单季扣非（亿元）</h4><table class="mini"><tr><th>2025Q1</th><th>2025Q2</th><th>2025Q3</th><th>2026Q1</th><th>2026Q2</th><th>2026Q3</th></tr><tr>${{r.single.map(v=>`<td>${{money(v)}}</td>`).join('')}}</tr></table>
      <h4 style="margin-top:10px">单季同比</h4><table class="mini"><tr><th>g4_1</th><th>g4_2</th><th>g4_3</th></tr><tr>${{r.g4.map(v=>`<td>${{pct(v)}}</td>`).join('')}}</tr></table></div>
      <div><h4>说明</h4><div class="foot" style="margin:0">单季明细用于核对 CWTJ 条件2；单季数据完整展示，不截断。g4 全为 >=10% 才通过。</div></div>
    </div></td></tr>`;
    return `<tr data-g="${{r.groups.join(' ')}}" data-n="${{r.symbol}} ${{r.name}}" data-re="${{r.restated?1:0}}">
      <td class="stock"><div class="code">${{r.symbol}}</div><div class="name">${{r.name}}</div></td>
      <td class="tech">${{tech}}</td>
      <td class="num">${{money(ttm[0])}}</td><td class="num">${{money(ttm[1])}}</td><td class="num">${{money(ttm[2])}}</td>
      <td class="num growth">${{pct(r.g[0])}}</td><td class="num growth">${{pct(r.g[1])}}</td><td class="num growth">${{pct(r.g[2])}}</td>
      <td><span class="pass">✅ 3/3</span></td><td>${{badge}}</td>
      <td><button class="detail" onclick="toggle(${{idx}})">明细</button></td>
    </tr>${{detail}}`;
  }}).join('');
}}
function toggle(i) {{
  const row = document.getElementById('d-' + i);
  row.style.display = row.style.display === 'none' ? '' : 'none';
}}
let filter = 'all';
function apply() {{
  const q = document.getElementById('q').value.trim().toLowerCase();
  const list = DATA.filter(r => {{
    const okF = filter === 'all' || (filter === '重述' ? r.restated : r.groups.includes(filter));
    const okQ = !q || (r.symbol + ' ' + r.name + ' ' + r.groups.join(' ')).toLowerCase().includes(q);
    return okF && okQ;
  }});
  render(list); document.getElementById('total').textContent = list.length;
}}
document.querySelectorAll('button[data-f]').forEach(b => b.onclick = () => {{
  document.querySelectorAll('button[data-f]').forEach(x=>x.classList.remove('active')); b.classList.add('active'); filter=b.dataset.f; apply();
}});
document.getElementById('q').oninput = apply;
apply();
</script>
</body>
</html>
"""
    (OUT / "selected_36_compact.html").write_text(html, encoding="utf-8")
    print("written", OUT / "selected_36_compact.html")


if __name__ == "__main__":
    main()
