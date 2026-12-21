"""The one screen: everything the system is doing, readable in ten seconds.

One page, no navigation, no charts that need explaining. Four numbers across the top, the
engine list underneath, the last decision, and one honest sentence at the bottom. It is
served at /system and refreshes itself every 30 seconds, so a phone left on it shows the
current state rather than the state when it was opened.

The page renders whatever the API reports and computes nothing of its own: a number that is
wrong here is wrong in the overview, in one place, which is the only way to keep a status
page honest.
"""
from __future__ import annotations

import json
from typing import Any

TEMPLATE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trade Signal Lab - النظام</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin:0; background:#0b0f14; color:#e6edf3;
         font-family: -apple-system, "Segoe UI", Tahoma, sans-serif; padding:16px 14px 40px; }
  h1 { font-size:19px; margin:0 0 4px; font-weight:700; }
  .sub { color:#8b98a5; font-size:12px; margin-bottom:14px; }
  .tiles { display:grid; grid-template-columns:repeat(2,1fr); gap:10px; margin-bottom:14px; }
  .tile { background:#111823; border:1px solid #1e2a38; border-radius:14px; padding:12px 14px; }
  .tile .k { font-size:12px; color:#8b98a5; }
  .tile .v { font-size:26px; font-weight:800; margin-top:4px; letter-spacing:-.5px; }
  .tile .n { font-size:11px; color:#6b7887; margin-top:3px; }
  .card { background:#111823; border:1px solid #1e2a38; border-radius:14px; padding:12px 14px; margin-bottom:12px; }
  .card h2 { font-size:13px; margin:0 0 10px; color:#a9b6c4; font-weight:600; }
  .chips { display:flex; flex-wrap:wrap; gap:6px; }
  .chip { font-size:11px; padding:5px 9px; border-radius:999px; border:1px solid #24303d;
          background:#0e141c; color:#8b98a5; direction:ltr; }
  .chip.on { border-color:#1f6f43; background:#0d1f16; color:#5ee08a; }
  .kv { display:flex; justify-content:space-between; gap:10px; font-size:13px; padding:5px 0;
        border-bottom:1px solid #161f2a; }
  .kv:last-child { border-bottom:0; }
  .kv span:first-child { color:#8b98a5; }
  .kv span:last-child { font-weight:600; direction:ltr; }
  .buy { color:#5ee08a; } .sell { color:#ff7b72; } .wait { color:#d6a84a; }
  .honest { background:#161311; border:1px solid #3a2a17; color:#e5c07b; border-radius:14px;
            padding:12px 14px; font-size:13px; line-height:1.7; }
  .foot { color:#5b6672; font-size:11px; margin-top:14px; line-height:1.7; }
  .pill { display:inline-block; font-size:11px; padding:3px 9px; border-radius:999px;
          background:#0d1f16; border:1px solid #1f6f43; color:#5ee08a; }
</style>
</head>
<body>
<h1>النظام كله في مكان واحد</h1>
<div class="sub"><span class="pill">تحليل فقط - مفيش أوامر بتتنفذ</span></div>

<div class="tiles">
  <div class="tile"><div class="k">المحركات جاهزة</div><div class="v" id="engines">-</div>
    <div class="n" id="engines-note"></div></div>
  <div class="tile"><div class="k">الاستراتيجيات</div><div class="v" id="strategies">-</div>
    <div class="n">عائلات مستقلة</div></div>
  <div class="tile"><div class="k">أدوات مفتوحة الآن</div><div class="v" id="universe">-</div>
    <div class="n" id="universe-note"></div></div>
  <div class="tile"><div class="k">قرارات في الجورنال</div><div class="v" id="decisions">-</div>
    <div class="n" id="decisions-note"></div></div>
</div>

<div class="card"><h2>المحرك الواحد (نتيجة الدمج)</h2><div id="meta"></div></div>

<div class="card"><h2>مين بيفيد ومين ديكور</h2><div id="gate"></div></div>

<div class="card"><h2>المحركات</h2><div class="chips" id="chips"></div></div>

<div class="card"><h2>آخر قرار</h2><div id="last"></div></div>

<div class="honest" id="honest"></div>

<div class="foot" id="foot"></div>

<script>
const el = (id) => document.getElementById(id);
function kv(k, v, cls) { return '<div class="kv"><span>' + k + '</span><span class="' + (cls||'') + '">' + v + '</span></div>'; }
function fmt(v, digits) { return (v === null || v === undefined) ? '—' : Number(v).toFixed(digits); }

function render(d) {
  const eng = d.engines || {};
  el('engines').textContent = (eng.available_count || 0) + '/' + (eng.count || 0);
  el('engines-note').textContent = 'الباقي مش منزّل على السيرفر، والسبب مكتوب';
  el('strategies').textContent = (d.strategies && d.strategies.families) || 0;
  const uni = d.universe || {};
  el('universe').textContent = (uni.open_count || 0) + '/' + (uni.count || 0);
  el('universe-note').textContent = (uni.source === 'broker' ? 'قائمة الحساب' : 'قائمة مبدئية لحد ما الحساب يتوصل') +
    ' · ' + ((d.risk_layer && d.risk_layer.gates) || 5) + ' بوابات مخاطر';
  const j = d.journal || {};
  el('decisions').textContent = j.decisions || 0;
  el('decisions-note').textContent = (j.blocked || 0) + ' مرفوض من المخاطر' +
    (j.synthetic_decisions ? ' · ' + j.synthetic_decisions + ' بيانات تجريبية' : '');

  el('chips').innerHTML = ((eng.engines) || []).map(function (e) {
    const on = e.status === 'available';
    const reason = on ? '' : (e.missing && e.missing.length ? e.missing[0] : '');
    return '<span class="chip ' + (on ? 'on' : '') + '" title="' + reason + '">' +
           e.engine_id + (on ? ' ✓' : '') + '</span>';
  }).join('');

  const m = d.meta_engine || {};
  const lastMeta = m.last || null;
  if (!lastMeta) {
    el('meta').innerHTML = '<div class="kv"><span>لسه</span><span>' +
      ((m.engines_loaded || 0) + ' محرك متاح من ' + (m.engines_total || 0) + '، والدمج بيشتغل أول دورة') +
      '</span></div>' + '<div class="kv"><span>التحفظ</span><span style="direction:rtl;text-align:right;font-weight:400">' +
      (m.caveat || '') + '</span></div>';
  } else {
    const dir = (lastMeta.direction || '').toLowerCase();
    el('meta').innerHTML =
      kv('الاتجاه', lastMeta.direction, dir) +
      kv('الحركة المتوقعة', fmt(lastMeta.expected_return_pct, 4) + '%') +
      kv('الثقة', fmt(lastMeta.confidence, 2)) +
      kv('محركات دخلت', (lastMeta.engines_used || []).join(' + ') || '—') +
      kv('أكبر تأثير', lastMeta.largest_influence || '—') +
      kv('الترجيح', lastMeta.basis === 'measured_skill' ? 'بمهارة مقاسة' : 'متساوي') +
      '<div class="kv"><span>التحفظ</span><span style="direction:rtl;text-align:right;font-weight:400">' +
      (lastMeta.caveat || m.caveat || '') + '</span></div>';
  }

  const last = d.last_decision;
  const gate = lastMeta && lastMeta.skill_gate;
  if (!gate || !gate.engines || !Object.keys(gate.engines).length) {
    el('gate').innerHTML = '<div class="kv"><span>لسه</span><span>مفيش توقعات اتحلّت، الجدول بيتكوّن بعد أول إغلاقات</span></div>';
  } else {
    const label = { beats_baseline: 'أحسن من مفيش', no_better_than_baseline: 'زي مفيش', unmeasured: 'مش مقاس' };
    const rows = Object.keys(gate.engines).map(function (k) {
      const r = gate.engines[k];
      const skill = (r.skill === null || r.skill === undefined) ? '—' : (r.skill * 100).toFixed(1) + '%';
      return kv(k + ' · n=' + r.samples,
        'خطأ ' + fmt(r.mae, 4) + ' / أساس ' + fmt(r.baseline_mae, 4) + ' · مهارة ' + skill + ' · ' +
        (label[r.verdict] || r.verdict),
        r.verdict === 'beats_baseline' ? 'buy' : 'wait');
    }).join('');
    const won = gate.verdict === 'engine_skill_established';
    el('gate').innerHTML =
      kv('الحكم', won ? 'فيه محرك أثبت مهارة' : 'مفيش محرك أحسن من إنك متعملش حاجة', won ? 'buy' : 'wait') +
      kv('مطبّق؟', gate.enforced ? 'بيغيّر القرار' : 'ظل: بيتسجل ومش بيغيّر القرار') + rows;
  }
  if (!last) {
    el('last').innerHTML = '<div class="kv"><span>لسه</span><span>مفيش دورة اتسجلت</span></div>';
  } else {
    const dir = (last.direction || '').toLowerCase();
    const cost = last.cost_pct === null ? 'مش مقاسة' : fmt(last.cost_pct, 4) + '%';
    el('last').innerHTML =
      kv('الأداة', last.instrument + ' ' + last.timeframe) +
      kv('الاتجاه', last.direction, dir) +
      kv('السعر', fmt(last.entry, 5)) +
      kv('التكلفة', cost) +
      kv('المخاطر', last.risk_allowed ? 'مسموح' : ('مرفوض: ' + (last.risk_blocked || ''))) +
      kv('مصدر البيانات', last.data_source) +
      kv('الوقت', (last.at || '').replace('T', ' ').slice(0, 19));
  }

  el('honest').textContent = d.honest || '';
  el('foot').innerHTML =
    'المحركات: ' + (d.engines && d.engines.note || '') + '<br>' +
    'آخر تحديث: ' + ((d.generated_at || '').replace('T', ' ').slice(0, 19)) + ' UTC';
}

function refresh() {
  fetch('system/overview', { headers: { 'Accept': 'application/json' } })
    .then(function (r) { return r.json(); })
    .then(render)
    .catch(function () { el('foot').textContent = 'مش قادر أجيب الحالة دلوقتي'; });
}
refresh();
setInterval(refresh, 30000);
</script>
</body>
</html>
"""


def render(data: dict[str, Any]) -> str:
    """The page with its first payload already in it, so it reads before any fetch."""
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return TEMPLATE.replace("</body>", "<script>render(" + payload + ");</script>\n</body>")
