#!/usr/bin/env python
"""SystemTest /query page: pick test case(s) by checkbox, see the most recent
PASS results for each of the 6 SystemTest lanes (REG / REG-02 / LOCAL1 / LOCAL2
/ MAC1 / MAC2). AUSTIN is excluded on purpose — it's the generic SSH-pipeline
template job, not a SystemTest DB-tracked lane.

Answers "did steer01 recently pass on every lane, and when/what tenant/dc/
bitness/duration" without hand SQL. Served by report_server.py at GET /query
(?test=<name>&test=<name2>... repeatable) — GET so the URL stays shareable,
same convention as /report/<release>/<tenant>.
"""

import math
import os
import re
import sys
from urllib.parse import parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dbconn  # noqa: E402
import report  # noqa: E402
import case_catalog  # noqa: E402
import testname  # noqa: E402

# Single source for job aliases, same import as db.py:444 (a hand-copied table
# here is exactly the class of bug that broke localtest/LOCAL1 for 2 days).
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from grs_jenkins import ALIASES as _JOB_ALIASES  # noqa: E402

_TOP_N = 5
_VERDICT_MODES = {"pass", "fail"}


def _db_job(alias):
    """test_run.jenkins_job is stored WITHOUT the "/job/" segment
    (ingest.py: job_name is already foldered, e.g. 'DEV/GRS-SYSTEMTEST-REG'),
    so derive from grs_jenkins.ALIASES (single source, same pattern as
    db.py's _alias_map) instead of hand-typing job paths a second time."""
    path = _JOB_ALIASES.get(alias, "")
    return "DEV/" + path.split("/")[-1] if path else None


# Lane display order + which test_run.jenkins_job values count as that lane.
LANES = [
    ("REG", [_db_job("reg")]),
    ("REG-02", [_db_job("reg2")]),
    (
        "LOCAL1",
        [
            _db_job("local1"),
            # pre-rename literal (grs_jenkins.py ALIASES comment: renamed from
            # GRS-SYSTEMTEST-LOCALTEST 2026-08-01) — old DB rows still carry it.
            "DEV/GRS-SYSTEMTEST-LOCALTEST",
        ],
    ),
    ("LOCAL2", [_db_job("local2")]),
    ("MAC1", [_db_job("mac1")]),
    ("MAC2", [_db_job("mac2")]),
    # SSH-driven mac lane: separate Jenkins job, its runs (DEM etc.) never landed
    # under MAC2, so query-history printed "no PASS record" for them.
    ("MAC2-SSH", [_db_job("mac2-ssh")]),
]

def lanes(cur):
    """LANES plus a lane for every Jenkins job in the DB that LANES does not name (a lane somebody created later, like REG3), labelled with
    the job name without its GRS-SYSTEMTEST- prefix; a label already taken keeps the whole job name. A new lane shows up without a code change."""
    known = {j for _, jobs in LANES for j in jobs if j}
    labels = {lane for lane, _ in LANES}
    cur.execute("SELECT DISTINCT jenkins_job FROM test_run WHERE jenkins_job IS NOT NULL ORDER BY 1")
    extra = []
    for (job,) in cur.fetchall():
        if job in known:
            continue
        label = job.split("/")[-1].replace("GRS-SYSTEMTEST-", "", 1)
        label = job if label in labels else label
        labels.add(label)
        extra.append((label, [job]))
    return LANES + extra


_COLS = [
    "Lane",
    "Release",
    "Verdict",
    "Run #",
    "Pass iter",
    "Tenant",
    "DC",
    "Bitness",
    "Date/time",
    "Duration",
]


