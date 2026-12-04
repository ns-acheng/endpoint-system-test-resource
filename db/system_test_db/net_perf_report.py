"""The Interop Test Lab network-performance page (/interop).

The release report answers "did this release pass"; this page answers "what did
the network do under product X with client Y". It is a separate page because
the rows are not SystemTest runs (no pass/fail, no tenant), and because the
question is a time series: the same interop combination measured build after
build, TLS and DTLS side by side.

Data comes from net_perf_run / net_perf_measurement (net_perf_ingest.py). One
row per (run, transport); each metric carries its min/max/n, so a point is
never a bare average.

The page is self-contained: rows are embedded as JSON and every control
filters in the browser. That keeps the server work to one query per cache
period and makes the controls feel like a dashboard rather than a form.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dbconn  # noqa: E402
import report  # noqa: E402

# One row per (run, transport) with its three headline numbers and the spread of
# the bulk one. FILTER + max() because a measurement is one row per metric.
_QUERY = """
SELECT npr.id,
       npr.run_id,
       upper(npr.transport)                                            AS transport,
       npr.interop_combo,
       npr.interop_title,
       npr.fingerprint->>'VENDORS'                                     AS vendors,
       npr.fingerprint->>'CLIENT_VERSION'                              AS client,
       npr.fingerprint->>'CLIENT_CONFIG'                               AS client_config,
       r.label                                                         AS release,
       npr.recorded_at,
       max(m.value)     FILTER (WHERE m.path='bypassed' AND m.metric='median_mibs') AS bulk,
       max(m.min_value) FILTER (WHERE m.path='bypassed' AND m.metric='median_mibs') AS bulk_min,
       max(m.max_value) FILTER (WHERE m.path='bypassed' AND m.metric='median_mibs') AS bulk_max,
       max(m.samples_n) FILTER (WHERE m.path='bypassed' AND m.metric='median_mibs') AS bulk_n,
       max(m.value)     FILTER (WHERE m.path='steered'  AND m.metric='median_mibs') AS steered,
       max(m.value)     FILTER (WHERE m.probe='short' AND m.metric='newconn_ms_per_req') AS newconn
FROM net_perf_run npr
LEFT JOIN net_perf_measurement m ON m.net_perf_run_id = npr.id
LEFT JOIN release r ON r.id = npr.release_id
WHERE (npr.interop_combo IS NOT NULL AND btrim(npr.interop_combo) <> '')
   OR (npr.interop_title IS NOT NULL AND btrim(npr.interop_title) <> '')
