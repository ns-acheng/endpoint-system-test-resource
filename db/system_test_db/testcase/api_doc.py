"""Write api.html, the /testcase/api page: the reference of the /api/testcase API (served next to /testcase).

    python db/system_test_db/testcase/api_doc.py

A page of its own, not a dialog: the text is long, and a dialog or a <pre> that is too small gets a scroll bar. Here every code
block wraps (pre-wrap, no overflow box), every table is fixed-layout with wrapping cells, so nothing on the page scrolls
sideways or inside a box.
"""

import html
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core  # noqa: E402

BASE = "http://10.136.218.74:8080"

CSS = """
.wrap{max-width:1760px;margin:0 auto;padding:28px 32px 60px}
.lead{font-size:16px;color:var(--muted);max-width:1300px;margin:6px 0 22px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;align-items:start}
.card{background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:18px 22px;min-width:0}
.card.full{grid-column:1/-1}
.card h3{font-size:17px;margin-bottom:8px;display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}
.m{font-family:'JetBrains Mono',Consolas,monospace;font-weight:700;font-size:13px;padding:2px 9px;border-radius:5px;border:1px solid}
.m.GET{color:#10b981;border-color:#10b981;background:rgba(16,185,129,.1)}.m.POST{color:#00c7e6;border-color:#00c7e6;background:rgba(0,199,230,.1)}
.m.PUT{color:#f59e0b;border-color:#f59e0b;background:rgba(245,158,11,.1)}.m.DELETE{color:#ef4444;border-color:#ef4444;background:rgba(239,68,68,.1)}
.path{font-family:'JetBrains Mono',Consolas,monospace;font-size:15px;color:var(--fg);overflow-wrap:anywhere}
.card p{font-size:15px;margin:6px 0;overflow-wrap:anywhere}
.card h4{font-size:12.5px;text-transform:uppercase;letter-spacing:.7px;color:var(--cyan);margin:14px 0 4px}
pre{background:var(--bg2);border:1px solid var(--border);border-radius:var(--radius-sm);padding:11px 14px;font-size:14px;line-height:1.5;
 white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;overflow:visible;margin:6px 0;font-family:'JetBrains Mono',Consolas,monospace}
table.t{border-collapse:collapse;width:100%;table-layout:fixed;font-size:14.5px}
table.t th{text-align:left;color:var(--cyan);font-size:12.5px;text-transform:uppercase;letter-spacing:.6px;padding:7px 10px;border-bottom:1px solid var(--border2)}
table.t td{padding:7px 10px;border-bottom:1px solid var(--border);vertical-align:top;overflow-wrap:anywhere;word-break:break-word}
table.t td:first-child{font-family:'JetBrains Mono',Consolas,monospace;color:var(--cyan)}
code{font-family:'JetBrains Mono',Consolas,monospace;font-size:.92em;color:var(--cyan);overflow-wrap:anywhere}
.note{border-left:3px solid var(--warn);background:var(--warn-bg);padding:9px 14px;border-radius:0 var(--radius-sm) var(--radius-sm) 0;font-size:15px;margin:8px 0}
"""

COLUMNS = [
    ("Test Item", "The title of the case.", "A tenant rule reaches the client, rule for rule"),
    ("Category", "Group of the case, shown as a column on the page.", "EPAIS / Policy Distribution"),
    ("Status", "Lifecycle word. <code>automated-done</code> or <code>automated (win/mac)</code> = Online; <code>automated-in-progress</code>, "
              "<code>in-progress</code>, <code>implemented</code> = Development; anything else (<code>spec-only</code>, <code>planned</code>, "
              "<code>more info</code>, blank) = Plan. The page badge and the Online / Development / Plan filter follow this word.",
     "spec-only"),
    ("Execution Steps", "Numbered steps, one action each. Line breaks are kept.", "1. Arm self-protection.\\n2. As a non-elevated user write to the folder."),
    ("Pass Criteria", "What the log, a counter or a file must show.", "Non-elevated access is denied; ..."),
    ("Failure Impact", "What breaks for the customer when the case fails.", "Policy files can be tampered with."),
    ("IMF/Escalation Correlation", "IMF or escalation ids the case guards against.", "-"),
    ("Source", "Where the case comes from (plan, ticket, review).", "MVP Test Plan E2E-36 to E2E-39"),
    ("Owner", "Who owns the case.", "Austin Cheng"),
]

