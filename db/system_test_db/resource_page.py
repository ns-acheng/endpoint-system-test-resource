"""/resource: CPU and memory charts across client versions, for the test cases the reader picks.

The charts have the format of the cross-version charts of the release report (one line per monitored process, x axis = client
major R140 .. latest, a version without a measurement stays a gap, never 0) but the data comes only from the picked cases:
  * one case, several cases (the "test" boxes), or
  * a whole family (the "family" boxes: every case named test_<family>_NN_...).
Windows and mac get their own set of charts: Windows memory is Private Bytes, mac memory is RSS, and the two process sets share
nothing. Nothing is drawn until at least one case or family is picked; the page has charts only (no table of the numbers).
"""

import json
import os
import re
import sys
from urllib.parse import parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import case_catalog  # noqa: E402
import dbconn  # noqa: E402
import query  # noqa: E402
import report  # noqa: E402
import testname  # noqa: E402

# First client major with samples: Windows from R140, mac from R143 (mac resource samples are only ingested from R143).
FIRST_MAJOR = {"windows": 140, "mac": 143}
# A feature build (major >= 200, e.g. 211.x) is not a version on the axis; the special builds are mapped to 144 by report.major_sql().
LAST_MAJOR = 199
_PLATFORMS = ("windows", "mac")
_PALETTE = ["#6ea8fe", "#f97316", "#22c55e", "#eab308", "#ec4899", "#8b5cf6", "#14b8a6", "#ef4444", "#84cc16", "#06b6d4"]
# (canvas id, title, column in the query result, unit note)
_CHARTS = (
    ("cpu_worst", "worst CPU peak by version (100 = 1 core)", "worst_cpu"),
    ("cpu_avg", "avg CPU peak by version (100 = 1 core)", "avg_cpu"),
    ("mem_worst", "worst memory peak by version (MB{mem_kind})", "worst_mem"),
    ("mem_avg", "avg memory peak by version (MB{mem_kind})", "avg_mem"),
    ("growth_worst", "worst memory growth by version (MB{mem_kind})", "worst_growth"),
)
_MEM_KIND = {"windows": ", Private Bytes", "mac": ", RSS"}


def selected_from_query(path):
    """'/resource?family=stress&test=a&test=b&platform=mac' -> (families, tests, platform); platform 'all' when not given."""
    if "?" not in path:
        return [], [], "all"
    qs = parse_qs(path.split("?", 1)[1])
    fams, tests = [], []
    for f in qs.get("family", []):
        f = f.strip().lower()
        if re.fullmatch(r"[a-z][a-z0-9]*", f) and f not in fams:
            fams.append(f)
    for t in qs.get("test", []):
        if t and t not in tests:
            tests.append(t)
    plat = (qs.get("platform", ["all"])[0] or "all").lower()
    return fams, tests, plat if plat in _PLATFORMS else "all"


def _sample_counts(cur):
    """{canonical test name: number of results that carry process samples}."""
    cur.execute(
        "SELECT " + testname.canon_sql("tr.test_name") + ", count(DISTINCT tr.id) FROM test_result tr "
        "JOIN process_summary ps ON ps.test_result_id = tr.id GROUP BY 1"
    )
    return {r[0]: r[1] for r in cur.fetchall()}


def picked_names(payload, families, tests, with_samples):
    """The names the charts use: every picked name that has samples, plus every done test of a picked family that has samples.
    The family of a test is the family of its case in case_catalog (the same family list /testcase, /query and the auto-rate use)."""
    out = [t for t in tests if t in with_samples]
    for name, (case_id, _os) in sorted(case_catalog.done_tests(payload).items()):
        if case_catalog.family_of(case_id).lower() in families and name in with_samples and name not in out:
            out.append(name)
    return out


def _series_rows(cur, platform, names):
    """One row per (major, process): avg / worst CPU peak, avg / worst memory peak, avg / worst memory growth."""
    major = report.major_sql()
    first = FIRST_MAJOR[platform]
    # the same "not measured" rules as the cross-version charts: a process never seen alive, a memory 0 and (mac) a run of up
    # to 3 ticks that only holds the first always-0 reading are not evidence of an idle process
    extra = " AND ps.sample_count >= 5" if platform == "mac" else ""
    cur.execute(
        f"""
        SELECT {major} AS major, ps.process_name,
               round(avg(ps.cpu_max_pct), 1), round(max(ps.cpu_max_pct), 1),
               round(avg(ps.mem_max_mb) FILTER (WHERE ps.mem_max_mb > 0), 1),
               round(max(ps.mem_max_mb) FILTER (WHERE ps.mem_max_mb > 0), 1),
               round(avg(ps.mem_growth_mb) FILTER (WHERE ps.mem_max_mb > 0), 1),
               round(max(ps.mem_growth_mb) FILTER (WHERE ps.mem_max_mb > 0), 1)
        FROM process_summary ps
        JOIN test_result tr ON tr.id = ps.test_result_id
        JOIN test_run run ON run.id = tr.run_id
        WHERE run.product_version ~ '^\\d+'
          AND {major} BETWEEN %(first)s AND %(last)s
          AND run.platform = %(platform)s
          AND tr.test_name = ANY(%(names)s)
          AND ps.alive_pct > 0{extra}
        GROUP BY major, ps.process_name
        ORDER BY ps.process_name, major""",
        {"first": first, "last": LAST_MAJOR, "platform": platform, "names": list(names)},
    )
    return cur.fetchall()


