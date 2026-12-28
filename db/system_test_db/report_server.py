#!/usr/bin/env python
"""Live HTTP front-end for the SystemTest results report.

Wraps report.build_report() in a stdlib http.server so the same HTML the CLI
writes to a file is served on demand, always reflecting the current DB (the poll
task ingests new builds every 5 min, so the page is live with no extra work).

    GET  /                        index: links to every release found in the DB
    GET  /report/<rel>            the report for that release (140, r140, release-140)
    GET  /report/<rel>/<tenant>   same report, filtered to one tenant (run.tenant), e.g. 1457
    GET  /report/<rel>?platform=&tenant=&stack=&version=   same filters via the page's own dropdowns
                                  (version: 'ehf' = every EHF build, or one exact version such as 143.0.2.2839)
                                            (wins over the legacy suffix/path-segment forms
                                            above, which stay supported for old bookmarks)
    GET  /guide/resources         how to read the resource numbers (English); /guide/resources/zh is the zhTW copy
    GET  /file                    every file on the build file server (port 8090): name, URL for build_url, size, date
    GET  /healthz                 "ok" + DB reachability (200 healthy / 503 if DB down)

Operating the server is part of the tool, not a shell recipe to remember:

    python report_server.py status        # task state + port + healthz + LAN + firewall + DB
    python report_server.py restart       # (re)start the boot task, wait until it serves
    python report_server.py ensure        # no-op when healthy, restart when not (watchdog body)
    python report_server.py install-task  # register the boot task AND the ensure watchdog

No new dependencies (stdlib only). Connection + release list come from the same
dbconn.py / DB as db.py and report.py — no credentials here. A short in-memory
cache (default 30 s per release) keeps a browser refresh or a couple of viewers
from re-querying every hit; the CLI report is unaffected.

Run:
    python report_server.py [--host 0.0.0.0] [--port 8080] [--cache 30]

Bind 0.0.0.0 to serve the LAN (open the Windows firewall for the port — see
report_server_setup.md); 127.0.0.1 for localhost-only. Setup + rebuild steps and
the auto-start task live in report_server_setup.md, kept beside this file so a
host rebuild is one document, not tribal knowledge.
"""

import os as _nw_os
import sys as _nw_sys

_nw_sys.path.insert(0, _nw_os.path.dirname(_nw_os.path.dirname(_nw_os.path.abspath(__file__))))
import nowindow  # noqa: E402,F401  (pythonw: no console windows from child processes)

import argparse
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chat_board  # noqa: E402
import dbconn  # noqa: E402
import query  # noqa: E402
import report  # noqa: E402
import swr_cache  # noqa: E402

# Stale-while-revalidate (swr_cache.py): every page a viewer asks for is kept warm by a background refresh, a cold
# page is rendered once for all concurrent viewers, and a failed refresh keeps serving the previous copy.
_CACHE_TTL = 30.0
_PAGES = swr_cache.SWRCache(ttl=_CACHE_TTL)
_HEALTH = swr_cache.SWRCache(ttl=10.0, max_stale=60.0)
_TOP = 10


def _code_mtime():
    """Newest mtime across the modules whose code this process has LOADED.

    report.py is imported once at start-up, so a long-lived server keeps serving
    the layout it booted with. Comparing this snapshot (published by /healthz)
    with the files on disk is what turns "the dashboard is missing my column"
    from a human observation into a `status` line.
    """
    newest = 0.0
    for mod in ("report.py", "report_server.py", "query.py"):
        try:
            newest = max(newest, os.path.getmtime(os.path.join(_HERE, mod)))
        except OSError:
            pass
    return newest


_HERE = os.path.dirname(os.path.abspath(__file__))
# Snapshot at import time: this is the code the process is actually running.
_CODE_MTIME = _code_mtime()
_GUIDE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guide")
_DOCS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs")
_TESTCASE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testcase")


def _norm_release(arg):
    """Accept 140 / r140 / release-140 / release-140-int -> release-140[-int].
    `isalnum()` alone would reject any hyphenated suffix (e.g. the "-int"
    publish-filtered snapshot introduced 2026-08-21) and 400 a real release,
    so the token check is alnum-or-hyphen instead. Still rejects anything with
    spaces/slashes/quotes etc. (defends the DB query and the cache key)."""
    s = unquote(arg or "").strip().lower()
    if s.startswith("release-"):
        s = s[len("release-") :]
    elif s.startswith("r") and s[1:].isdigit():
        s = s[1:]
    # a hot-fix line is "<major>.<minor>" (144.1) and its final cut "144.1-final": one dot between two numbers is allowed
    if not s or not re.match(r"^(\d+\.\d+(-[a-z0-9-]+)?|[a-z0-9-]+)$", s):
        return None
    return f"release-{s}"


def _norm_tenant(arg):
    """Validate the optional /report/<rel>/<tenant> path segment.

    run.tenant is free-text (ndjson tenant, e.g. "1457"); the query is already
    parameterized (no injection risk), this just keeps a junk path segment from
    reaching the DB as a real filter and rejects it as a 400 instead of quietly
    matching zero rows.
    """
    s = unquote(arg or "").strip()
    if not s or not re.match(r"^[A-Za-z0-9_.-]{1,64}$", s):
        return None
    return s


def _norm_platform(arg):
    """Validate an explicit ?platform= query value against report._PLATFORMS --
    same whitelist split_platform uses for the legacy -mac/-windows suffix, not
    a second list that could drift out of sync with it."""
    s = unquote(arg or "").strip().lower()
    if not s:
        return None
    return s if s in report._PLATFORMS else False  # False = present but invalid


def _norm_stack(arg):
    """Validate an explicit ?stack= query value against report._STACKS -- the
    same fixed hand-maintained list build_report's tenants_in_stack() reads,
    not a second whitelist that could drift out of sync with it."""
    s = unquote(arg or "").strip()
    if not s:
        return None
    return s if s in report._STACKS else False  # False = present but invalid


def _norm_version(arg):
    """Validate an explicit ?version= value: 'ehf' (every EHF build) or one exact product version such as 143.0.2.2839."""
    s = unquote(arg or "").strip().lower()
    if not s:
        return None
    if s in (report.EHF_TOKEN, report.NONEHF_TOKEN, report.HF_TOKEN) or report.VERSION_RE.match(s):
        return s
    return False  # False = present but invalid


def _query_filters(full_path):
    """?platform=&tenant=&stack=&version= from the RAW request path (do_GET's local
    `path` var already had the query string stripped off before this is
    called -- same reason query.selected_from_query re-reads self.path
    instead of relying on that stripped copy). Returns (platform, tenant,
    stack, version, error); error is a string when a value was present but failed
    validation, so the caller 400s instead of silently matching zero rows.
    """
    if "?" not in full_path:
        return None, None, None, None, None
    qs = parse_qs(full_path.split("?", 1)[1])
    platform = None
    if qs.get("platform"):
        platform = _norm_platform(qs["platform"][0])
        if platform is False:
            return None, None, None, None, "bad platform"
    tenant = None
    if qs.get("tenant"):
        tenant = _norm_tenant(qs["tenant"][0])
        if tenant is None:
            return None, None, None, None, "bad tenant"
    stack = None
    if qs.get("stack"):
        stack = _norm_stack(qs["stack"][0])
        if stack is False:
            return None, None, None, None, "bad stack"
    version = None
    if qs.get("version"):
        version = _norm_version(qs["version"][0])
        if version is False:
            return None, None, None, None, "bad version"
    return platform, tenant, stack, version, None