ENDPOINTS = [
    {
        "m": "GET", "p": "/api/testcase",
        "what": "All cases: the newest snapshot (spec workbook, feature plans, tests on main) with the hand edits on top. One record per case id, one block per OS.",
        "q": [("os", "<code>win</code> or <code>mac</code>: only cases that have a block for that OS."),
              ("family", "The id prefix, for example <code>STRESS</code> or <code>EPAIS</code> (any case)."),
              ("life", "<code>online</code>, <code>dev</code>, <code>plan</code> or <code>invalid</code> (= wrong spec): cases with at least one block in that state."),
              ("created_in", "The release a case was created in: <code>145</code> (or <code>R145</code>) = new in release 145; <code>old</code> = <code>R141</code>."),
              ("created_after", "ISO date or time, <code>2026-11-21</code> or <code>2026-11-21T08:00:00+00:00</code>: cases created at or after it."),
              ("created_before", "ISO date or time: cases created before it. Both created_* can be combined for a window.")],
        "req": "",
        "res": '{"count": 1,\n "cases": [{"id": "EPAIS-28", "family": "EPAIS", "created": "2026-12-01T18:20:00+00:00", "created_in": "R145", "title": "Disabling EPAIS stops enforcement ...", "category": "EPAIS / Enable and Disable",\n   "os": {"win": {"Test Item": "...", "Status": "spec-only", "life": "plan", "Execution Steps": "1. ...", "...": "...",\n            "manual": "edited through the API by austin on 2026-12-01"}}}]}',
        "curl": f'curl "{BASE}/api/testcase?created_in=145"        (cases new in release 145)\n'
                f'curl "{BASE}/api/testcase?family=EPAIS&os=win&life=plan&created_after=2026-11-21"',
        "err": "404 when there is no snapshot yet.",
    },
    {
        "m": "GET", "p": "/api/testcase/{ID}",
        "what": "One case with every OS block. The id is not case sensitive.",
        "q": [], "req": "",
        "res": '{"id": "STRESS-01", "family": "STRESS", "title": "...", "category": "...", "os": {"win": {...}, "mac": {...}}}',
        "curl": f'curl "{BASE}/api/testcase/STRESS-01"',
        "err": "404 {\"error\": \"no case STRESS-99\"}.",
    },
    {
        "m": "GET", "p": "/api/testcase/manual",
        "what": "The hand edits themselves, not the merged cases: which cases were added or changed, which blocks are hidden, by whom and when.",
        "q": [], "req": "",
        "res": '{"edits": [{"id": "EPAIS-28", "os": "win", "fields": {"Status": "spec-only", "...": "..."}, "hidden": false,\n            "at": "2026-12-01 18:20:00+00:00", "by": "austin"}]}',
        "curl": f'curl "{BASE}/api/testcase/manual"',
        "err": "",
    },
    {
        "m": "POST", "p": "/api/testcase",
        "what": "Add a case, or add or change several OS blocks of one case in one call. Same as one PUT per OS.",
        "q": [], "req": '{"id": "IPC-02",\n "os": {"win": {"Test Item": "...", "Status": "spec-only", "Execution Steps": "1. ...", "Pass Criteria": "..."},\n        "mac": {"Test Item": "...", "Status": "spec-only"}}}',
        "res": '201 {"id": "IPC-02", "stored": {"win": {...the columns now held for win...}, "mac": {...}}}',
        "curl": f'curl -X POST {BASE}/api/testcase -H "X-Editor: your.name" -H "Content-Type: application/json" -d @case.json',
        "err": "400 when the id is not FAMILY-NUMBER, the OS is not win or mac, a column is unknown, a value is not a string or longer than 8000 characters.",
    },
    {
        "m": "PUT", "p": "/api/testcase/{ID}/{os}",
        "what": "Change the given columns of one OS block; the other columns stay. Two more keys are allowed: <code>released</code> (the release the OS block was automated in, for example R141) and <code>created_in</code> (the release the case was created in); both are a label <code>R</code> plus three digits, they feed the automation rate, and <code>created_in</code> belongs to the case, not to the OS. A block that does not exist yet is created (a case that does not exist yet is created too). "
                "A block with a changed Status gets its lifecycle (Online, Development, Plan) from the new word at once.",
        "q": [], "req": '{"Status": "automated-done", "Pass Criteria": "Disable stops enforcement and ..."}',
        "res": '{"id": "EPAIS-28", "os": "win", "stored": {"Status": "automated-done", "Pass Criteria": "..."}}',
        "curl": f'curl -X PUT {BASE}/api/testcase/EPAIS-28/win -H "X-Editor: your.name" -H "Content-Type: application/json" -d @columns.json',
        "err": "400 as for POST; 403 when the server needs a token and the X-Token header is missing or wrong.",
    },
    {
        "m": "DELETE", "p": "/api/testcase/{ID}/{os}",
        "what": "Take one OS block off the page. A row of the workbook or of a plan stays where it is; the page just does not show it. A case with no block left is gone from the list.",
        "q": [("purge=1", "Delete the hand edit itself instead: a hidden block comes back, a block that only the API made is gone for good.")],
        "req": "", "res": '{"hidden": ["STRESS-01", "mac"]}      (with ?purge=1: {"purged": 1})',
        "curl": f'curl -X DELETE "{BASE}/api/testcase/STRESS-01/mac" -H "X-Editor: your.name"',
        "err": "The same 400 and 403 as above.",
    },
    {
        "m": "POST", "p": "/api/testcase/{ID}/{os}/wrong-spec",
        "what": "Mark one OS block as a wrong spec (the path <code>/invalid</code> does the same): the case is wrong (steps or preconditions) and will not be done. Unlike a hide, the block and its id stay, so the id is never free for another case "
                "(no id conflict). The block gets <code>life: \"invalid\"</code>, <code>invalid: true</code> and the reason; the page and <code>?life=plan</code> lists no longer show it as a case to do, "
                "and the page shows it in purple as <b>wrong spec</b>; it is left out of the automation rate and the work queue shows its row as <code>abort</code>. DELETE on the same path takes the mark off again.",
        "q": [], "req": '{"reason": "steps and preconditions are wrong"}',
        "res": '{"invalid": ["UPGRADE-12", "win"], "reason": "steps and preconditions are wrong"}      (DELETE: {"valid": [...], "was_invalid": true})',
        "curl": f'curl -X POST {BASE}/api/testcase/UPGRADE-12/win/wrong-spec -H "X-Editor: your.name" -H "Content-Type: application/json" -d \'{{"reason": "..."}}\'',
        "err": "400 when the reason is missing or longer than 500 characters; otherwise as above.",
    },
]