def _point_radius(data):
    """A series with one measured version has no line to draw: show it as a large dot."""
    return 7 if sum(v is not None for v in data) == 1 else 3


def chart_data(rows_):
    """rows_ of _series_rows -> {"labels": [...], "processes": [...], "charts": {key: [dataset, ...]}} (Chart.js datasets)."""
    majors = sorted({r[0] for r in rows_})
    procs = sorted({r[1] for r in rows_})
    col = {"avg_cpu": 2, "worst_cpu": 3, "avg_mem": 4, "worst_mem": 5, "avg_growth": 6, "worst_growth": 7}
    charts = {}
    for key, _title, name in _CHARTS:
        by_key = {(r[0], r[1]): float(r[col[name]]) for r in rows_ if r[col[name]] is not None}
        sets = []
        for i, proc in enumerate(procs):
            data = [by_key.get((m, proc)) for m in majors]
            color = _PALETTE[i % len(_PALETTE)]
            sets.append(
                {
                    "label": proc,
                    "data": data,
                    "borderColor": color,
                    "backgroundColor": color,
                    "pointRadius": _point_radius(data),
                    "spanGaps": True,
                    "tension": 0.25,
                }
            )
        charts[key] = sets
    return {"labels": [f"R{m}" for m in majors], "processes": procs, "charts": charts}


_CSS = """
.rfilter{margin-bottom:20px}
.rfilter h3{margin:14px 0 8px;font-size:13px;color:var(--muted);font-weight:600}
.rfam,.rproc{display:flex;flex-wrap:wrap;gap:6px 18px;padding:12px 14px;background:var(--card2);
  border:1px solid var(--border);border-radius:var(--radius)}
.rfam label,.rproc label{display:flex;align-items:center;gap:6px;font-size:13px;
  font-family:'JetBrains Mono',Consolas,monospace;cursor:pointer;white-space:nowrap}
.rplat{display:flex;gap:18px;font-size:13px;margin:6px 0}
.rplat label{display:flex;align-items:center;gap:6px;cursor:pointer}
.rcases summary{cursor:pointer;font-size:13px;color:var(--muted);margin:14px 0 8px}
.rclear{margin-left:12px;font-size:13px;color:var(--cyan)}
.rchart{position:relative;height:340px}
.rgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(520px,1fr));gap:16px}
"""

_JS = """
Chart.defaults.color = '#94a3b8';
Chart.defaults.borderColor = 'rgba(255,255,255,0.06)';
const DATA = __DATA__;
const CHARTS = {};
function makeChart(plat, key, title) {
  const d = DATA[plat];
  const el = document.getElementById(plat + '_' + key);
  if (!el) return;
  CHARTS[plat + '_' + key] = new Chart(el, {
    type: 'line',
    data: { labels: d.labels, datasets: d.charts[key] },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: {
        legend: { position: 'bottom', labels: { usePointStyle: true, pointStyle: 'circle', boxWidth: 10, boxHeight: 10, padding: 16 } },
        title: { display: true, text: title, color: '#94a3b8', font: { size: 12 } }
      },
      scales: {
        x: { offset: true, grid: { color: 'rgba(255,255,255,0.04)' }, ticks: { color: '#94a3b8' } },
        y: { beginAtZero: true, grid: { color: 'rgba(255,255,255,0.04)' }, ticks: { color: '#94a3b8' } }
      }
    }
  });
}
for (const t of __TITLES__) makeChart(t[0], t[1], t[2]);
// process boxes: show / hide one process in every chart of its platform
document.querySelectorAll('input.procbox').forEach(function (box) {
  box.addEventListener('change', function () {
    const plat = box.dataset.plat, idx = DATA[plat].processes.indexOf(box.value);
    for (const t of __TITLES__) {
      const c = CHARTS[t[0] + '_' + t[1]];
      if (c && t[0] === plat) { c.setDatasetVisibility(idx, box.checked); c.update(); }
    }
  });
});
"""