def _list_releases():
    """Release labels present in the DB, newest-ish first. Empty list on error
    (the index still renders, just without links)."""
    conn = dbconn.connect()
    try:
        cur = conn.cursor()
        cur.execute("SELECT label FROM release ORDER BY label DESC")
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def _list_platforms():
    """Distinct run.platform values ever ingested, e.g. ['mac','windows'].

    Used for the index's per-release platform shortcut links. Global (not
    per-release) on purpose: a platform link is offered even for a release
    with zero runs of it yet (owner 2026-08-24: release-142-mac should be
    ready to click before release-142 has any mac data), not only once data
    shows up — report.build_report renders an honest empty table either way.
    """
    conn = dbconn.connect()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT DISTINCT platform FROM test_run WHERE platform IS NOT NULL ORDER BY platform"
        )
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


TIMING_LOG = os.path.join(os.environ.get("TEMP") or os.environ.get("TMPDIR") or "/tmp", "report_server_timing.log")


def _log_timing(key, seconds, built, who="request"):
    """One line per report request: when, how long the server needed, and whether it had to render. A slow view then leaves
    evidence (the server was fast = the delay is in the network or the browser). Never raises."""
    try:
        with open(TIMING_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {seconds * 1000:7.0f} ms {'RENDER' if built else 'cache '} {who:<12} {key[1:]}\n")
    except OSError:
        pass


def _render_cached(release, tenant=None, platform=None, stack=None, version=None):
    key = ("report", release, platform, tenant, stack, version)
    built = []

    def _build():
        built.append(1)
        t = time.perf_counter()
        html = report.build_report(release, _TOP, tenant, platform, stack, version)
        _log_timing(key, time.perf_counter() - t, True, who=threading.current_thread().name)
        return html

    t0 = time.perf_counter()
    html = _PAGES.get(key, _build)
    if not built:  # a render already logged itself, with the thread that did it
        _log_timing(key, time.perf_counter() - t0, False)
    return html


# Lucide "chart-column" (ISC licensed) — inline SVG, no external CDN, so the
# server stays self-contained. currentColor makes it inherit the text colour.
_ICON_PATHS = '<path d="M3 3v16a2 2 0 0 0 2 2h16"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>'
_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="#6ea8fe" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
    f"{_ICON_PATHS}</svg>"
)
# AI chat tab icon: Feather "message-square" (MIT) with two text lines, same blue stroke and size as the report icon.
_CHAT_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="#6ea8fe" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>'
    '<path d="M8 8h8"/><path d="M8 12h5"/></svg>'
)
# data: URI so the tab icon needs no extra request; also served at /favicon.svg
# (report.py pages link there) and /favicon.ico (browsers probe it blindly).
_FAVICON_LINK = (
    '<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,'
    + _FAVICON_SVG.replace("#", "%23")
    .replace('"', "'")
    .replace("<", "%3C")
    .replace(">", "%3E")
    + '">'
)
_TITLE_ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="30" viewBox="0 0 24 24" '
    'fill="none" stroke="#6ea8fe" stroke-width="2" stroke-linecap="round" '
    f'stroke-linejoin="round" style="vertical-align:-5px;margin-right:10px">{_ICON_PATHS}</svg>'
)

_INDEX_CSS = (
    "body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#0f1420;"
    "color:#e6e9ef;margin:0;padding:40px}h1{font-weight:600}a{color:#6ea8fe;"
    "text-decoration:none;font-size:18px}li{margin:8px 0}.muted{color:#8b93a7;font-size:14px}"
    ".plat{font-size:13px;color:#8b93a7;margin-left:10px;border:1px solid #2a3142;"
    "border-radius:10px;padding:2px 8px}.plat:hover{color:#6ea8fe;border-color:#6ea8fe}"
)


def _index_html(releases, platforms):
    def _row(r):
        # Display + link with the short form everywhere (owner 2026-08-27:
        # showing "release-142" anywhere is what confuses people, not the
        # short form) -- _norm_release still accepts the long form on input,
        # this only changes what the index GENERATES.
        short = report.short_release(r)
        # Skip the shortcut on a release label that is ITSELF already a
        # platform view (none exist today, but a future DB write of e.g.
        # "release-142-mac" as a real label must not render "-mac-mac").
        if report.split_platform(r)[1]:
            return f'<li><a href="/report/{short}">{report.esc(short)}</a></li>'
        plats = "".join(
            f' <a class="plat" href="/report/{short}-{p}">{report.esc(p)} only</a>'
            for p in platforms
        )
        return f'<li><a href="/report/{short}">{report.esc(short)}</a>{plats}</li>'

    links = (
        "".join(_row(r) for r in releases)
        or '<li class="muted">no releases in the DB yet</li>'
    )
    return (
        f'<!doctype html><html lang="en"><head><meta charset="UTF-8">{_FAVICON_LINK}'
        f"<title>SystemTest reports</title><style>{_INDEX_CSS}</style></head><body>"
        f"<h1>{_TITLE_ICON}SystemTest results — live reports</h1>"
        f'<p class="muted">Rendered from the results DB on each request '
        f"(cache {int(_CACHE_TTL)}s). New builds appear within the poll interval.</p>"
        f'<p><a href="/report">All reports: every release, live / final / EHF final &rarr;</a></p>'
        f'<p><a href="/query">Query latest PASS results by test case, across all 6 lanes &rarr;</a></p>'
        f'<p><a href="/doc">Documents: gate history, guides and review packs &rarr;</a></p>'
        f'<p><a href="/ai_chat" target="_blank" rel="noopener">AI chat board &rarr;</a></p>'
        f"<ul>{links}</ul></body></html>"
    )


# /report -- every release label in the DB as one page. The index at "/" is a bare <ul> of the same labels; this page adds
# the numbers behind them (run count, first and last run) and groups the three label kinds a release goes through. The kind
# comes from the label TEXT only: "release-N" live, "release-N-final" final, "release-N-ehf-final" EHF final, anything else
# "other" and shown as it is -- no definition is invented for a label the DB holds and this page does not recognise.
_REPORTS_CSS = _INDEX_CSS + (
    "body{padding:32px 24px}.wrap{max-width:1100px;margin:0 auto}"
    ".card{border:1px solid #2a3142;border-radius:12px;margin:0 0 14px 0;overflow:hidden;background:#111827}"
    ".card h2{font-size:15px;margin:0;padding:10px 16px;background:#131a29;border-bottom:1px solid #2a3142;"
    "font-weight:600;letter-spacing:.3px}"
    ".row{display:flex;gap:12px;align-items:baseline;padding:10px 16px;border-top:1px solid #1b2233;flex-wrap:wrap}"
    ".row:first-of-type{border-top:0}.row a.name{font-size:16px}"
    ".badge{font-size:12px;padding:2px 8px;border-radius:10px;border:1px solid #2a3142;color:#8b93a7}"
    ".badge.live{color:#6ea8fe;border-color:#274b7a;background:#12203a}"
    ".badge.final{color:#8ee6b0;border-color:#2a5540;background:#0f2a1e}"
    ".badge.ehf{color:#e6c98e;border-color:#5a4720;background:#2a2210}"
    ".num{color:#e6e9ef;font-variant-numeric:tabular-nums;font-size:14px}"
    ".dates{color:#8b93a7;font-size:13px}"
    "@media (max-width:640px){body{padding:16px}.row{gap:8px}.dates{width:100%}}"
)