GROUP BY npr.id, r.label
ORDER BY npr.recorded_at ASC, npr.run_id ASC, npr.transport ASC
"""


def load_rows():
    """Every measurement, oldest first. Raises when the table is not migrated."""
    conn = dbconn.connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('net_perf_run')")
            if not cur.fetchone()[0]:
                return []
            cur.execute(_QUERY)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
    finally:
        conn.close()


def shape(rows):
    """DB rows -> the JSON the page embeds. Pure, so the tests need no DB.

    ``combo`` falls back to the title. A row with neither is DROPPED: it was
    measured before the interop combination field existed, so it cannot say
    which product pair it belongs to, and on this page a number without that
    pair is noise (the release report does not show it either). The row stays
    in the DB.
    """
    out = []
    for row in rows:
        ts = row.get("recorded_at")
        combo = (row.get("interop_combo") or "").strip() or (row.get("interop_title") or "").strip()
        if not combo:
            continue
        out.append(
            {
                "run": row.get("run_id") or "",
                "ts": ts.isoformat() if ts else None,
                "label": ts.strftime("%m-%d %H:%M") if ts else "",
                "transport": (row.get("transport") or "").upper(),
                "combo": combo,
                "vendors": (row.get("vendors") or "").strip(),
                "client": row.get("client") or "unknown",
                "config": row.get("client_config") or "",
                "release": row.get("release") or "",
                "bulk": row.get("bulk"),
                "bulk_min": row.get("bulk_min"),
                "bulk_max": row.get("bulk_max"),
                "n": row.get("bulk_n"),
                "steered": row.get("steered"),
                "newconn": row.get("newconn"),
            }
        )
    return out


def _json(rows):
    """Embed-safe JSON: a ``</script>`` inside a string must not end the block."""
    return json.dumps(rows, separators=(",", ":")).replace("</", "<\\/")


_CSS = """
.ip-hero{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin:18px 0 10px}
.ip-hero h1{margin:0;font-size:26px;letter-spacing:-.01em}
.ip-hero .sub{color:var(--muted);font-size:13px;max-width:70ch}
.ip-hero .dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--pass);margin-right:6px;vertical-align:middle}
.ip-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;background:var(--card);border:1px solid var(--border);border-radius:10px;padding:10px 12px;margin-bottom:14px}
.ip-seg{display:inline-flex;border:1px solid var(--border);border-radius:7px;overflow:hidden}
.ip-seg button{background:transparent;color:var(--muted);border:0;padding:5px 11px;font:inherit;font-size:12px;cursor:pointer}
.ip-seg button+button{border-left:1px solid var(--border)}
.ip-seg button.on{background:rgba(87,148,242,.18);color:#cfe3ff}
.ip-dd{position:relative}
.ip-dd summary{list-style:none;cursor:pointer;border:1px solid var(--border);border-radius:7px;padding:5px 11px;font-size:12px;color:var(--muted);background:var(--card2)}
.ip-dd summary::-webkit-details-marker{display:none}
.ip-dd summary.warn{color:#f2495c;border-color:rgba(242,73,92,.5)}
.ip-dd .menu{position:absolute;z-index:20;top:calc(100% + 6px);left:0;min-width:220px;max-height:320px;overflow:auto;background:var(--card2);border:1px solid var(--border);border-radius:8px;padding:8px;box-shadow:0 10px 30px rgba(0,0,0,.5)}
.ip-dd label{display:flex;gap:8px;align-items:center;font-size:12px;color:var(--fg);padding:4px 6px;border-radius:5px;cursor:pointer}
.ip-dd label:hover{background:rgba(255,255,255,.04)}
.ip-dd input{accent-color:#5794f2}
.ip-spacer{flex:1}
.ip-btn{background:transparent;border:1px solid var(--border);border-radius:7px;color:var(--muted);padding:5px 11px;font:inherit;font-size:12px;cursor:pointer}
.ip-btn:hover{color:var(--fg);border-color:rgba(255,255,255,.2)}
.ip-stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:14px}
@media(max-width:760px){.ip-stats{grid-template-columns:repeat(2,minmax(0,1fr))}}
.ip-stat{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.ip-stat .k{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
.ip-stat .v{font-size:24px;font-weight:650;margin-top:2px}
.ip-stat .s{font-size:11px;color:var(--muted);margin-top:2px}
.ip-grid{display:grid;grid-template-columns:1fr;gap:14px;margin-bottom:14px}
.ip-panel{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:12px 14px 6px}
.ip-panel h2{font-size:13px;font-weight:600;color:var(--fg);margin:0 0 8px;letter-spacing:.01em}
.ip-panel h2 span{color:var(--muted);font-weight:400;margin-left:8px;font-size:11px}
.ip-chart{position:relative;height:280px}
.ip-chart canvas{max-width:100%}
.ip-table-wrap{overflow-x:auto}
.ip-table{width:100%;border-collapse:collapse;font-size:12px}
.ip-table th{position:sticky;top:0;background:var(--card);color:var(--muted);text-align:left;font-weight:500;padding:7px 9px;border-bottom:1px solid var(--border);white-space:nowrap}
.ip-table td{padding:6px 9px;border-bottom:1px solid rgba(255,255,255,.04);white-space:nowrap}
.ip-table tr:hover td{background:rgba(255,255,255,.03)}
.ip-empty{color:var(--muted);font-size:13px;padding:18px 4px}
.ip-foot{color:var(--muted);font-size:11px;margin:6px 2px 16px}
"""

_JS = r"""
const ROWS = __ROWS__;
const PALETTE = ['#5794f2','#ff9830','#73bf69','#fade2a','#b877d9','#f2495c','#56d2c4','#e5b567','#9da7b3','#e377c2'];
const ALL = 'all';
const combos = [...new Set(ROWS.map(r => r.combo))].sort();
const clients = [...new Set(ROWS.map(r => r.client))].sort();
const releases = [...new Set(ROWS.map(r => r.release).filter(Boolean))].sort().reverse();
const state = {days: ALL, transport: ALL, combos: new Set(combos), clients: new Set(clients), releases: new Set(releases)};
const charts = {};

function colorFor(key) {
  const combo = key.split('|')[0];
  return PALETTE[Math.max(0, combos.indexOf(combo)) % PALETTE.length];
}
function withinDays(r) {
  if (state.days === ALL || !r.ts) return true;
  return (Date.now() - new Date(r.ts).getTime()) <= Number(state.days) * 86400000;
}
function filtered() {
  return ROWS.filter(r => withinDays(r)
    && state.combos.has(r.combo) && state.clients.has(r.client)
    && (state.releases.size === 0 || state.releases.has(r.release))
    && (state.transport === ALL || r.transport === state.transport));
}
function labelsOf(rows) {
  const seen = new Map();
  rows.forEach(r => { if (r.ts) seen.set(r.ts, r.label); });
  return [...seen.entries()].sort((a,b) => a[0] < b[0] ? -1 : 1).map(e => e[1]);
}
function datasetsFor(rows, labels, metric) {
  const tsIndex = new Map();
  const seen = new Set(rows.map(r => r.ts));
  [...seen].sort().forEach((ts, i) => tsIndex.set(ts, i));
  const groups = new Map();
  rows.forEach(r => {
    if (r[metric] === null || r[metric] === undefined) return;
    const k = r.combo + '|' + r.transport;
    if (!groups.has(k)) groups.set(k, {data: new Array(labels.length).fill(null), meta: []});
    const g = groups.get(k);
    const i = tsIndex.get(r.ts);
    if (i !== undefined) { g.data[i] = r[metric]; g.meta[i] = r; }
  });
  return [...groups.entries()].map(([k, g]) => {
    const color = colorFor(k);
    return {
      label: k.replace('|', ' · '),
      data: g.data,
      meta: g.meta,
      borderColor: color,
      backgroundColor: color + '22',
      borderDash: k.endsWith('|DTLS') ? [6,4] : [],
      borderWidth: 2,
      pointRadius: 4,
      pointHoverRadius: 6,
      tension: 0.25,
      spanGaps: true,
    };
  });
}
function baseOptions(unit) {
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: {mode: 'index', intersect: false},
    plugins: {
      legend: {labels: {color: '#94a3b8', boxWidth: 18, usePointStyle: true}},
      tooltip: {
        callbacks: {
          label(ctx) {
            const m = ctx.dataset.meta && ctx.dataset.meta[ctx.dataIndex];
            if (!m) return ctx.dataset.label + ': ' + ctx.formattedValue + ' ' + unit;
            const extra = ctx.dataset.label.indexOf('TLS') >= 0 || m.n ? '  (n=' + (m.n ?? '?') + ')' : '';
            return ctx.dataset.label + ': ' + ctx.formattedValue + ' ' + unit + extra;
          },
          afterLabel(ctx) {
            const m = ctx.dataset.meta && ctx.dataset.meta[ctx.dataIndex];
            if (!m) return '';
            const bits = [m.run];
            if (m.client) bits.push('client ' + m.client);
            if (m.release) bits.push(m.release);
            return bits.join(' · ');
          },
        },
      },
    },
    scales: {
      x: {ticks: {color: '#8e9297', maxRotation: 0, autoSkip: true}, grid: {color: 'rgba(255,255,255,.04)'}},
      y: {beginAtZero: false, ticks: {color: '#8e9297'}, grid: {color: 'rgba(255,255,255,.06)'}, title: {display: true, text: unit, color: '#8e9297'}},
    },
  };
}
function drawChart(id, rows, metric, unit) {
  const labels = labelsOf(rows);
  const data = datasetsFor(rows, labels, metric);
  if (charts[id]) {
    charts[id].data.labels = labels;
    charts[id].data.datasets = data;
    charts[id].update('none');
    return;
  }
  const el = document.getElementById(id);
  charts[id] = new Chart(el, {type: 'line', data: {labels, datasets: data}, options: baseOptions(unit)});
}
function fmt(v, digits) { return v === null || v === undefined ? '—' : Number(v).toFixed(digits); }
function renderStats(rows) {
  const sorted = rows.filter(r => r.ts).sort((a,b) => a.ts < b.ts ? 1 : -1);
  const last = sorted[0];
  const runs = new Set(rows.map(r => r.run)).size;
  document.getElementById('stBulk').textContent = last ? fmt(last.bulk, 1) : '—';
  document.getElementById('stBulkSub').textContent = last ? (last.combo + ' · ' + last.transport + ' · n=' + (last.n ?? '?')) : 'no measurements';
  document.getElementById('stSteer').textContent = last ? fmt(last.steered, 1) : '—';
  document.getElementById('stSteerSub').textContent = last ? 'same run' : 'no measurements';
  document.getElementById('stConn').textContent = last ? fmt(last.newconn, 2) : '—';
  document.getElementById('stConnSub').textContent = 'ms per request, new connection';
  document.getElementById('stRuns').textContent = runs;
  document.getElementById('stRunsSub').textContent = rows.length + ' measurements';
}
function renderTable(rows) {
  const body = document.getElementById('ipBody');
  const empty = document.getElementById('ipEmpty');
  const sorted = rows.filter(r => r.ts).sort((a,b) => a.ts < b.ts ? 1 : -1);
  empty.hidden = sorted.length > 0;
  const esc = v => String(v).replace(/[<>&]/g, s => ({'<':'&lt;','>':'&gt;','&':'&amp;'}[s]));
  body.innerHTML = sorted.map(r => {
    const cells = [esc(r.run), esc(r.combo), esc(r.vendors || '—'), esc(r.transport), esc(r.client), esc(r.release), fmt(r.bulk, 1), fmt(r.steered, 1), fmt(r.newconn, 2), (r.n ?? '—'), esc(r.label)];
    return '<tr>' + cells.map(c => '<td>' + c + '</td>').join('') + '</tr>';
  }).join('');
}
function refresh() {
  const rows = filtered();
  renderStats(rows);
  drawChart('cBulk', rows, 'bulk', 'MiB/s');
  drawChart('cSteered', rows, 'steered', 'MiB/s');
  drawChart('cConn', rows, 'newconn', 'ms');
  renderTable(rows);
  document.getElementById('ipCount').textContent = rows.length + ' measurements · ' + new Set(rows.map(r => r.run)).size + ' runs';
}
function seg(container, onPick) {
  container.querySelectorAll('button').forEach(b => b.addEventListener('click', () => {
    container.querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
    onPick(b.dataset.v);
  }));
}
function menu(id, values, set, onChange) {
  const el = document.getElementById(id);
  const box = el.querySelector('.menu');
  const name = id === 'ddCombo' ? 'Interop combination' : id === 'ddClient' ? 'Client version' : 'Release';
  box.innerHTML = values.map(v => '<label><input type="checkbox" value="' + v + '" checked> ' + v + '</label>').join('');
  box.querySelectorAll('input').forEach(cb => cb.addEventListener('change', () => {
    cb.checked ? set.add(cb.value) : set.delete(cb.value);
    summary();
    onChange();
  }));
  function summary() {
    const n = set.size, all = n === values.length;
    el.querySelector('summary').textContent = name + ': ' + (all ? 'all (' + n + ')' : n + ' of ' + values.length);
    el.querySelector('summary').classList.toggle('warn', n === 0);
  }
  summary();
  el._reset = () => { set.clear(); values.forEach(v => set.add(v)); box.querySelectorAll('input').forEach(cb => cb.checked = true); summary(); };
}
function csv() {
  const rows = filtered();
  const head = ['run','interop','transport','client','release','bulk_mibs','bulk_min','bulk_max','n','steered_mibs','newconn_ms','recorded_at'];
  const lines = [head.join(',')].concat(rows.map(r => [r.run,r.combo,r.transport,r.client,r.release,r.bulk,r.bulk_min,r.bulk_max,r.n,r.steered,r.newconn,r.ts].map(v => v === null || v === undefined ? '' : String(v).replace(/,/g, ' ')).join(',')));
  const url = URL.createObjectURL(new Blob([lines.join('\n')], {type: 'text/csv'}));
  const a = document.createElement('a');
  a.href = url; a.download = 'interop_net_perf.csv'; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
seg(document.getElementById('segDays'), v => { state.days = v; refresh(); });
seg(document.getElementById('segTransport'), v => { state.transport = v; refresh(); });
menu('ddCombo', combos, state.combos, refresh);
menu('ddClient', clients, state.clients, refresh);
menu('ddRelease', releases, state.releases, refresh);
document.getElementById('btnCsv').addEventListener('click', csv);
document.getElementById('btnReset').addEventListener('click', () => {
  state.days = 'all'; state.transport = 'all';
  document.querySelectorAll('#segDays button').forEach(b => b.classList.toggle('on', b.dataset.v === 'all'));
  document.querySelectorAll('#segTransport button').forEach(b => b.classList.toggle('on', b.dataset.v === 'all'));
  document.getElementById('ddCombo')._reset();
  document.getElementById('ddClient')._reset();
  document.getElementById('ddRelease')._reset();
  refresh();
});
document.addEventListener('click', e => {
  document.querySelectorAll('.ip-dd[open]').forEach(d => { if (!d.contains(e.target)) d.removeAttribute('open'); });
});
refresh();
"""

_BODY = """
<style>__CSS__</style>
<div class="ip-hero">
  <div>
    <h1>Interop Test Lab — Network Performance</h1>
    <div class="sub"><span class="dot"></span>Throughput and per-connection cost measured by the interop lane with the
      Netskope client and the interop products installed. <b>One line = one interop combination × one transport</b>
      (solid TLS, dashed DTLS); click a legend entry to hide or show a line. TLS is TCP and DTLS is UDP, so compare a
      series with itself over time, never a TLS point with a DTLS one.</div>
  </div>
  <div id="ipCount" class="sub"></div>
</div>

<div class="ip-bar">
  <span class="sub">Time range</span>
  <div class="ip-seg" id="segDays">
    <button data-v="7">7d</button><button data-v="30">30d</button><button data-v="90">90d</button>
    <button data-v="all" class="on">All</button>
  </div>
  <span class="sub">Transport</span>
  <div class="ip-seg" id="segTransport">
    <button data-v="all" class="on">All</button><button data-v="TLS">TLS</button><button data-v="DTLS">DTLS</button>
  </div>
  <details class="ip-dd" id="ddCombo"><summary>Interop</summary><div class="menu"></div></details>
  <details class="ip-dd" id="ddClient"><summary>Client</summary><div class="menu"></div></details>
  <details class="ip-dd" id="ddRelease"><summary>Release</summary><div class="menu"></div></details>
  <span class="ip-spacer"></span>
  <button class="ip-btn" id="btnReset">Reset filters</button>
  <button class="ip-btn" id="btnCsv">Download CSV</button>
</div>

<div class="ip-stats">
  <div class="ip-stat"><div class="k">Bulk — latest (MiB/s)</div><div class="v" id="stBulk">—</div><div class="s" id="stBulkSub"></div></div>
  <div class="ip-stat"><div class="k">Steered — latest (MiB/s)</div><div class="v" id="stSteer">—</div><div class="s" id="stSteerSub"></div></div>
  <div class="ip-stat"><div class="k">New connection — latest (ms)</div><div class="v" id="stConn">—</div><div class="s" id="stConnSub"></div></div>
  <div class="ip-stat"><div class="k">Runs</div><div class="v" id="stRuns">—</div><div class="s" id="stRunsSub"></div></div>
</div>

<div class="ip-grid">
  <section class="ip-panel"><h2>Bulk throughput — bypassed<span>sustained download, MiB/s</span></h2>
    <div class="ip-chart"><canvas id="cBulk"></canvas></div></section>
  <section class="ip-panel"><h2>Bulk throughput — steered<span>the path the user actually gets, MiB/s</span></h2>
    <div class="ip-chart"><canvas id="cSteered"></canvas></div></section>
  <section class="ip-panel"><h2>Per-connection cost<span>milliseconds per request with a fresh connection</span></h2>
    <div class="ip-chart"><canvas id="cConn"></canvas></div></section>
</div>

<section class="ip-panel">
  <h2>Measurements<span>newest first</span></h2>
  <div class="ip-table-wrap">
    <table class="ip-table">
      <thead><tr><th>Run</th><th>Interop (declared)</th><th>Detected on VM</th><th>Transport</th><th>Client</th><th>Release</th>
        <th>Bulk (MiB/s)</th><th>Steered (MiB/s)</th><th>New conn (ms)</th><th>n</th><th>Recorded</th></tr></thead>
      <tbody id="ipBody"></tbody>
    </table>
  </div>
  <div class="ip-empty" id="ipEmpty">No measurements match the current filters.</div>
</section>

<div class="ip-foot">Absolute MiB/s moves with the sink and the path: compare a series with itself over time, never a
  point from one sink with a point from another. Solid line = TLS, dashed = DTLS. <b>Interop</b> is what the lane declared
  for the slot; <b>Detected on VM</b> is what the probe actually found (services / install paths). If the detected list
  does not contain the vendor in the declared label, the label is wrong or the install failed — read the row with that in
  mind. Measurements recorded before the interop combination field existed are not shown here.</div>

<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<script>__JS__</script>
"""


def render(rows):
    """The page body for already-shaped rows (pure; no DB)."""
    body = _BODY.replace("__CSS__", _CSS).replace("__JS__", _JS.replace("__ROWS__", _json(rows)))
    return report.PAGE_TEMPLATE.format(release="Interop", body=body)


def build_page():
    """Query the DB and render. Empty DB -> the page still renders (empty state)."""
    return render(shape(load_rows()))


if __name__ == "__main__":
    sys.stdout.write(build_page())
