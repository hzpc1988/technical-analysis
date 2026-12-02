#!/usr/bin/env python3
"""生成 36 只选股的 HTML 仪表盘与 Excel 工作簿（美化交付版）。"""
from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import Any, Dict, List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
SEL = ROOT / "reports/final_selection_20261201_plus/selected_36.json"
CAND = ROOT / "reports/fin_screen_all/financial_candidates.json"
OUT = ROOT / "reports/final_selection_20261201_plus"

GROUP_SPEC = {
    "第1组": ("64N", "JX_64N", "32N", "JX_32N", "16N", "DBL_4N"),
    "第2组": ("128N", "JX_128N", "64N", "JX_64N", "32N", "DBL_8N"),
    "第3组": ("256N", "JX_256N", "128N", "JX_128N", "64N", "DBL_16N"),
}


def build_records() -> List[Dict[str, Any]]:
    selected = json.loads(SEL.read_text(encoding="utf-8"))["rows"]
    candidates = {
        row["symbol"]: row
        for row in json.loads(CAND.read_text(encoding="utf-8"))["candidates"]
    }
    records = []
    for index, row in enumerate(selected, 1):
        fin = candidates.get(row["symbol"], {})
        groups = row["groups"].split("、")
        group_rows = []
        for group in groups:
            spec = GROUP_SPEC[group]
            item = row["condition"]["groups"][group]
            group_rows.append({
                "group": group,
                "shi": f"{spec[0]} 向上 + {spec[1]}",
                "next_shi": f"{spec[2]} 向上 + {spec[3]}",
                "duan": f"{spec[4]} 向下",
                "dbl": f"{spec[5]} 当根成立",
                "shi_up": bool(item.get("shi_up")),
                "duan_down": bool(item.get("duan_down")),
                "jx_high": bool(item.get("jx_high")),
                "low_up": bool(item.get("low_up")),
                "jx_low": bool(item.get("jx_low")),
                "dbl_active": bool(item.get("dbL_active")),
            })
        g4 = list(fin.get("g4") or [None, None, None])
        ttm = list(fin.get("ttm") or [None])
        single = list(fin.get("single") or [None])
        records.append({
            "index": index,
            "symbol": row["symbol"],
            "name": row["name"],
            "groups": groups,
            "group_text": row["groups"],
            "group_rows": group_rows,
            "status": row["status"],
            "badge": "一致" if row["status"].startswith("TDX") else "重述",
            "ttm": None if ttm[0] is None else round(float(ttm[0]) / 1e4, 2),
            "single": None if single[0] is None else round(float(single[0]) / 1e8, 2),
            "g1": None if fin.get("g1") is None else round(float(fin["g1"]), 1),
            "g2": None if fin.get("g2") is None else round(float(fin["g2"]), 1),
            "g3": None if fin.get("g3") is None else round(float(fin["g3"]), 1),
            "g4": [None if x is None else round(float(x), 1) for x in g4],
            "tags": fin.get("tags") or [],
        })
    return records


def build_html(records: List[Dict[str, Any]]) -> str:
    payload = json.dumps(records, ensure_ascii=False)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>财务与技术条件选股 · 36 只</title>