def _form_css(n):
    """n = number of checkboxes. grid-auto-flow:column + explicit row counts
    (one set per breakpoint's column count) makes the already-alphabetical
    list READ alphabetically top-to-bottom-then-next-column. Plain
    grid-template-columns (default row-major flow) would instead put items
    1,4,7.. in column 1 — sorted in the DB, but not sorted to the eye."""
    rows3 = math.ceil(n / 3) or 1
    rows2 = math.ceil(n / 2) or 1
    # max-content columns (not 1fr): each column sizes to its widest label, so
    # a long test name is never truncated/ellipsized. If that makes the grid
    # wider than the card, it scrolls horizontally instead of wrapping the
    # text — "no trim, no wrap, more rows is ok" (owner 2026-08-27).
    return (
        ".qform{margin-bottom:20px}"
        f".qlist{{display:grid;grid-auto-flow:column;"
        f"grid-template-rows:repeat({rows3}, auto);"
        "grid-template-columns:repeat(3, max-content);gap:4px 32px;"
        "padding:14px;background:var(--card2);"
        "border:1px solid var(--border);border-radius:var(--radius)}"
        "@media (max-width:1100px){.qlist{grid-template-columns:repeat(2, max-content);"
        f"grid-template-rows:repeat({rows2}, auto)}}}}"
        "@media (max-width:650px){.qlist{grid-template-columns:max-content;"
        f"grid-template-rows:repeat({n or 1}, auto)}}}}"
        ".qlist label{display:flex;align-items:center;gap:8px;font-size:13px;"
        "font-family:'JetBrains Mono',Consolas,monospace;padding:4px 6px;"
        "border-radius:6px;cursor:pointer;white-space:nowrap}"
        ".qlist label:hover{background:rgba(255,255,255,0.05)}"
        ".qlist input{flex-shrink:0}"
        ".qbtn{margin-top:14px;background:var(--grad);color:#fff;border:none;"
        "border-radius:var(--radius-sm);padding:10px 20px;font-size:14px;font-weight:600;"
        "cursor:pointer}"
        ".qbtn.fail{background:linear-gradient(135deg,#b91c1c 0%,var(--fail) 100%)}"
        ".qbtn.active{box-shadow:0 0 0 2px #fff inset}"
    )


# one regex for the case id in a test name, shared with the other pages (case_catalog.py)
_NAME_ID_RE = case_catalog.NAME_ID_RE


def is_done_name(name, payload):
    """False when the test name can be tied to a case that is NOT done: the case id in the name has no online block on the OS the
    name ends with (_win / _mac), or the case is not on /testcase at all. A name with a case id and no _win / _mac suffix is an old
    name from before the functions were split per OS and is dropped, whatever its history. A name that carries no case id
    (a step of a one-case-per-file suite, such as test_01_single_user_baseline) cannot be judged and stays."""
    m = _NAME_ID_RE.match(name)
    if not m or not payload:
        return True
    case_id = f"{m.group(1).upper()}-{m.group(2)}"
    case = next((c for c in payload["cases"] if c["id"] == case_id), None)
    if case is None:
        return False
    if not name.endswith(("_win", "_mac")):
        return False
    os_key = "win" if name.endswith("_win") else "mac"
    return (case["os"].get(os_key) or {}).get("life") == "online"


def list_test_names(cur, payload=None):
    """Every test name with a result in the DB, minus the names of a case that is not done on /testcase (a draft that ran from a
    branch, a case still spec-only); the page lists the done cases, not everything that ever ran."""
    cur.execute("SELECT DISTINCT test_name FROM test_result ORDER BY 1")
    return [r[0] for r in cur.fetchall() if is_done_name(r[0], payload)]


def _fmt_bitness(installed, cli):
    if installed is True:
        return "64-bit"
    if installed is False:
        return "32-bit"
    if cli is True:
        return "64-bit?"
    if cli is False:
        return "32-bit?"
    return "-"


def _fmt_iter(passed, target, total):
    denom = target if target is not None else total
    if passed is None and denom is None:
        return "-"
    return (
        f"{passed if passed is not None else 0}/{denom if denom is not None else '?'}"
    )


def _fmt_dur(seconds):
    if seconds is None:
        return "-"
    s = int(seconds)
    return f"{s // 60}m {s % 60}s" if s >= 60 else f"{s}s"