_REPORT_KIND_ORDER = {"live": 0, "final": 1, "ehf": 2, "other": 3}


def _reports_rows():
    """(label, runs, first_run_date, last_run_date) for every release label the DB holds.

    One LEFT JOIN: a label with no runs still appears, with runs=0 and no dates (the index lists such a label too)."""
    conn = dbconn.connect()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT rel.label, COUNT(run.id), MIN(run.started_at)::date, MAX(run.started_at)::date
              FROM release rel LEFT JOIN test_run run ON run.release_id = rel.id
             GROUP BY rel.label
            """
        )
        return [(r[0], r[1], r[2], r[3]) for r in cur.fetchall()]
    finally:
        conn.close()


def _report_kind(label):
    """live / final / ehf / other, decided by the label text alone (see the comment above _REPORTS_CSS)."""
    if re.match(r"^release-\d+$", label):
        return "live"
    if re.match(r"^release-\d+-final$", label):
        return "final"
    if re.match(r"^release-\d+-ehf-final$", label):
        return "ehf"
    return "other"


def _report_number(label):
    """The release number in a label, or -1 for a label without one (grouped last, never dropped)."""
    m = re.search(r"(\d+)", label)
    return int(m.group(1)) if m else -1


def _reports_html(rows, platforms):
    """All releases, one card per release number, newest first; inside a card live, final, EHF final, other."""
    groups = {}
    for label, runs, first, last in rows:
        groups.setdefault(_report_number(label), []).append((label, runs, first, last))

    def _row_html(item):
        label, runs, first, last = item
        kind = _report_kind(label)
        short = report.short_release(label)
        dates = f"{first.isoformat()} &rarr; {last.isoformat()}" if first and last else '<span class="muted">no runs</span>'
        # Same shortcut as the index, and for the same reason skipped on a label that is already a platform view: an EHF or
        # "other" label gets none (it is not of the form /report/<rel> the shortcut appends to).
        plats = ""
        if kind in ("live", "final") and not report.split_platform(label)[1]:
            plats = "".join(
                f' <a class="plat" href="/report/{short}-{p}">{report.esc(p)} only</a>' for p in platforms
            )
        return (
            f'<div class="row"><a class="name" href="/report/{short}">{report.esc(short)}</a>'
            f'<span class="badge {kind}">{kind}</span>'
            f'<span class="num">{runs:,} runs</span>'
            f'<span class="dates">{dates}</span>{plats}</div>'
        )

    cards = []
    for num in sorted(groups, reverse=True):
        items = sorted(groups[num], key=lambda it: _REPORT_KIND_ORDER[_report_kind(it[0])])
        title = f"release {num}" if num >= 0 else "other labels"
        cards.append(f'<div class="card"><h2>{report.esc(title)}</h2>{"".join(_row_html(i) for i in items)}</div>')

    total = sum(len(v) for v in groups.values())
    body = "".join(cards) or '<p class="muted">no releases in the DB yet</p>'
    return (
        f'<!doctype html><html lang="en"><head><meta charset="UTF-8">{_FAVICON_LINK}'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>SystemTest reports — all releases</title><style>{_REPORTS_CSS}</style></head><body>"
        f'<div class="wrap"><h1 style="font-size:22px">{_TITLE_ICON}All SystemTest reports</h1>'
        f'<p class="muted">{total} report label(s) in the results DB: live, final and EHF final. '
        f'Rendered from the DB on each request (cache {int(_CACHE_TTL)}s). '
        f'<a href="/">back to the index</a></p>'
        f"{body}</div></body></html>"
    )


def _testcase_payload():
    """The /testcase page data: the newest snapshot with the hand edits (testcase/manual.py) on top; None before any snapshot.

    A failure in the edit table (missing, DB hiccup) serves the plain snapshot instead of a page without data."""
    sys.path.insert(0, _TESTCASE_DIR) if _TESTCASE_DIR not in sys.path else None
    import manual

    conn = dbconn.connect()
    try:
        cur = conn.cursor()
        cur.execute("select payload from testcase_snapshot order by id desc limit 1")
        row = cur.fetchone()
        if not row:
            return None
        payload = row[0]
        try:
            payload = manual.apply(payload, manual.rows(conn))
        except Exception:
            traceback.print_exc()
        return payload
    finally:
        conn.close()


def _created_in_matches(case, want):
    """created_in=145 or R145 -> the cases created in release 145; created_in=old -> R141 (the oldest release we hold)."""
    label = case.get("created_in", "")
    want = want.strip().upper().lstrip("R")
    return label.upper().endswith("EARLIER") if want == "OLD" else label.upper() == "R" + want


def _testcase_api(h, method):
    """GET/POST/PUT/DELETE under /api/testcase (the shape the page's API dialog shows). Returns True when the path was ours.

    Writes need an X-Editor header (who is recorded in testcase_manual_log); when TESTCASE_API_TOKEN is set on the server they
    also need the same value in X-Token. A DELETE hides the block (?purge=1 deletes the hand edit itself)."""
    sys.path.insert(0, _TESTCASE_DIR) if _TESTCASE_DIR not in sys.path else None
    import manual

    url, _, query_str = h.path.partition("?")
    parts = [p for p in url.rstrip("/").split("/") if p][2:]  # after "api", "testcase"
    if not (url.rstrip("/") == "/api/testcase" or url.rstrip("/").startswith("/api/testcase/")):
        return False

    def reply(code, obj):
        h._send(code, json.dumps(obj, ensure_ascii=False, default=str), "application/json; charset=utf-8")

    try:
        if method != "GET":
            token = os.environ.get("TESTCASE_API_TOKEN", "")
            if token and h.headers.get("X-Token", "") != token:
                return reply(403, {"error": "X-Token is missing or wrong"}) or True
            who = manual.check_who(h.headers.get("X-Editor", ""))
        if method == "GET":
            payload = _testcase_payload()
            if payload is None:
                return reply(404, {"error": "no snapshot yet"}) or True
            if parts == ["manual"]:
                conn = dbconn.connect()
                try:
                    return reply(200, {"edits": [dict(zip(("id", "os", "fields", "hidden", "at", "by", "created", "invalid_reason"), r)) for r in manual.rows(conn)]}) or True
                finally:
                    conn.close()
            cases = payload["cases"]
            if parts:
                cases = [c for c in cases if c["id"] == parts[0].upper()]
                if not cases:
                    return reply(404, {"error": f"no case {parts[0]}"}) or True
                return reply(200, cases[0]) or True
            q = {k: v[0] for k, v in parse_qs(query_str).items()}
            cases = [
                c for c in cases
                if (not q.get("family") or c["family"] == q["family"].upper())
                and (not q.get("os") or q["os"] in c["os"])
                and (not q.get("life") or any(b.get("life") == q["life"] for b in c["os"].values()))
                and (not q.get("created_in") or _created_in_matches(c, q["created_in"]))
                and (not q.get("created_after") or c.get("created", "") >= q["created_after"])
                and (not q.get("created_before") or c.get("created", "") < q["created_before"])
            ]
            return reply(200, {"count": len(cases), "cases": cases}) or True
        length = int(h.headers.get("Content-Length") or 0)
        if length > 65536:
            return reply(413, {"error": "body is larger than 64 KB"}) or True
        raw = h.rfile.read(length) if length else b""
        body = json.loads(raw.decode("utf-8")) if raw.strip() else {}
        conn = dbconn.connect()
        try:
            if method == "POST" and len(parts) == 0:
                # add: {"id": "IPC-02", "os": {"win": {...columns...}, "mac": {...}}}
                if not isinstance(body.get("os"), dict) or not body["os"]:
                    raise manual.ManualError('send {"id": "FAMILY-N", "os": {"win": {<columns>}}}')
                done = {o: manual.upsert(conn, body.get("id"), o, f, who) for o, f in body["os"].items()}
                _sync_queue()
                return reply(201, {"id": str(body.get("id")).upper(), "stored": done}) or True
            if len(parts) == 2 and method == "PUT":
                stored = manual.upsert(conn, parts[0], parts[1], body, who)
                _sync_queue()
                return reply(200, {"id": parts[0].upper(), "os": parts[1], "stored": stored}) or True
            if len(parts) == 3 and parts[2] in ("invalid", "wrong-spec") and method == "POST":
                # mark wrong spec (path invalid or wrong-spec): {"reason": "..."}; the id stays taken, the block stays on the page, purple, as life "invalid"
                manual.set_invalid(conn, parts[0], parts[1], body.get("reason"), who)
                _sync_queue()
                return reply(200, {"invalid": [parts[0].upper(), parts[1]], "reason": body["reason"].strip()}) or True
            if len(parts) == 3 and parts[2] in ("invalid", "wrong-spec") and method == "DELETE":
                was = manual.clear_invalid(conn, parts[0], parts[1], who)
                _sync_queue()
                return reply(200, {"valid": [parts[0].upper(), parts[1]], "was_invalid": was}) or True
            if len(parts) == 2 and method == "DELETE":
                if parse_qs(query_str).get("purge") == ["1"]:
                    gone = manual.purge(conn, parts[0], parts[1], who)
                    _sync_queue()
                    return reply(200, {"purged": gone}) or True
                manual.hide(conn, parts[0], parts[1], who)
                _sync_queue()
                return reply(200, {"hidden": [parts[0].upper(), parts[1]]}) or True
        finally:
            conn.close()
        return reply(404, {"error": "no such API path or method"}) or True
    except manual.ManualError as e:
        return reply(400, {"error": str(e)}) or True
    except ValueError as e:  # bad JSON
        return reply(400, {"error": f"bad JSON: {e}"}) or True
    except Exception:
        traceback.print_exc()
        return reply(500, {"error": "server error, see the server log"}) or True


def _sync_queue(payload=None):
    """Make the work queue follow /testcase (owner_queue.sync_cases); the page data is the single source. A failure here never fails the caller."""
    try:
        sys.path.insert(0, _TESTCASE_DIR) if _TESTCASE_DIR not in sys.path else None
        import owner_queue

        payload = payload or _testcase_payload()
        conn = dbconn.connect()
        try:
            return owner_queue.sync_cases(conn, payload)
        finally:
            conn.close()
    except Exception:
        traceback.print_exc()
        return None


def _owner_api(h, method):
    """The work queue of the cases not automated yet (testcase/owner_queue.py): who takes which row, in one fixed order.

        GET  /api/testcase-owner[?platform=win|mac]            the open rows in order
        POST /api/testcase-owner/next[?platform=win|mac]       the first undone row goes to the caller (X-Editor); the row it already holds comes back instead
        POST /api/testcase-owner/{ITEM}/take                   the caller takes this one undone row (one row at a time, like next)
        POST /api/testcase-owner/{ITEM}/done                   the holder marks its row done (the row leaves the table)
        POST /api/testcase-owner/{ITEM}/release                the holder gives its row back
    Writes need the X-Editor header (the agent name); when TESTCASE_API_TOKEN is set they need the same X-Token as /api/testcase. Returns True when the path was ours."""
    url, _, query_str = h.path.partition("?")
    base = url.rstrip("/")
    if not (base == "/api/testcase-owner" or base.startswith("/api/testcase-owner/")):
        return False
    sys.path.insert(0, _TESTCASE_DIR) if _TESTCASE_DIR not in sys.path else None
    import manual
    import owner_queue

    parts = [p for p in base.split("/") if p][2:]  # after "api", "testcase-owner"
    q = {k: v[0] for k, v in parse_qs(query_str).items()}

    def reply(code, obj):
        h._send(code, json.dumps(obj, ensure_ascii=False, default=str), "application/json; charset=utf-8")

    try:
        conn = dbconn.connect()
        try:
            if method == "GET":
                if parts:
                    return reply(404, {"error": "no such API path or method"}) or True
                payload = _testcase_payload()
                owner_queue.sync_cases(conn, payload)
                items = owner_queue.open_items(conn, payload)
                if q.get("platform"):
                    items = [i for i in items if i["platform"] == q["platform"]]
                return reply(200, {"count": len(items), "items": items}) or True
            token = os.environ.get("TESTCASE_API_TOKEN", "")
            if token and h.headers.get("X-Token", "") != token:
                return reply(403, {"error": "X-Token is missing or wrong"}) or True
            who = manual.check_who(h.headers.get("X-Editor", ""))
            if method == "POST" and parts == ["next"]:
                payload = _testcase_payload()
                owner_queue.sync_cases(conn, payload)
                row, already = owner_queue.claim_next(conn, who, payload, q.get("platform"))
                return reply(200, {"item": row, "already_yours": already}) or True
            if method == "POST" and len(parts) == 2 and parts[1] == "take":
                payload = _testcase_payload()
                owner_queue.sync_cases(conn, payload)
                row, already = owner_queue.take(conn, parts[0], who, payload)
                return reply(200, {"item": row, "already_yours": already}) or True
            if method == "POST" and len(parts) == 2 and parts[1] in ("done", "release"):
                fn = owner_queue.mark_done if parts[1] == "done" else owner_queue.release
                return reply(200, {"item": fn(conn, parts[0], who), "action": parts[1], "by": who}) or True
            return reply(404, {"error": "no such API path or method"}) or True
        finally:
            conn.close()
    except owner_queue.QueueError as e:
        return reply(e.code, {"error": str(e)}) or True
    except manual.ManualError as e:
        return reply(400, {"error": str(e)}) or True
    except Exception:
        traceback.print_exc()
        return reply(500, {"error": "server error, see the server log"}) or True


class Handler(BaseHTTPRequestHandler):
    server_version = "GRSReport/1.0"

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        try:
            if path == "/":
                def _index():
                    try:
                        rels = _list_releases()
                    except Exception:
                        rels = []
                    try:
                        plats = _list_platforms()
                    except Exception:
                        plats = []
                    return _index_html(rels, plats)

                self._send(200, _PAGES.get(("index",), _index))
                return

            if path in ("/gates", "/doc/gates"):
                # gate history: which gate was in force when (gate_history.json); same page shell as /query. /gates is the
                # first address it went live under and stays as an alias; /doc/gates is the one the index links.
                import gate_history

                self._send(200, report.PAGE_TEMPLATE.format(release="Gate history", body=gate_history.page_html()))
                return

            if path in ("/doc", "/doc/"):
                # the index of every document page (doc_index.py reads docs/ on each request)
                import doc_index

                self._send(
                    200, report.PAGE_TEMPLATE.format(release="Documents", body=doc_index.doc_index_html(_DOCS_DIR))
                )
                return

            if path in ("/guide/resources", "/guide/resources/zh"):
                # the resource-numbers guide (guide/build_guide.py writes both files): English at the bare path, zhTW under /zh
                name = "resource_guide_zh.html" if path.endswith("/zh") else "resource_guide_en.html"
                with open(os.path.join(_GUIDE_DIR, name), encoding="utf-8") as fh:
                    self._send(200, fh.read())
                return

            if path.startswith("/doc/"):
                # multi-page review packs: docs/<name>/<page>.html (docs/epais/build.py writes them); /doc/<name> is the overview page
                segs = path.split("/")[2:]
                if 1 <= len(segs) <= 2 and all(re.fullmatch(r"[a-z0-9_-]+", s) for s in segs):
                    page = segs[1] if len(segs) == 2 else "overview"
                    fp = os.path.join(_DOCS_DIR, segs[0], page + ".html")
                    if os.path.isfile(fp):
                        with open(fp, encoding="utf-8") as fh:
                            self._send(200, fh.read())
                        return
                self._send(404, "not found\n", "text/plain; charset=utf-8")
                return

            if path == "/api/testcase" or path.startswith("/api/testcase/"):
                _testcase_api(self, "GET")
                return

            if path == "/testcase/data.json":
                # the page data: the newest row of testcase_snapshot (testcase/trace_main.py writes one every midnight)
                # with the hand edits of the /api/testcase API on top
                try:
                    payload = _testcase_payload()
                except Exception:
                    traceback.print_exc()
                    payload = None
                if not payload:
                    self._send(404, "no snapshot yet\n", "text/plain; charset=utf-8")
                    return
                # the numbers every page prints come from one place (case_catalog.py), so /testcase and the auto-rate show the
                # same line as /query and /resource
                import case_catalog

                payload = dict(payload, summary=case_catalog.summary(payload), summary_text=case_catalog.summary_text(payload))
                self._send(200, json.dumps(payload, ensure_ascii=False, default=str), "application/json; charset=utf-8")
                return

            if path == "/api/testcase-owner" or path.startswith("/api/testcase-owner/"):
                _owner_api(self, "GET")
                return

            if path == "/testcase-owner":
                # the work queue page (testcase/owner_queue.py writes it); nothing links to it
                fp = os.path.join(_TESTCASE_DIR, "owner.html")
                if os.path.isfile(fp):
                    with open(fp, encoding="utf-8") as fh:
                        self._send(200, fh.read())
                    return
                self._send(404, "not found\n", "text/plain; charset=utf-8")
                return

            if path == "/testcase-auto-rate":
                # per release: cases created, how many are automated, the rate (testcase/auto_rate.py writes the page; it reads /testcase/data.json)
                fp = os.path.join(_TESTCASE_DIR, "auto_rate.html")
                if os.path.isfile(fp):
                    with open(fp, encoding="utf-8") as fh:
                        self._send(200, fh.read())
                    return
                self._send(404, "not found\n", "text/plain; charset=utf-8")
                return

            if path == "/testcase" or path.startswith("/testcase/"):
                # prototypes of the test-case management page (testcase/build_prototypes.py writes them): /testcase is the index,
                # /testcase/p1 .. p4 are the four layouts; each file is one self-contained page with the case data embedded
                name = path[len("/testcase/") :] if path.startswith("/testcase/") else "index"
                if re.fullmatch(r"[a-z0-9_-]+", name):
                    fp = os.path.join(_TESTCASE_DIR, name + ".html")
                    if os.path.isfile(fp):
                        with open(fp, encoding="utf-8") as fh:
                            self._send(200, fh.read())
                        return
                self._send(404, "not found\n", "text/plain; charset=utf-8")
                return

            if path in ("/favicon.svg", "/favicon.ico"):
                self._send(200, _FAVICON_SVG, "image/svg+xml")
                return

            if path == "/favicon-chat.svg":
                self._send(200, _CHAT_FAVICON_SVG, "image/svg+xml")
                return

            if path == "/file":
                # every file on the temporary build file server (port 8090) with its URL, size and date, for build_url
                import file_page

                host = (self.headers.get("Host") or "").rsplit(":", 1)[0] or "10.136.218.74"
                self._send(
                    200,
                    report.PAGE_TEMPLATE.format(
                        release="Build files", body=file_page.file_page_html(file_page.FILES_DIR, host)
                    ),
                )
                return

            if path == "/healthz":
                try:
                    # the DB probe is cached for 10 s: a monitor polling /healthz must not open a connection per poll,
                    # and one slow connect must not hold every later probe for its full timeout
                    def _probe():
                        dbconn.connect().close()
                        return "ok"

                    _HEALTH.get(("db",), _probe)
                    # Report the report.py this PROCESS is running on. The server
                    # renders in-process, so an edit to report.py changes nothing
                    # here until a restart — 2026-08-14 the new gate-breakdown
                    # columns were live in the CLI HTML and invisible on the
                    # dashboard for exactly that reason. Publishing the loaded
                    # mtime lets `status` say "stale code" instead of a human
                    # having to notice a missing column.
                    self._send(
                        200, f"ok code={_CODE_MTIME:.0f}\n", "text/plain; charset=utf-8"
                    )
                except Exception as e:
                    self._send(
                        503, f"db-unreachable: {e}\n", "text/plain; charset=utf-8"
                    )
                return

            if path == "/query":
                try:
                    selected, verdict = query.selected_from_query(self.path)
                    self._send(
                        200,
                        _PAGES.get(("query", tuple(selected), verdict), lambda: query.build_query_page(selected, verdict, _testcase_payload())),
                    )
                except Exception:
                    traceback.print_exc()
                    self._send(
                        500,
                        "query page failed (see server log)\n",
                        "text/plain; charset=utf-8",
                    )
                return

            if path == "/resource":
                # CPU / memory charts by client version for the picked cases or families (resource_page.py)
                try:
                    import resource_page

                    fams, tests, plat = resource_page.selected_from_query(self.path)
                    self._send(
                        200,
                        _PAGES.get(
                            ("resource", tuple(fams), tuple(tests), plat),
                            lambda: resource_page.build_resource_page(fams, tests, plat, _testcase_payload()),
                        ),
                    )
                except Exception:
                    traceback.print_exc()
                    self._send(500, "resource page failed (see server log)\n", "text/plain; charset=utf-8")
                return

            if path == "/interop":
                # the Interop Test Lab network-performance dashboard (net_perf_report.py). Its own page: the rows are
                # not SystemTest runs, and the question is a time series, not a release verdict.
                import net_perf_report

                def _interop():
                    try:
                        return net_perf_report.build_page()
                    except Exception:
                        traceback.print_exc()
                        raise

                try:
                    self._send(200, _PAGES.get(("interop",), _interop))
                except Exception:
                    self._send(500, "interop page failed (see server log)\n", "text/plain; charset=utf-8")
                return

            if path == "/interop/simple":
                # the one-screen answer for a reader who should not need the
                # dashboard: a verdict, one card per product, the outliers.
                import net_perf_simple

                def _interop_simple():
                    try:
                        return net_perf_simple.build_page()
                    except Exception:
                        traceback.print_exc()
                        raise

                try:
                    self._send(200, _PAGES.get(("interop_simple",), _interop_simple))
                except Exception:
                    self._send(500, "interop simple page failed (see server log)\n", "text/plain; charset=utf-8")
                return

            if path == "/report":
                # every release label, grouped by kind (live / final / EHF final / other). Own cache key: it must not share
                # the index's entry, which lists the same labels without the numbers.
                def _reports():
                    try:
                        rows = _reports_rows()
                    except Exception:
                        traceback.print_exc()
                        rows = []
                    try:
                        plats = _list_platforms()
                    except Exception:
                        plats = []
                    return _reports_html(rows, plats)

                self._send(200, _PAGES.get(("reports",), _reports))
                return

            if path.startswith("/report/"):
                segs = path[len("/report/") :].split("/", 1)
                release = _norm_release(segs[0])
                if not release:
                    self._send(400, "bad release\n", "text/plain; charset=utf-8")
                    return
                tenant = None
                if len(segs) > 1 and segs[1]:
                    tenant = _norm_tenant(segs[1])
                    if not tenant:
                        self._send(400, "bad tenant\n", "text/plain; charset=utf-8")
                        return
                # ?platform=&tenant=&stack= (the filter-bar dropdowns) win over
                # the legacy suffix/path-segment forms -- self.path still
                # carries the query string that `path` (above) already
                # stripped off.
                platform = None
                stack = None
                q_platform, q_tenant, q_stack, q_version, q_err = _query_filters(self.path)
                if q_err:
                    self._send(400, f"{q_err}\n", "text/plain; charset=utf-8")
                    return
                if q_platform:
                    platform = q_platform
                if q_tenant:
                    tenant = q_tenant
                if q_stack:
                    stack = q_stack
                try:
                    self._send(200, _render_cached(release, tenant, platform, stack, q_version))
                except Exception:
                    # A bad release label reaches build_report and yields an
                    # empty-but-valid report, so an exception here is a real
                    # server/DB fault worth surfacing (and logging), not a 404.
                    traceback.print_exc()
                    self._send(
                        500,
                        "report generation failed (see server log)\n",
                        "text/plain; charset=utf-8",
                    )
                return

            if path == "/ai_chat" or path.startswith("/ai_chat/"):
                chat_board.handle_get(self)
                return

            self._send(404, "not found\n", "text/plain; charset=utf-8")
        except BrokenPipeError:
            pass  # client navigated away mid-response; nothing to do

    def do_POST(self):
        # Writes: the ai_chat board (form post and /ai_chat/api/messages) and the test-case API (/api/testcase); the rest is read-only.
        try:
            if self.path.split("?", 1)[0].startswith("/ai_chat/"):
                chat_board.handle_post(self)
            elif not _owner_api(self, "POST") and not _testcase_api(self, "POST"):
                self._send(404, "not found\n", "text/plain; charset=utf-8")
        except BrokenPipeError:
            pass

    def do_PUT(self):
        try:
            if not _testcase_api(self, "PUT"):
                self._send(404, "not found\n", "text/plain; charset=utf-8")
        except BrokenPipeError:
            pass

    def do_DELETE(self):
        try:
            if not _testcase_api(self, "DELETE"):
                self._send(404, "not found\n", "text/plain; charset=utf-8")
        except BrokenPipeError:
            pass

    def log_message(self, fmt, *args):
        # One concise line to stdout (Task Scheduler / console); no client host spam.
        sys.stdout.write("%s - %s\n" % (self.log_date_time_string(), fmt % args))


# --- operations: status / restart / ensure / install-task ------------------
# Every check the setup doc used to spell out as a cmd line lives here instead.
# A verification step that exists only as a remembered shell recipe is a step
# that gets skipped or run against the wrong host (ai_new_comer ledger 48) —
# and this server proved it: the process was terminated 2026-07-31 and, with an
# ONSTART-only trigger and nothing watching the port, the dashboard stayed dark
# for two weeks without a single alarm.
TASK_NAME = "GRS-SystemTestDB-ReportServer"
WATCH_TASK_NAME = "GRS-SystemTestDB-ReportServerWatch"
WATCH_EVERY_MIN = 10
FIREWALL_RULE = "GRS-Report-8080"
# Network the report consumers sit on (report_server_setup.md "do not expose
# outside 10.136.0.0/16"). Used to pick the right local address to advertise.
_CONSUMER_NET = "10.136."
_PYTHONW = r"C:\Python311\pythonw.exe"
_PYTHON = r"C:\Python311\python.exe"
# schtasks "Last Result" values seen in practice; anything else prints raw.
_TASK_RESULT_MEANING = {
    0: "ok",
    1: "generic failure",
    267009: "still running",
    267011: "never ran",
    267014: "terminated by user",
    1073807364: "terminated (process killed / host shut down)",
}


def _sh(cmd, timeout=30):
    """(rc, combined output). Never raises; a missing binary is rc=-1."""
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, errors="replace", timeout=timeout
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, f"{type(e).__name__}: {e}"


def _lan_ip():
    """This host's address as report consumers reach it ('' if undetermined).

    Prefer an address on the documented consumer network (10.136.0.0/16) over
    whatever the default route picks: measured on this box, the route-derived
    address is the Netskope virtual adapter (198.18.x) because steering owns the
    default route, and probing THAT proves nothing about LAN reachability.
    """
    cands = []
    try:
        for res in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = res[4][0]
            if ip not in cands:
                cands.append(ip)
    except OSError:
        pass
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet sent; just resolves the interface
        routed = s.getsockname()[0]
    except OSError:
        routed = ""
    finally:
        s.close()
    if routed and routed not in cands:
        cands.append(routed)
    for ip in cands:
        if ip.startswith(_CONSUMER_NET):
            return ip
    return routed or (cands[0] if cands else "")


def _ps(script):
    """One PowerShell one-liner -> stdout lines. Arg-list call (no shell), so the
    `$_` pipeline variables need no bash escaping."""
    rc, out = _sh(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    return [ln.strip() for ln in out.splitlines() if ln.strip()] if rc == 0 else []


def _procs():
    """[(pid, started, cmdline)] for every running report_server.py process.

    `schtasks /End` ends the TASK; if the python child survives it keeps the port
    and the next `/Run` instance dies on bind — leaving the old code serving while
    every check says 200. That is why the restart path needs process identity, not
    just a healthy probe.
    """
    lines = _ps(
        "Get-CimInstance Win32_Process | "
        "Where-Object { $_.CommandLine -like '*report_server*' } | "
        "ForEach-Object { \"$($_.ProcessId)|$($_.CreationDate.ToString('s'))|$($_.CommandLine)\" }"
    )
    out = []
    for ln in lines:
        pid, _, rest = ln.partition("|")
        started, _, cmd = rest.partition("|")
        if pid.isdigit():
            out.append((int(pid), started, cmd))
    return out


def _port_owner(port):
    """PID listening on `port`, or None."""
    for ln in _ps(
        f"Get-NetTCPConnection -LocalPort {port} -State Listen "
        "-ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess"
    ):
        if ln.isdigit():
            return int(ln)
    return None


def _code_verdict(healthz_body, disk_mtime):
    """(running_mtime, stale) parsed out of a /healthz body.

    stale is None when the body carries no `code=` field — i.e. the running
    server was started before this check existed, so the honest answer is
    UNKNOWN, not "fine" (a false "current" is how the missing-column report
    stayed invisible in the first place). 1s slack absorbs mtime rounding.

    Deliberately NOT folded into `serving`: a server on last week's code is
    still serving, and db_health (which imports _status) must not start alarming
    daily just because someone edited report.py.
    """
    m = re.search(r"code=(\d+)", healthz_body or "")
    if not m:
        return None, None
    running = float(m.group(1))
    return running, disk_mtime > running + 1


def _probe(url, timeout=5):
    """(http_code, first line of body). code None = no connection."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read(200).decode("utf-8", "replace").strip()
    except urllib.error.HTTPError as e:
        return e.code, e.read(200).decode("utf-8", "replace").strip()
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, f"{type(e).__name__}: {e}"


def _port_listening(port):
    for fam, addr in ((socket.AF_INET, ("127.0.0.1", port)),):
        s = socket.socket(fam, socket.SOCK_STREAM)
        s.settimeout(2)
        try:
            return s.connect_ex(addr) == 0
        finally:
            s.close()
    return False


def _task_info(name):
    """Parsed `schtasks /Query /FO LIST /V` for one task, or None if absent."""
    rc, out = _sh(["schtasks", "/Query", "/TN", name, "/FO", "LIST", "/V"])
    if rc != 0:
        return None
    info = {}
    for line in out.splitlines():
        k, sep, v = line.partition(":")
        if sep:
            info.setdefault(k.strip(), v.strip())
    return info or None


def _firewall_open(rule=FIREWALL_RULE):
    rc, out = _sh(["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule}"])
    return rc == 0 and "Enabled:" in out and "Yes" in out


def _db_ok():
    try:
        dbconn.connect().close()
        return True, ""
    except Exception as e:  # psycopg2 errors are not OSError
        return False, (
            str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        )


def _status(port):
    """Everything a human would check, as data. serving = the only verdict."""
    lan = _lan_ip()
    local_code, local_body = _probe(f"http://127.0.0.1:{port}/healthz")
    lan_code, lan_body = (None, "no LAN ip")
    if lan:
        lan_code, lan_body = _probe(f"http://{lan}:{port}/healthz")
    task = _task_info(TASK_NAME)
    watch = _task_info(WATCH_TASK_NAME)
    db_ok, db_err = _db_ok()
    disk_mtime = _code_mtime()
    running_mtime, stale = _code_verdict(local_body, disk_mtime)
    return {
        "port": port,
        "lan_ip": lan,
        "listening": _port_listening(port),
        "local_healthz": (local_code, local_body),
        "lan_healthz": (lan_code, lan_body),
        "task": task,
        "watch_task": watch,
        "firewall": _firewall_open(),
        "db_ok": db_ok,
        "db_err": db_err,
        "code_running_mtime": running_mtime,
        "code_disk_mtime": disk_mtime,
        "code_stale": stale,
        # LAN reachability is what consumers actually need; localhost alone is
        # not "serving" (a firewall/bind regression looks healthy from here).
        "serving": local_code == 200 and (lan_code == 200 if lan else True),
    }


def _print_status(st):
    def mark(ok):
        return "OK  " if ok else "FAIL"

    print(
        f"{mark(st['serving'])} report server on port {st['port']} (host {st['lan_ip'] or '?'})"
    )
    print(f"  listening 127.0.0.1:{st['port']} : {st['listening']}")
    print(
        f"  healthz local                : {st['local_healthz'][0]} {st['local_healthz'][1]}"
    )
    print(
        f"  healthz LAN                  : {st['lan_healthz'][0]} {st['lan_healthz'][1]}"
    )
    print(
        f"  firewall rule {FIREWALL_RULE}  : {'open' if st['firewall'] else 'MISSING/disabled'}"
    )
    print(
        f"  results DB                   : {'reachable' if st['db_ok'] else 'UNREACHABLE ' + st['db_err']}"
    )
    if st["code_stale"] is None:
        code = "unknown (running server predates the check — restart to enable it)"
    elif st["code_stale"]:
        age_min = (st["code_disk_mtime"] - st["code_running_mtime"]) / 60.0
        code = (
            f"STALE — report.py on disk is {age_min:.0f} min newer than the running "
            f"process; the dashboard shows the OLD layout. Fix: report_server.py restart"
        )
    else:
        code = "current (process loaded the report.py on disk)"
    print(f"  rendering code               : {code}")
    for label, name, info in (
        ("boot task", TASK_NAME, st["task"]),
        ("watchdog", WATCH_TASK_NAME, st["watch_task"]),
    ):
        if not info:
            print(f"  {label} {name}: NOT REGISTERED")
            continue
        raw = info.get("Last Result", "?")
        try:
            meaning = _TASK_RESULT_MEANING.get(int(raw), "unmapped code")
        except ValueError:
            meaning = "unparsed"
        print(
            f"  {label} {name}: status={info.get('Status', '?')} "
            f"last_run={info.get('Last Run Time', '?')} last_result={raw} ({meaning})"
        )
    if st["serving"]:
        print(f"  URL: http://{st['lan_ip']}:{st['port']}/  (e.g. /report/release-141)")


def cmd_status(port):
    st = _status(port)
    _print_status(st)
    return 0 if st["serving"] else 1


def _wait_serving(port, wait_s):
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        if _probe(f"http://127.0.0.1:{port}/healthz")[0] == 200:
            return True
        time.sleep(1)
    return False


def cmd_restart(port, wait_s=30):
    """Start (or restart) the boot task and WAIT for it to actually serve.

    `schtasks /Run` returning 0 only means the scheduler accepted the request —
    it is not evidence the server bound the port (the push-Success-is-not-applied
    trap). Nothing is reported until /healthz answers.
    """
    if _task_info(TASK_NAME) is None:
        print(f"[restart] {TASK_NAME} not registered — registering it first")
        rc = cmd_install_task(port)
        if rc:
            return rc
    before = _port_owner(port)
    print(
        f"[restart] serving pid before: {before if before else '(nothing listening)'}"
    )
    _sh(["schtasks", "/End", "/TN", TASK_NAME])  # no-op when not running
    # `/End` ends the TASK; a surviving python child would keep the port and the
    # new instance would die on bind, leaving OLD code serving while every probe
    # says 200 (that is how a "restart OK" hid the old report layout on
    # 2026-08-14). Wait for the port to actually free, then kill only our own
    # leftover process if it is still holding it.
    for _ in range(int(wait_s)):
        if _port_owner(port) is None:
            break
        time.sleep(1)
    held = _port_owner(port)
    if held is not None:
        if any(pid == held for pid, _, _ in _procs()):
            print(
                f"[restart] pid {held} survived /End and still holds :{port} — killing it"
            )
            _sh(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    f"Stop-Process -Id {held} -Force",
                ]
            )
        else:
            print(
                f"[restart] FAIL — :{port} is held by pid {held}, which is NOT a "
                "report_server process. Refusing to kill someone else's process."
            )
            return 1
    rc, out = _sh(["schtasks", "/Run", "/TN", TASK_NAME])
    print(f"[restart] schtasks /Run rc={rc} {out.strip()[:120]}")
    if not _wait_serving(port, wait_s):
        print(f"[restart] FAIL — nothing serving on 127.0.0.1:{port} after {wait_s}s")
        _print_status(_status(port))
        return 1
    after = _port_owner(port)
    print(f"[restart] serving pid after:  {after if after else '(unknown)'}")
    if before is not None and after == before:
        print(
            "[restart] FAIL — same pid is serving: the old process never died, so "
            "any code change is NOT live."
        )
        _print_status(_status(port))
        return 1
    st = _status(port)
    _print_status(st)
    if st["code_stale"]:
        # Reached only if report.py was edited DURING the restart, or the task
        # launches a different copy of the tree than the one just edited.
        print(
            "[restart] FAIL — the fresh process is still rendering older code than "
            "the files on disk (check the task's script path)."
        )
        return 1
    return 0 if st["serving"] else 1