CODES = [
    ("200 / 201", "Done. 201 only for POST."),
    ("400", "The request is wrong; <code>{\"error\": \"...\"}</code> says which part (id, OS, column, value, JSON, missing X-Editor)."),
    ("403", "The server has a token set and the X-Token header does not match."),
    ("404", "No such case (GET one case), no snapshot yet, or no such path."),
    ("413", "The body is larger than 64 KB."),
    ("500", "A server error; the details are in the server log, the answer carries no internals."),
]

BEHAVIOUR = [
    "An edit is stored in the results DB (table <code>testcase_manual</code>) and applied on top of the newest snapshot every time the page or the API is read, "
    "so it shows at once and survives the nightly snapshot. The spec workbook and the plan files are not changed.",
    "Every write is logged with name, action, case, OS, columns and time (table <code>testcase_manual_log</code>); <code>GET /api/testcase/manual</code> shows the current edits.",
    "Every case has <code>created</code> (UTC time) and <code>created_in</code> (the release). One rule for every case and for the Released column: the time is the earliest of the first workbook commit "
    "that held the case's row and the day its test first reached main (a case made through the API: when it was added); the label is <code>R&lt;n&gt;</code> by the release rule (R141 for a time before the R141 final report; R145 until the R145 final report exists). "
    "A row that was already in the oldest commit of the workbook history has a lost real date and is dated 2026-08-20, so it is R141. The label is computed from the time, never stored on its own.",
    "The answer is the Excel content: every column of every row of the Windows and Mac sheets is returned as the cell holds it (only stripped of surrounding spaces). "
    "Rows whose first cell is not a test id (the month separator rows) are not cases. Two kinds of block are not a sheet row and say so: Status <code>(no row for this OS)</code> "
    "is a test on main with no sheet row of that OS, and <code>plan_only</code> / <code>manual</code> mark a case from a feature plan or from an API edit.",
    "A block the API made or changed carries a line <code>API edit</code> in the page detail and a <code>manual</code> field in the JSON.",
    "The case id is stored in upper case; <code>os</code> is <code>win</code> or <code>mac</code> (a new OS is added in one place of the code, not per call).",
    "Columns are replaced as a whole value: to change one step, send the whole <code>Execution Steps</code> text again.",
    "Writes need the header <code>X-Editor: &lt;your name&gt;</code> (letters, digits, space . _ @ -, up to 40). The server may also be started with a token "
    "(<code>TESTCASE_API_TOKEN</code>); then send the same value in <code>X-Token</code>. Reads need nothing.",
]

