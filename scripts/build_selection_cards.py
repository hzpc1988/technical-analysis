#!/usr/bin/env python3
"""基础财务条件与技术条件选股 · 现代单文件卡片页。"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/realtime"
DATA = OUT / "current_full.json"


def _as_of_text(value: str) -> str:
    value = str(value or "")
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if len(value) == 8 else value


def _median(values: List[float]) -> float | None:
    return statistics.median(values) if values else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(DATA))
    ap.add_argument("--out-dir", default=str(OUT))
    args = ap.parse_args()
    raw = json.loads(Path(args.data).read_text(encoding="utf-8"))
    rows: List[Dict[str, Any]] = raw["rows"]
    count = len(rows)
    as_of_text = _as_of_text(raw.get("as_of") or "")
    group_order = list(raw.get("group_order") or ("第1组", "第2组", "第3组", "新第1组", "新第2组", "新第3组"))
    labels = raw.get("group_labels") or {}

    def short(g: str) -> str:
        return str((labels.get(g) or {}).get("short") or g)

    counts = {g: sum(g in r.get("groups", []) for r in rows) for g in group_order}
    latest_growth = [float(r["g"][0]) for r in rows if r.get("g") and r["g"][0] is not None]
    latest_single = [float(r["g4"][0]) for r in rows if r.get("g4") and r["g4"][0] is not None]
    med_growth = _median(latest_growth)
    med_single = _median(latest_single)
    restated = sum(1 for r in rows if r.get("restated"))

    def fmt(v: float | None, digits: int = 1) -> str:
        return "—" if v is None else f"{v:.{digits}f}%"

    buttons = [
        '<button class="pill active" data-f="all" type="button">全部 <span>%d</span></button>' % count
    ]
    for g in group_order:
        buttons.append(
            '<button class="pill" data-f="%s" type="button">%s <span>%d</span></button>'
            % (g, short(g), counts[g])
        )
    buttons_html = "\n        ".join(buttons)
    bars_html = "\n        ".join(
        '<div class="bar-row"><span>%s</span><div class="bar"><i style="width:%d%%"></i></div><b>%d</b></div>'
        % (short(g), int(counts[g] / max(count, 1) * 100), counts[g])
        for g in group_order
    )

    template = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>选股结果 · __COUNT__ 只 · __ASOF__</title>
<style>
:root{
  --ink:#122033; --ink-2:#34445b; --muted:#718198; --line:#e3eaf3;
  --bg:#f4f7fb; --card:#fff; --brand:#14635b; --brand-2:#1f8a7a;
  --brand-soft:#e9f7f3; --blue:#3157d5; --blue-soft:#eef2ff;
  --amber:#a2610a; --amber-soft:#fff7e8; --red:#b42335;
  --shadow:0 2px 6px rgba(18,32,51,.04),0 14px 34px rgba(18,32,51,.07);
  --shadow-hover:0 4px 10px rgba(18,32,51,.06),0 22px 48px rgba(18,32,51,.12);
}
*{box-sizing:border-box}
html,body{overflow-x:hidden}
body{
  margin:0; color:var(--ink);
  background:
    radial-gradient(900px 420px at 8% -10%, #dff5ef 0%, transparent 60%),
    radial-gradient(900px 420px at 100% 0%, #e8edff 0%, transparent 58%),
    var(--bg);
  font:14px/1.55 "Microsoft YaHei","PingFang SC","Noto Sans SC",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased;
}
.wrap{max-width:1480px;margin:0 auto;padding:28px 28px 56px}
.hero{
  display:grid;grid-template-columns:minmax(0,1.4fr) minmax(300px,.6fr);gap:20px;
  padding:28px 30px;border:1px solid #d8e6e2;border-radius:22px;
  background:linear-gradient(120deg,#0d5b53 0%,#12766a 56%,#1a8d7b 100%);
  color:#f7fffd;box-shadow:0 24px 60px rgba(13,91,83,.22);position:relative;overflow:hidden;
}
.hero:after{content:"";position:absolute;right:-120px;top:-180px;width:420px;height:420px;border-radius:50%;
  background:radial-gradient(circle,rgba(255,255,255,.18),transparent 68%)}
.eyebrow{font-size:11px;letter-spacing:.18em;text-transform:uppercase;color:#bde7df;font-weight:700}
h1{font-size:38px;line-height:1.12;letter-spacing:-.5px;margin:10px 0 8px;font-weight:900}
.sub{color:#d7f1eb;font-size:13.5px;max-width:680px}
.hero-meta{display:flex;gap:20px;flex-wrap:wrap;margin-top:18px;font-size:12px;color:#c8ebe4}
.hero-meta b{display:block;color:#fff;font-size:16px;font-variant-numeric:tabular-nums;margin-top:2px}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;align-self:end}
.kpi{background:rgba(255,255,255,.11);border:1px solid rgba(255,255,255,.18);border-radius:14px;padding:12px 13px}
.kpi span{font-size:11px;color:#c9eae4;display:block}
.kpi b{font-size:24px;line-height:1.2;display:block;font-variant-numeric:tabular-nums;margin-top:3px}
.kpi small{font-size:10.5px;color:#b5ddd5}
.stats{display:grid;grid-template-columns:1.1fr .9fr;gap:16px;margin:16px 0}
.panel{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:16px 18px;box-shadow:var(--shadow)}
.panel h2{font-size:13px;letter-spacing:.02em;margin:0 0 12px;color:var(--ink-2);display:flex;justify-content:space-between;align-items:center}
.panel h2 small{font-weight:500;color:var(--muted);font-size:11px}
.bar-row{display:grid;grid-template-columns:128px 1fr 28px;align-items:center;gap:10px;margin:7px 0;font-size:11.5px;color:var(--ink-2)}
.bar{height:8px;background:#edf2f7;border-radius:99px;overflow:hidden}
.bar i{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,#16796d,#45b8a3)}
.bar-row b{text-align:right;font-variant-numeric:tabular-nums;color:var(--ink)}
.note-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;font-size:11.5px;color:var(--muted)}
.note-grid div{background:#f8fafc;border:1px solid #edf2f7;border-radius:10px;padding:9px 10px}
.note-grid b{display:block;color:var(--ink);font-size:15px;margin-top:3px;font-variant-numeric:tabular-nums}
.toolbar{
  position:sticky;top:10px;z-index:30;display:flex;gap:8px;align-items:center;flex-wrap:wrap;
  margin:0 0 14px;padding:10px;background:rgba(255,255,255,.92);
  border:1px solid var(--line);border-radius:16px;box-shadow:var(--shadow);backdrop-filter:blur(14px)
}
.pill{border:1px solid #dbe5ef;background:#fff;color:var(--ink-2);border-radius:999px;padding:7px 11px;font-size:12px;cursor:pointer;transition:.16s ease}
.pill span{color:var(--muted);margin-left:3px;font-variant-numeric:tabular-nums}
.pill:hover{border-color:#a9cfc7;background:#fbfffe;transform:translateY(-1px)}
.pill.active{background:#0f6b61;border-color:#0f6b61;color:#fff;box-shadow:0 7px 18px rgba(15,107,97,.22)}
.pill.active span{color:#c9eee7}
.spacer{flex:1}
input,select{background:#f8fbfd;border:1px solid #dbe5ef;border-radius:10px;padding:8px 11px;outline:none;font-size:12px;color:var(--ink)}
input{min-width:215px}
input:focus,select:focus{border-color:#1f8a7a;box-shadow:0 0 0 3px rgba(31,138,122,.12)}
.count{font-size:11.5px;color:var(--muted);white-space:nowrap}
.count b{color:var(--ink)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,350px),1fr));gap:14px}
.card{
  background:var(--card);border:1px solid var(--line);border-radius:18px;padding:16px 16px 13px;
  box-shadow:var(--shadow);position:relative;overflow:hidden;transition:.18s ease;
  border-top:3px solid var(--accent,#14635b)
}
.card:hover{box-shadow:var(--shadow-hover);transform:translateY(-3px)}
.card.g1{--accent:#14635b;--soft:#e9f7f3}
.card.g2{--accent:#3157d5;--soft:#eef2ff}
.card.g3{--accent:#7c3aed;--soft:#f4efff}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
.identity{display:flex;gap:9px;align-items:center;min-width:0}
.rank{width:32px;height:32px;border-radius:10px;background:var(--soft);color:var(--accent);display:grid;place-items:center;font-size:11px;font-weight:900;font-variant-numeric:tabular-nums;flex:none}
.name{font-size:18px;font-weight:900;line-height:1.2;letter-spacing:-.2px;overflow-wrap:anywhere}
.code{font-size:11px;color:var(--muted);letter-spacing:.06em;font-weight:600;margin-top:2px}
.badges{display:flex;gap:5px;flex-wrap:wrap;justify-content:flex-end}
.badge{display:inline-block;border-radius:999px;padding:3px 8px;font-size:10.5px;font-weight:800;white-space:nowrap}
.b-group{background:var(--soft);color:var(--accent);border:1px solid #d9e6e2}
.b-restated{background:var(--amber-soft);color:var(--amber);border:1px solid #f1dbae}
.tech{margin:12px 0 0;display:flex;flex-direction:column;gap:6px}
.tech-row{background:#f8fbfc;border:1px solid #eaf0f6;border-radius:11px;padding:8px 9px}
.tech-head{display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin-bottom:3px}
.chip{background:var(--soft);color:var(--accent);border:1px solid #d9e6e2;border-radius:6px;padding:1px 6px;font-size:10.5px;font-weight:800;cursor:help}
.tech-text{font-size:10.8px;line-height:1.5;color:#355468;font-weight:650;overflow-wrap:anywhere}
.section-label{margin:13px 0 6px;padding-top:10px;border-top:1px dashed #e3ebf3;display:flex;justify-content:space-between;align-items:center;font-size:10.5px;color:var(--muted);font-weight:700;letter-spacing:.02em}
.fin{display:grid;grid-template-columns:repeat(3,1fr);gap:7px}
.cell{background:#f8fbfd;border:1px solid #e8eff6;border-radius:10px;padding:7px 8px;min-width:0}
.cell .lab{font-size:10px;color:var(--muted);line-height:1.2}
.cell .val{font-size:16px;font-weight:900;font-variant-numeric:tabular-nums;line-height:1.3;margin-top:2px;white-space:nowrap}
.cell .trend{font-size:10.5px;font-weight:800;color:var(--brand);font-variant-numeric:tabular-nums;margin-top:1px}
.cell .trend.neg{color:var(--red)}
.bottom{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-top:9px;min-height:22px}
.tag{font-size:10.5px;color:var(--amber)}
.tag:empty{display:none}
button.detail{border:1px solid #d3e0ee;background:var(--blue-soft);color:var(--blue);border-radius:7px;padding:3px 8px;font-size:10.5px;cursor:pointer}
button.detail:hover{background:#e3eaff}
.more{display:none;margin-top:9px;padding-top:8px;border-top:1px dashed #e3ebf3}
.more.open{display:block}
.more h4{font-size:10.5px;color:var(--muted);margin:7px 0 4px;font-weight:700}
.mini{width:100%;border-collapse:collapse;table-layout:fixed}
.mini th,.mini td{padding:3px 4px;font-size:10px;border-bottom:1px solid #eef3f8;text-align:right;word-break:break-word}
.mini th:first-child,.mini td:first-child{text-align:left;color:var(--muted)}
.mini th{font-weight:600;color:var(--muted)}
.empty{grid-column:1/-1;background:#fff;border:1px dashed var(--line);border-radius:18px;padding:44px 20px;text-align:center;color:var(--muted)}
.foot{color:var(--muted);font-size:11px;margin-top:18px;line-height:1.6;display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}
@media(max-width:980px){.hero{grid-template-columns:1fr}.kpis{grid-template-columns:repeat(3,1fr)}.stats{grid-template-columns:1fr}}
@media(max-width:640px){.wrap{padding:14px}.hero{padding:20px}h1{font-size:29px}input{min-width:0;width:100%}.toolbar{align-items:stretch}.spacer{display:none}.fin{grid-template-columns:repeat(3,1fr)}.cell .val{font-size:14px}}
@media print{body{background:#fff}.toolbar{display:none}.card{break-inside:avoid;box-shadow:none}.hero{box-shadow:none}}
</style>
</head>
<body>
<div class="wrap">
  <header class="hero">
    <div>
      <div class="eyebrow">A-Share Screening · Technical + Financial</div>
      <h1>基础财务条件与技术条件选股</h1>
      <div class="sub">财务 CWTJ 先筛，技术结构二次确认；全部结果可回溯到原始行情与财务证据。</div>
      <div class="hero-meta">
        <div>技术截止<b>__ASOF__</b></div>
        <div>财务截止<b>2026-09-30</b></div>
        <div>命中<b>__COUNT__ 只</b></div>
      </div>
    </div>
    <div class="kpis">
      <div class="kpi"><span>TTM 环比中位数</span><b>__MEDG__</b><small>最新季度</small></div>
      <div class="kpi"><span>单季同比中位数</span><b>__MEDS__</b><small>最新季度</small></div>
      <div class="kpi"><span>财务重述标记</span><b>__REST__</b><small>只</small></div>
    </div>
  </header>

  <section class="stats">
    <div class="panel">
      <h2>命中结构 <small>组别可多选筛选</small></h2>
      __BARS__
    </div>
    <div class="panel">
      <h2>阅读提示 <small>先看结构，再看数字</small></h2>
      <div class="note-grid">
        <div>技术结构<b>势上段下 / 势上段上</b></div>
        <div>财务口径<b>TTM 环比 + 单季同比</b></div>
        <div>同一股票可命中多组<b>按组筛选</b></div>
        <div>明细默认收起<b>点击“明细”展开</b></div>
      </div>
    </div>
  </section>

  <div class="toolbar">
    __BUTTONS__
    <div class="spacer"></div>
    <input id="q" type="search" placeholder="搜索代码 / 名称 / 组别" aria-label="搜索">
    <select id="sort" aria-label="排序">
      <option value="growth">按 TTM 环比</option>
      <option value="single">按单季同比</option>
      <option value="ttm">按 TTM 规模</option>
      <option value="name">按名称</option>
    </select>
    <span class="count">显示 <b id="total">__COUNT__</b> / __COUNT__</span>
  </div>

  <main class="grid" id="cards"></main>
  <div class="foot">
    <span>数据：本地通达信前复权日线 + 财务专业包；技术截止 __ASOF__。</span>
    <span>仅计算，不构成投资建议。</span>
  </div>
</div>

<script>
const DATA = __DATA__;
const box = document.getElementById('cards');
const money = v => (v === null || v === undefined) ? '—' : Number(v).toFixed(2);
const pct = v => (v === null || v === undefined) ? '—' : Number(v).toFixed(1) + '%';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function gclass(groups) {
  const g = (groups && groups[0]) ? groups[0] : '第1组';
  return 'g' + ((g.match(/\d+/) || ['1'])[0]);
}
function trendClass(v) { return Number(v) < 0 ? 'neg' : ''; }
function render(list) {
  if (!list.length) { box.innerHTML = '<div class="empty">没有匹配的股票</div>'; return; }
  box.innerHTML = list.map((r, idx) => {
    const tech = (r.group_rows || []).map(g => `
      <div class="tech-row">
        <div class="tech-head"><span class="chip" title="${esc(g.group_full || g.group)}">${esc(g.group_short || g.group)}</span></div>
        <div class="tech-text">${esc(g.tech || '')}</div>
      </div>`).join('');
    const badges = (r.groups || []).map(g => {
      const label = (r.group_rows || []).find(x => x.group === g)?.group_short || g;
      return `<span class="badge b-group">${esc(label)}</span>`;
    }).join('') + (r.restated ? '<span class="badge b-restated">重述标记</span>' : '');
    return `<article class="card ${gclass(r.groups)}" data-g="${esc((r.groups||[]).join(' '))}" data-n="${esc(r.symbol + ' ' + r.name + ' ' + (r.groups||[]).join(' '))}">
      <div class="top">
        <div class="identity">
          <div class="rank">${String(idx + 1).padStart(2, '0')}</div>
          <div><div class="name">${esc(r.name)}</div><div class="code">${esc(r.symbol)}</div></div>
        </div>
        <div class="badges">${badges}</div>
      </div>
      <div class="tech">${tech}</div>
      <div class="section-label"><span>扣非 TTM（亿元）· 环比</span><span>最新在前</span></div>
      <div class="fin">
        <div class="cell"><div class="lab">2026Q1</div><div class="val">${money(r.ttm[1])}</div><div class="trend ${trendClass(r.g[2])}">${pct(r.g[2])}</div></div>
        <div class="cell"><div class="lab">2026Q2</div><div class="val">${money(r.ttm[2])}</div><div class="trend ${trendClass(r.g[1])}">${pct(r.g[1])}</div></div>
        <div class="cell"><div class="lab">2026Q3</div><div class="val">${money(r.ttm[3])}</div><div class="trend ${trendClass(r.g[0])}">${pct(r.g[0])}</div></div>
      </div>
      <div class="bottom">
        <span class="tag">${esc((r.tags || []).join('、'))}</span>
        <button class="detail" type="button" onclick="toggleMore(${idx})">明细</button>
      </div>
      <div class="more" id="d-${idx}">
        <h4>TTM（亿元，旧 → 新）</h4>
        <table class="mini"><tr><th>2025FY</th><th>2026Q1</th><th>2026Q2</th><th>2026Q3</th></tr><tr>${r.ttm.map(v => `<td>${money(v)}</td>`).join('')}</tr></table>
        <h4>单季（亿元，旧 → 新）</h4>
        <table class="mini"><tr><th>2025Q1</th><th>2025Q2</th><th>2025Q3</th><th>2026Q1</th><th>2026Q2</th><th>2026Q3</th></tr><tr>${r.single.map(v => `<td>${money(v)}</td>`).join('')}</tr></table>
        <h4>TTM 环比 / 单季同比</h4>
        <table class="mini"><tr><th>项目</th><th>2026Q1</th><th>2026Q2</th><th>2026Q3</th></tr>
          <tr><td>TTM</td><td>${pct(r.g[2])}</td><td>${pct(r.g[1])}</td><td>${pct(r.g[0])}</td></tr>
          <tr><td>单季</td><td>${pct(r.g4[2])}</td><td>${pct(r.g4[1])}</td><td>${pct(r.g4[0])}</td></tr>
        </table>
      </div>
    </article>`;
  }).join('');
}
function toggleMore(i) { document.getElementById('d-' + i).classList.toggle('open'); }
function sortRows(list, key) {
  const get = r => key === 'ttm' ? Number(r.ttm?.[3] ?? -Infinity)
    : key === 'single' ? Number(r.g4?.[0] ?? -Infinity)
    : key === 'name' ? String(r.name || '')
    : Number(r.g?.[0] ?? -Infinity);
  return [...list].sort((a, b) => {
    if (key === 'name') return get(a).localeCompare(get(b), 'zh-Hans-CN');
    return get(b) - get(a);
  });
}
let filter = 'all';
function apply() {
  const q = (document.getElementById('q').value || '').trim().toLowerCase();
  const key = document.getElementById('sort').value;
  const list = sortRows(DATA.filter(r => {
    const okGroup = filter === 'all' || (r.groups || []).includes(filter);
    const hay = (r.symbol + ' ' + r.name + ' ' + (r.groups || []).join(' ')).toLowerCase();
    return okGroup && (!q || hay.includes(q));
  }), key);
  render(list);
  document.getElementById('total').textContent = list.length;
}
document.querySelectorAll('.pill').forEach(btn => btn.addEventListener('click', () => {
  document.querySelectorAll('.pill').forEach(x => x.classList.remove('active'));
  btn.classList.add('active');
  filter = btn.dataset.f;
  apply();
}));
document.getElementById('q').addEventListener('input', apply);
document.getElementById('sort').addEventListener('change', apply);
apply();
</script>
</body>
</html>
"""
    html = (
        template.replace("__COUNT__", str(count))
        .replace("__ASOF__", as_of_text)
        .replace("__MEDG__", fmt(med_growth))
        .replace("__MEDS__", fmt(med_single))
        .replace("__REST__", str(restated))
        .replace("__BARS__", bars_html)
        .replace("__BUTTONS__", buttons_html)
        .replace("__DATA__", json.dumps(rows, ensure_ascii=False))
    )
    out = Path(args.out_dir) / f"基础财务条件与技术条件选股_{count}只_{as_of_text}.html"
    out.write_text(html, encoding="utf-8")
    print("written", out, "count", count)


if __name__ == "__main__":
    main()