def build_resource_page(families, tests, platform="all", payload=None):
    conn = dbconn.connect()
    try:
        cur = conn.cursor()
        counts = _sample_counts(cur)
        # the same list as /query (case_catalog.done_tests); a name without samples stays on the list and says so
        listed = sorted(case_catalog.done_tests(payload)) if payload else sorted(counts)
        listed_keys = {testname.canonical_name(n) for n in listed}
        others = sorted(n for n in counts if n not in listed_keys)
        # the DB keys are canonical names (test_x -> test_x_win); a listed spec name is looked up through its canonical name
        have = {n for n in listed if counts.get(testname.canonical_name(n))} | {n for n in counts if n in others}
        names = picked_names(payload, families, tests, have) if payload else [t for t in tests if t in counts]
        plats = list(_PLATFORMS) if platform == "all" else [platform]
        data = {}
        if names:
            for plat in plats:
                cd = chart_data(_series_rows(cur, plat, names))
                if cd["processes"]:
                    data[plat] = cd
    finally:
        conn.close()
    esc = report.esc
    fam_stat = case_catalog.family_counts(payload) if payload else {}
    fam_list = case_catalog.families(payload, done_only=True) if payload else []
    fam_boxes = "".join(
        f'<label><input type="checkbox" name="family" value="{esc(f.lower())}"{" checked" if f.lower() in families else ""}>'
        f' {esc(f.lower())} <span class="foot">({fam_stat.get(f, {}).get("done_win", 0)} win, '
        f'{fam_stat.get(f, {}).get("done_mac", 0)} mac)</span></label>'
        for f in fam_list
    )

    def boxes(ns):
        return "".join(
            f'<label><input type="checkbox" name="test" value="{esc(t)}"{" checked" if t in tests else ""}> {esc(t)} '
            f'<span class="foot">({counts.get(testname.canonical_name(t))} with samples)</span></label>'
            if counts.get(testname.canonical_name(t))
            else f'<label><input type="checkbox" name="test" value="{esc(t)}" disabled> {esc(t)} '
            f'<span class="foot">(no samples yet)</span></label>'
            for t in ns
        )

    n_with = sum(1 for t in listed if counts.get(testname.canonical_name(t)))
    summary = (
        f'<p class="foot" id="catsum">{esc(case_catalog.summary_text(payload))}</p>'
        f'<p class="foot">Listed: {len(listed)} done test names, {n_with} of them have samples. '
        f"Other names with samples: {len(others)} (below).</p>"
        if payload
        else ""
    )
    case_boxes = boxes(listed)
    other_html = (
        f'<details><summary class="foot">Other names with samples ({len(others)})</summary>'
        f'<div class="qlist">{boxes(others)}</div></details>'
        if others
        else ""
    )
    plat_boxes = "".join(
        f'<label><input type="radio" name="platform" value="{v}"{" checked" if platform == v else ""}> {lab}</label>'
        for v, lab in (("all", "Windows and mac"), ("windows", "Windows"), ("mac", "mac"))
    )
    form = (
        '<div class="card rfilter"><h2>Resource charts by client version</h2>'
        f"{summary}"
        '<p class="foot">Pick a family, or one or more cases; the charts use only the results of what is picked.</p>'
        '<form method="get" action="/resource">'
        f'<h3>Platform</h3><div class="rplat">{plat_boxes}</div>'
        f'<h3>Family</h3><div class="rfam">{fam_boxes}</div>'
        f'<details class="rcases"{" open" if tests else ""}><summary>Cases ({len(listed)})</summary>'
        f'<div class="qlist">{case_boxes}</div></details>{other_html}'
        '<button class="qbtn" type="submit">Show charts</button>'
        '<a class="rclear" href="/resource">clear</a></form></div>'
    )
    if not families and not tests:
        main = '<div class="card"><p class="foot">Nothing picked yet.</p></div>'
        script = ""
    elif not data:
        main = '<div class="card"><p class="foot">No resource samples for the picked cases on this platform.</p></div>'
        script = ""
    else:
        parts, titles = [], []
        for plat, cd in data.items():
            proc_boxes = "".join(
                f'<label><input class="procbox" type="checkbox" data-plat="{plat}" value="{esc(p)}" checked> {esc(p)}</label>'
                for p in cd["processes"]
            )
            canvases = ""
            for key, title, _ in _CHARTS:
                t = title.format(mem_kind=_MEM_KIND[plat])
                titles.append([plat, key, f"{plat}: {t}"])
                canvases += f'<div class="card"><div class="rchart"><canvas id="{plat}_{key}"></canvas></div></div>'
            parts.append(
                f'<div class="card"><h2>{"Windows" if plat == "windows" else "mac"}</h2>'
                f'<h3 style="font-size:13px;color:var(--muted)">Processes ({len(names)} case(s) picked)</h3>'
                f'<div class="rproc">{proc_boxes}</div></div><div class="rgrid">{canvases}</div>'
            )
        main = "".join(parts)
        payload_js = json.dumps(data).replace("</", "<\\/")
        script = (
            '<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script><script>'
            + _JS.replace("__DATA__", payload_js).replace("__TITLES__", json.dumps(titles))
            + "</script>"
        )
    body = f"<style>{query._form_css(len(listed))}{_CSS}</style>{form}{main}{script}"
    return report.show_process_names(report.PAGE_TEMPLATE.format(release="Resource", body=body))