def _latest_records(cur, test_name, jobs, verdict):
    jobs = [j for j in jobs if j]
    if not jobs:
        return []
    # Ordered/displayed by test_run.started_at, not test_result.started_at: the
    # latter is never populated by ingest (verified live, 2026-08-27: 0/590 rows
    # have it) while the run's start time is always there and is a fine proxy
    # for "when this test result happened" (one run = one pytest session).
    #
    # run_id NOT LIKE '%-int': excludes curated publish-snapshot CLONE rows
    # (db.py:1764 copies a run into a "release-141-int" style release with
    # run_id + "-int", same jenkins_build/started_at) — without this filter
    # the same real execution shows up twice under an identical build number.
    cur.execute(
        """
        SELECT r.jenkins_build, tr.verdict, tr.iterations_passed, tr.iterations_target,
               tr.iterations_total, r.tenant, r.dc, r.is_64_bit_installed,
               r.is_64_bit_cli, r.started_at, tr.duration_s, rel.label
        FROM test_result tr
        JOIN test_run r ON tr.run_id = r.id
        LEFT JOIN release rel ON rel.id = r.release_id
        WHERE """
        + testname.canon_sql("tr.test_name")
        + """ = %s AND tr.verdict = %s AND r.jenkins_job = ANY(%s)
              AND r.run_id NOT LIKE '%%-int'
        ORDER BY r.started_at DESC NULLS LAST
        LIMIT %s
        """,
        (testname.canonical_name(test_name), verdict.upper(), jobs, _TOP_N),
    )
    return cur.fetchall()


def _test_table(cur, test_name, verdict):
    data = []
    for lane, jobs in lanes(cur):
        found = _latest_records(cur, test_name, jobs, verdict)
        if not found:
            data.append(
                (
                    lane,
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    "-",
                    f"no {verdict.upper()} record",
                    "-",
                )
            )
            continue
        for (
            build,
            row_verdict,
            passed,
            target,
            total,
            tenant,
            dc,
            inst64,
            cli64,
            started,
            dur,
            release_label,
        ) in found:
            data.append(
                (
                    lane,
                    release_label or "-",
                    row_verdict,
                    # NULL when the run has been detached from its build number
                    # (Jenkins build-number reuse, see db.py reclaim-run) -- the
                    # row/test result is still real, just no longer traceable to
                    # a live build link.
                    build if build is not None else "reclaimed",
                    _fmt_iter(passed, target, total),
                    tenant or "-",
                    dc or "-",
                    _fmt_bitness(inst64, cli64),
                    started.strftime("%Y-%m-%d %H:%M") if started else "-",
                    _fmt_dur(dur),
                )
            )

    def _hl(rd):
        return "warn" if rd.get("Verdict") == "FAIL" else ""

    return (
        f'<div class="card"><h2>{report.esc(test_name)}</h2>'
        f"{report.table(_COLS, data, highlight=_hl)}</div>"
    )


_HOW_IT_GROWS = (
    '<p class="foot"><b>How the list and the records grow.</b> '
    "<b>The list:</b> a test name appears when a run that holds it is in the database (the poll task ingests new builds every 5 minutes) "
    "AND its case is done on /testcase for that OS. A case becomes done when its test is on main: the nightly trace sets it, or a hand "
    "edit on /testcase sets it at once. Names with no _win / _mac suffix are old names and are not listed. "
    "<b>The records:</b> every new run adds one row for a test under its lane; each table shows the latest results per lane. "
    "The page itself is cached for 30 seconds, so a change shows within about 30 seconds of reaching the database.</p>"
)


def _result_counts(cur):
    """{canonical test name: number of results} for every name the DB holds (old unsuffixed names count under their _win name)."""
    cur.execute("SELECT " + testname.canon_sql("test_name") + " AS n, count(*) FROM test_result GROUP BY 1")
    return {r[0]: r[1] for r in cur.fetchall()}