def cmd_ensure(port):
    """Watchdog body: silent when healthy, restart + report when not."""
    if _probe(f"http://127.0.0.1:{port}/healthz")[0] == 200:
        return 0
    print(f"[ensure] not serving on port {port} — restarting")
    return cmd_restart(port)


def cmd_install_task(port):
    """Register the ONSTART server task AND the every-N-min ensure watchdog.

    ONSTART alone is why the dashboard stayed dark: the process was terminated
    and nothing re-ran it short of a reboot. The watchdog is a no-op when the
    server answers, so it costs one HTTP probe per interval.
    """
    if os.name != "nt":
        print("[install-task] Windows-only (schtasks)")
        return 2
    me = os.path.abspath(__file__)
    rc1, out1 = _sh(
        [
            "schtasks",
            "/Create",
            "/F",
            "/TN",
            TASK_NAME,
            "/SC",
            "ONSTART",
            "/RU",
            os.environ.get("USERNAME", "acheng"),
            "/RL",
            "LIMITED",
            "/TR",
            f'"{_PYTHONW}" "{me}" --host 0.0.0.0 --port {port}',
        ]
    )
    print(f"[install-task] {TASK_NAME} rc={rc1} {out1.strip()[:120]}")
    rc2, out2 = _sh(
        [
            "schtasks",
            "/Create",
            "/F",
            "/TN",
            WATCH_TASK_NAME,
            "/SC",
            "MINUTE",
            "/MO",
            str(WATCH_EVERY_MIN),
            "/RU",
            os.environ.get("USERNAME", "acheng"),
            "/RL",
            "LIMITED",
            "/TR",
            f'"{_PYTHON}" "{me}" ensure --port {port}',
        ]
    )
    print(
        f"[install-task] {WATCH_TASK_NAME} (every {WATCH_EVERY_MIN}min) rc={rc2} {out2.strip()[:120]}"
    )
    if not _firewall_open():
        print(
            f"[install-task] firewall rule {FIREWALL_RULE} missing — see report_server_setup.md step 2"
        )
    return 0 if rc1 == 0 and rc2 == 0 else 1