EXAMPLE_PY = (
    "import json, urllib.request\n\n"
    f'url = "{BASE}/api/testcase/EPAIS-28/win"\n'
    'body = {"Status": "spec-only", "Execution Steps": "1. Enforcing endpoint: disable EPAIS from the tray.\\n2. ..."}\n'
    "req = urllib.request.Request(url, data=json.dumps(body).encode(), method=\"PUT\",\n"
    "                             headers={\"X-Editor\": \"your.name\", \"Content-Type\": \"application/json\"})\n"
    "print(urllib.request.urlopen(req).read().decode())"
)


def esc(s):
    return html.escape(s, quote=False)


def endpoint_card(e):
    q = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in e["q"])
    parts = [f'<div class="card"><h3><span class="m {e["m"]}">{e["m"]}</span><span class="path">{esc(e["p"])}</span></h3><p>{e["what"]}</p>']
    if q:
        parts.append(f'<h4>Query</h4><table class="t"><tr><th style="width:26%">Parameter</th><th>Meaning</th></tr>{q}</table>')
    if e["req"]:
        parts.append(f'<h4>Request body</h4><pre>{esc(e["req"])}</pre>')
    parts.append(f'<h4>Answer</h4><pre>{esc(e["res"])}</pre><h4>Example</h4><pre>{esc(e["curl"])}</pre>')
    if e["err"]:
        parts.append(f'<h4>Errors</h4><p>{e["err"]}</p>')
    parts.append("</div>")
    return "".join(parts)


def page():
    cols = "".join(f"<tr><td>{esc(n)}</td><td>{d}</td><td>{esc(x).replace(chr(92) + 'n', ' / ')}</td></tr>" for n, d, x in COLUMNS)
    codes = "".join(f"<tr><td>{c}</td><td>{d}</td></tr>" for c, d in CODES)
    beh = "".join(f"<li>{b}</li>" for b in BEHAVIOUR)
    body = (
        f'<div class="wrap"><h1>Test case API</h1><p class="lead">Read, add, change and hide test cases of the <a href="/testcase" style="color:var(--cyan)">/testcase</a> page. '
        f"Base address <code>{BASE}</code>. Every answer is JSON; every column of the spec is a field.</p>"
        '<div class="grid">'
        f'<div class="card full"><h3>How it works</h3><ul style="padding-left:22px;font-size:15px;line-height:1.7">{beh}</ul></div>'
        + "".join(endpoint_card(e) for e in ENDPOINTS)
        + f'<div class="card full"><h3>Columns you can set</h3><table class="t"><tr><th style="width:20%">Column</th><th>Meaning</th><th style="width:30%">Example</th></tr>{cols}</table>'
        '<div class="note">Any other key is refused with 400. The fields <code>life</code>, <code>released</code>, <code>ready_on</code> and the like come from the data, '
        "not from the caller (<code>created</code> is set by the server).</div></div>"
        f'<div class="card"><h3>Status codes</h3><table class="t"><tr><th style="width:24%">Code</th><th>Meaning</th></tr>{codes}</table></div>'
        f'<div class="card"><h3>Python example</h3><pre>{esc(EXAMPLE_PY)}</pre>'
        "<p>A JSON body that is a file (<code>-d @case.json</code>) avoids the quoting problems of a shell. On Windows use <code>curl.exe</code> in PowerShell.</p></div>"
        "</div></div>"
    )
    nav = core.NAV.format(links='<a href="/testcase">Test cases</a>')
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Test case API</title><link rel="icon" type="image/svg+xml" href="/favicon.svg">'
        '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">'
        f"<style>{bump(core.CSS + CSS)}</style></head><body>{nav}{body}</body></html>"
    )


def bump(css):
    """Every font-size one pixel larger, as on the /testcase page."""
    return re.sub(r"font-size:(\d+(?:\.\d+)?)px", lambda m: "font-size:%gpx" % (float(m.group(1)) + 1), css)


def main():
    out = os.path.join(HERE, "api.html")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page())
    print("wrote api.html;", os.path.getsize(out) // 1024, "KB")


if __name__ == "__main__":
    main()