def name_lists(counts, payload):
    """(listed, others): the done test names of /testcase (case_catalog.done_tests) and the other names the DB holds results for.
    The two lists together are every name with a result, so nothing is hidden, and the first list is the same one /resource shows."""
    if not payload:
        return sorted(counts), []
    listed = sorted(case_catalog.done_tests(payload))
    # a spec name without an OS suffix (a function shared by win and mac) is stored under its canonical _win name
    listed_keys = {testname.canonical_name(n) for n in listed}
    return listed, sorted(n for n in counts if n not in listed_keys)


def result_count(counts, name):
    """Results of a listed name: the DB keys are canonical names (test_x -> test_x_win)."""
    return counts.get(testname.canonical_name(name), 0)


def _label(name, n, none_word):
    note = f"{n} result(s)" if n else none_word
    return f"{report.esc(name)} <span class=\"foot\">({note})</span>"


def build_query_page(selected, verdict, payload=None):
    conn = dbconn.connect()
    try:
        cur = conn.cursor()
        counts = _result_counts(cur)
        listed, others = name_lists(counts, payload)
        known = set(listed) | set(others)

        def boxes(names):
            return "".join(
                f'<label><input type="checkbox" name="test" value="{report.esc(t)}"'
                f'{" checked" if t in selected else ""}> {_label(t, result_count(counts, t), "no result yet")}</label>'
                for t in names
            )

        n_with = sum(1 for t in listed if result_count(counts, t))
        summary = ""
        if payload:
            summary = (
                f'<p class="foot" id="catsum">{report.esc(case_catalog.summary_text(payload))}</p>'
                f'<p class="foot">Listed: {len(listed)} done test names, {n_with} of them have results. '
                f"Other names with results: {len(others)} (below).</p>"
            )
        # Two submit buttons, same form/checkboxes, different verdict= value --
        # a plain HTML multi-submit-button pattern (no JS needed), matching the
        # rest of this dashboard's zero-JS convention (see filter_bar()).
        other_html = (
            f'<details><summary class="foot">Other names with results ({len(others)}): '
            f"old names, steps without a case id, cases that are not done on /testcase</summary>"
            f'<div class="qlist">{boxes(others)}</div></details>'
            if others
            else ""
        )
        form = (
            '<div class="card qform"><h2>Pick test case(s)</h2>'
            f"{summary}{_HOW_IT_GROWS}"
            '<form method="get" action="/query">'
            f'<div class="qlist">{boxes(listed)}</div>{other_html}'
            f'<button class="qbtn{" active" if verdict == "pass" else ""}"'
            f' type="submit" name="verdict" value="pass">'
            f"Show latest {_TOP_N} PASS per lane</button> "
            f'<button class="qbtn fail{" active" if verdict == "fail" else ""}"'
            f' type="submit" name="verdict" value="fail">'
            f"Show latest {_TOP_N} FAIL per lane</button>"
            "</form></div>"
        )
        results = "".join(_test_table(cur, t, verdict) for t in selected if t in known)
        if selected and not results:
            results = (
                '<div class="card"><p class="foot">'
                "No selected test matches a known test case.</p></div>"
            )
        body = f"<style>{_form_css(len(listed))}</style>{form}{results}"
    finally:
        conn.close()
    return report.PAGE_TEMPLATE.format(release="Query", body=body)


def selected_from_query(path):
    """path = '/query' or '/query?test=a&test=b&verdict=fail'. Returns
    (test_names, verdict) -- ordered/deduped test list, verdict defaults to
    'pass' (the original/only behavior before the PASS/FAIL toggle)."""
    if "?" not in path:
        return [], "pass"
    qs = parse_qs(path.split("?", 1)[1])
    seen = []
    for t in qs.get("test", []):
        if t not in seen:
            seen.append(t)
    verdict = (qs.get("verdict", ["pass"])[0] or "pass").lower()
    if verdict not in _VERDICT_MODES:
        verdict = "pass"
    return seen, verdict