def main(argv):
    ops = {
        "status": cmd_status,
        "restart": cmd_restart,
        "ensure": cmd_ensure,
        "install-task": cmd_install_task,
    }
    if argv and argv[0] in ops:
        op = argv[0]
        ap = argparse.ArgumentParser(prog=f"report_server.py {op}")
        ap.add_argument("--port", type=int, default=8080)
        a = ap.parse_args(argv[1:])
        return ops[op](a.port)

    ap = argparse.ArgumentParser(description="Serve SystemTest reports live over HTTP.")
    ap.add_argument(
        "--host",
        default="0.0.0.0",
        help="bind address (0.0.0.0 = LAN, 127.0.0.1 = localhost)",
    )
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument(
        "--cache",
        type=float,
        default=30.0,
        help="per-release cache TTL seconds (default 30)",
    )
    ap.add_argument(
        "--top",
        type=int,
        default=10,
        help="cap for large tables (passed to build_report)",
    )
    a = ap.parse_args(argv)

    global _CACHE_TTL, _TOP
    _CACHE_TTL = a.cache
    _PAGES.ttl = a.cache
    _PAGES.start_warmer(interval=10.0)
    _TOP = a.top

    httpd = ThreadingHTTPServer((a.host, a.port), Handler)
    print(
        f"[report-server] serving on http://{a.host}:{a.port}  (cache {a.cache}s, top {a.top})"
    )
    print(f"[report-server]   index    http://{a.host}:{a.port}/")
    print(f"[report-server]   report   http://{a.host}:{a.port}/report/140")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[report-server] stopping")
        httpd.shutdown()
    return 0


if __name__ == "__main__":
    # Under pythonw.exe (how the boot task runs it) there is no console, so
    # sys.stdout/stderr are None — wrapping .buffer would AttributeError and exit
    # the server before it ever binds. Only wrap a real stdout.
    if sys.stdout is not None:
        sys.stdout = io.TextIOWrapper(
            sys.stdout.buffer, encoding="utf-8", errors="replace"
        )
    else:
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