<style>
:root{{
  --bg:#0b1020; --panel:#121a2f; --panel2:#17213b; --line:#253352;
  --text:#e8eefc; --muted:#9fb0cf; --green:#37d67a; --red:#ff6b81;
  --gold:#f5c451; --blue:#5aa9ff; --violet:#9d8cff;
}}
*{{box-sizing:border-box}}
body{{
  margin:0; background:
    radial-gradient(1200px 600px at 10% -10%, #1a2a52 0%, transparent 60%),
    radial-gradient(900px 500px at 100% 0%, #2b1a4a 0%, transparent 55%),
    var(--bg);
  color:var(--text); font:14px/1.65 "Microsoft YaHei","PingFang SC",system-ui,sans-serif;
}}
.wrap{{max-width:1680px;margin:0 auto;padding:28px 28px 60px}}
.hero{{display:flex;justify-content:space-between;gap:24px;align-items:flex-end;flex-wrap:wrap;margin-bottom:22px}}
h1{{font-size:34px;line-height:1.2;margin:0 0 8px;letter-spacing:.5px}}
.grad{{background:linear-gradient(90deg,#fff 0%,#9cc8ff 45%,#c7b9ff 100%);-webkit-background-clip:text;background-clip:text;color:transparent}}
.sub{{color:var(--muted);font-size:14px}}
.pill{{display:inline-block;padding:4px 10px;border:1px solid var(--line);border-radius:999px;color:var(--muted);margin-right:8px;font-size:12px;background:#0f1730}}
.cards{{display:grid;grid-template-columns:repeat(4,minmax(180px,1fr));gap:14px;margin:18px 0}}
.card{{background:linear-gradient(180deg,var(--panel2),var(--panel));border:1px solid var(--line);border-radius:18px;padding:16px 18px;position:relative;overflow:hidden}}
.card:after{{content:"";position:absolute;inset:auto -30% -70% auto;width:160px;height:160px;border-radius:50%;background:radial-gradient(circle,#5aa9ff33,transparent 70%)}}
.card .k{{color:var(--muted);font-size:12px;letter-spacing:.5px}}
.card .v{{font-size:30px;font-weight:800;margin-top:2px}}
.card .v small{{font-size:13px;color:var(--muted);font-weight:500}}
.toolbar{{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:22px 0 12px}}
button{{cursor:pointer;border:1px solid var(--line);background:#0f1730;color:var(--text);padding:8px 13px;border-radius:10px}}
button.active{{background:linear-gradient(90deg,#2b5cff,#7a4dff);border-color:transparent;box-shadow:0 5px 20px #344dff44}}
input{{background:#0f1730;border:1px solid var(--line);color:var(--text);border-radius:10px;padding:8px 12px;min-width:220px;outline:none}}
.tablewrap{{background:var(--panel);border:1px solid var(--line);border-radius:16px;overflow:auto;box-shadow:0 20px 60px #0004}}
table{{width:100%;border-collapse:collapse;min-width:1500px}}
thead th{{position:sticky;top:0;background:#101a33;color:#cfe0ff;text-align:left;font-size:12px;letter-spacing:.5px;padding:12px 10px;border-bottom:1px solid var(--line);z-index:2}}
td{{padding:11px 10px;border-bottom:1px solid #1a2743;vertical-align:top}}
tbody tr:hover{{background:#152241}}
.num{{text-align:right;font-variant-numeric:tabular-nums}}
.chip{{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;margin:1px 4px 1px 0;border:1px solid}}
.chip.g{{color:var(--green);border-color:#2f7d53;background:#0f2a1d}}
.chip.b{{color:var(--blue);border-color:#2b5580;background:#0d1d33}}
.chip.v{{color:#c9c1ff;border-color:#51448c;background:#181432}}
.badge{{display:inline-block;padding:2px 8px;border-radius:8px;font-size:12px;border:1px solid}}
.badge.ok{{color:var(--green);border-color:#2f7d53;background:#0f2a1d}}
.badge.re{{color:var(--gold);border-color:#7a622a;background:#2a2310}}
.up{{color:var(--green)}} .down{{color:var(--red)}} .muted{{color:var(--muted)}}
.tech{{font-size:12px;color:#cfe0ff;line-height:1.7}}
.tech b{{color:#fff}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:18px}}
.panel{{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:16px 18px}}
h2{{font-size:19px;margin:0 0 10px}} h3{{font-size:14px;color:#d8e5ff;margin:0 0 8px}}
.legend{{display:flex;gap:14px;flex-wrap:wrap;color:var(--muted);font-size:12px}}
.foot{{color:var(--muted);font-size:12px;margin-top:18px;line-height:1.8}}
@media(max-width:1100px){{.cards{{grid-template-columns:repeat(2,1fr)}}.grid2{{grid-template-columns:1fr}}}}
@media(max-width:640px){{.wrap{{padding:16px}}.cards{{grid-template-columns:1fr}}h1{{font-size:26px}}}}
@media print{{body{{background:#fff;color:#111}}.tablewrap,.card,.panel{{box-shadow:none;background:#fff;border-color:#ccc}}thead th{{background:#eee;color:#111}}td{{border-color:#ddd}}button,input,.toolbar{{display:none}}}}
</style>
</head>
<body>
<div class="wrap">
  <div class="hero">
    <div>
      <h1 class="grad">财务与技术条件选股</h1>
      <div class="sub">新增 JX 且条件 · 财务 CWTJ · 巨潮原文校验</div>
      <div style="margin-top:10px"><span class="pill">技术截止 2026-11-27</span><span class="pill">财务截止 2026-09-30</span><span class="pill">不构成投资建议</span></div>
    </div>
    <div style="text-align:right"><div style="font-size:12px;color:var(--muted)">最终命中</div><div style="font-size:56px;font-weight:900;line-height:1" id="total">—</div><div style="color:var(--muted)">只</div></div>
  </div>

  <div class="cards">
    <div class="card"><div class="k">财务候选</div><div class="v">345<small> 只</small></div></div>
    <div class="card"><div class="k">技术 + 财务命中</div><div class="v"><span id="hitCount">—</span><small> 只</small></div></div>
    <div class="card"><div class="k">第2组</div><div class="v" id="g2">—<small> 只</small></div></div>
    <div class="card"><div class="k">财务校验</div><div class="v" style="font-size:20px">34 一致 · 2 重述</div></div>
  </div>

  <div class="toolbar">
    <button class="active" data-filter="all">全部</button>
    <button data-filter="第1组">第1组</button>
    <button data-filter="第2组">第2组</button>
    <button data-filter="第3组">第3组</button>
    <button data-filter="重述">重述口径</button>
    <input id="q" placeholder="搜索代码 / 名称 / 组">
  </div>

  <div class="tablewrap">
    <table>
      <thead><tr>
        <th>#</th><th>代码</th><th>名称</th><th>命中组</th><th>技术条件（逐组）</th>
        <th class="num">TTM(亿)</th><th class="num">单季(亿)</th><th class="num">g1</th><th class="num">g2</th><th class="num">g3</th><th class="num">g4_1</th><th class="num">g4_2</th><th class="num">g4_3</th><th>校验</th>
      </tr></thead>
      <tbody id="rows"></tbody>
    </table>
  </div>

  <div class="grid2">
    <div class="panel">
      <h2>技术条件</h2>
      <table style="min-width:0"><thead><tr><th>组</th><th>势/线</th><th>次势/线</th><th>段</th><th>背离</th></tr></thead><tbody>
        <tr><td>第1组</td><td>64N↗ + JX_64N</td><td>32N↗ + JX_32N</td><td class="down">16N↘</td><td>DBL_4N</td></tr>
        <tr><td>第2组</td><td>128N↗ + JX_128N</td><td>64N↗ + JX_64N</td><td class="down">32N↘</td><td>DBL_8N</td></tr>
        <tr><td>第3组</td><td>256N↗ + JX_256N</td><td>128N↗ + JX_128N</td><td class="down">64N↘</td><td>DBL_16N</td></tr>
      </tbody></table>
      <div class="legend" style="margin-top:10px"><span>↗ 向上</span><span>↘ 向下</span><span>JX = 均线多头</span><span>DBL = 底背离当根</span></div>
    </div>
    <div class="panel">
      <h2>财务口径</h2>
      <div class="tech">
        <b>CWTJ</b> = 扣非TTM环比 AND 单季扣非同比<br>
        g1/g2/g3：TTM 环比；g4_1..3：单季同比<br>
        负基数：分母取 |前值|；前值=0 不可定义<br>
        巨潮：189格逐格对账，0解析错误；1格上市前N/A<br>
        东财重述差异：巨潮原值支持 TDX，重述值支持东财
      </div>
    </div>
  </div>

  <div class="foot">
    数据来源：通达信本地日线/专业财务、东财 DMSK、巨潮公告原文（v2 解析）。<br>
    技术条件为日线当根快照，下一交易日需重新计算；财务条件成立不等于未来收益。<br>
    本页面只做筛选与展示，不评分、不预测收益、不构成投资建议。
  </div>
</div>

<script>
const DATA = {payload};
const tbody = document.getElementById('rows');
const fmt = v => v === null || v === undefined ? '—' : Number(v).toFixed(1) + '%';
const money = v => v === null || v === undefined ? '—' : Number(v).toFixed(2);
function render(list) {{
  tbody.innerHTML = list.map(r => {{
    const tech = r.group_rows.map(g => `<div class="tech"><b>${{g.group}}</b>：<span class="up">${{g.shi}}</span> · <span class="up">${{g.next_shi}}</span> · <span class="down">${{g.duan}}</span> · <span class="chip b">${{g.dbl}}</span></div>`).join('');
    const groups = r.groups.map(g => `<span class="chip v">${{g}}</span>`).join('');
    const badge = r.badge === '一致' ? `<span class="badge ok">✅ 全期一致</span>` : `<span class="badge re">🟦 巨潮原值 / 东财重述</span>`;
    return `<tr data-groups="${{r.groups.join(' ')}}" data-status="${{r.badge}}" data-name="${{r.symbol}} ${{r.name}}">
      <td class="muted">${{r.index}}</td><td><b>${{r.symbol}}</b></td><td><b>${{r.name}}</b></td><td>${{groups}}</td>
      <td>${{tech}}</td>
      <td class="num">${{money(r.ttm)}}</td><td class="num">${{money(r.single)}}</td>
      <td class="num up">${{fmt(r.g1)}}</td><td class="num up">${{fmt(r.g2)}}</td><td class="num up">${{fmt(r.g3)}}</td>
      <td class="num up">${{fmt(r.g4[0])}}</td><td class="num up">${{fmt(r.g4[1])}}</td><td class="num up">${{fmt(r.g4[2])}}</td>
      <td>${{badge}}</td></tr>`;
  }}).join('');
}}
let filter = 'all';
function apply() {{
  const q = document.getElementById('q').value.trim().toLowerCase();
  const list = DATA.filter(r => {{
    const okGroup = filter === 'all' || (filter === '重述' ? r.badge === '重述' : r.groups.includes(filter));
    const okQ = !q || (r.symbol + ' ' + r.name + ' ' + r.groups.join(' ')).toLowerCase().includes(q);
    return okGroup && okQ;
  }});
  render(list);
  document.getElementById('total').textContent = list.length;
}}
document.querySelectorAll('button[data-filter]').forEach(btn => btn.onclick = () => {{
  document.querySelectorAll('button[data-filter]').forEach(b => b.classList.remove('active'));
  btn.classList.add('active'); filter = btn.dataset.filter; apply();
}});
document.getElementById('q').oninput = apply;
document.getElementById('hitCount').textContent = DATA.length;
document.getElementById('total').textContent = DATA.length;
document.getElementById('g2').innerHTML = DATA.filter(r => r.groups.includes('第2组')).length + '<small> 只</small>';
apply();
</script>
</body>
</html>
"""


def build_xlsx(records: List[Dict[str, Any]]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "选股总表"
    headers = ["#", "代码", "名称", "命中组", "势/线", "次势/线", "段", "背离", "TTM(亿)", "单季(亿)", "g1", "g2", "g3", "g4_1", "g4_2", "g4_3", "财务校验"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="12203A")
    head_font = Font(color="FFFFFF", bold=True, name="Microsoft YaHei")
    line = Side(style="thin", color="2A3A5E")
    border = Border(bottom=line)
    for cell in ws[1]:
        cell.fill = head_fill; cell.font = head_font; cell.alignment = Alignment(horizontal="center", vertical="center")
    for r in records:
        tech = r["group_rows"][0]
        for extra in r["group_rows"][1:]:
            pass
        ws.append([
            r["index"], r["symbol"], r["name"], r["group_text"],
            tech["shi"], tech["next_shi"], tech["duan"], tech["dbl"],
            r["ttm"], r["single"], r["g1"], r["g2"], r["g3"],
            r["g4"][0], r["g4"][1], r["g4"][2],
            "全期一致" if r["badge"] == "一致" else "巨潮原值 / 东财重述",
        ])
    widths = [6, 12, 14, 16, 26, 26, 12, 14, 10, 10, 9, 9, 9, 9, 9, 9, 22]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.border = border
        if row[16].value and "重述" in str(row[16].value):
            for cell in row:
                cell.fill = PatternFill("solid", fgColor="332A12")
                cell.font = Font(color="FFFFFF")

    fin = wb.create_sheet("财务明细")
    headers2 = ["#", "代码", "名称", "TTM(亿)", "单季(亿)", "g1(%)", "g2(%)", "g3(%)", "g4_1(%)", "g4_2(%)", "g4_3(%)", "标签"]
    fin.append(headers2)
    for cell in fin[1]:
        cell.fill = head_fill; cell.font = head_font; cell.alignment = Alignment(horizontal="center")
    for r in records:
        fin.append([r["index"], r["symbol"], r["name"], r["ttm"], r["single"], r["g1"], r["g2"], r["g3"], r["g4"][0], r["g4"][1], r["g4"][2], "、".join(r["tags"]) or "—"])
    for i, w in enumerate([6, 12, 14, 10, 10, 9, 9, 9, 9, 9, 9, 14], 1):
        fin.column_dimensions[get_column_letter(i)].width = w
    fin.freeze_panes = "A2"; fin.auto_filter.ref = fin.dimensions
    for row in fin.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top"); cell.border = border

    info = wb.create_sheet("口径说明")
    lines = [
        ["项目", "内容"],
        ["技术数据", "通达信本地日线 + gbbq 前复权；截止 2026-11-27"],
        ["财务条件", "CWTJ = 扣非TTM环比 AND 单季扣非同比"],
        ["技术条件", "三组任一；每组含势/线、次势/线、段、背离，共6项"],
        ["最小数据量", "1026 根 = 4×256 最长均线 1024 + 2 根方向预热"],
        ["财务主源", "通达信专业财务包（原值口径）"],
        ["财务校验", "东财 DMSK；差异走巨潮原文；34只一致、2只重述口径"],
        ["巨潮对账", "189格：0解析错误；1格上市前N/A；32格重述"],
        ["风险", "不预测收益、不构成投资建议"],
    ]
    for row in lines:
        info.append(row)
    info.column_dimensions["A"].width = 16; info.column_dimensions["B"].width = 100
    for cell in info[1]:
        cell.fill = head_fill; cell.font = head_font
    for row in info.iter_rows(min_row=1):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    out = OUT / "selected_36.xlsx"
    wb.save(out)
    print("written", out)


if __name__ == "__main__":
    records = build_records()
    (OUT / "selected_36.html").write_text(build_html(records), encoding="utf-8")
    build_xlsx(records)
    print("html + xlsx done", len(records))
