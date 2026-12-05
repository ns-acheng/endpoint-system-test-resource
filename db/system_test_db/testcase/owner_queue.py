"""The work queue of the cases that are not automated yet: one fixed order, agents take the next one in line.

    python db/system_test_db/testcase/owner_queue.py seed PLAN_LIST.md           # dry run: prints the order
    python db/system_test_db/testcase/owner_queue.py seed PLAN_LIST.md --apply   # writes table case_queue (a new row only; a row that exists keeps its state)
    python db/system_test_db/testcase/owner_queue.py page                        # writes owner.html, the page served at /testcase-owner

A row is one merged plan item (several case ids that one test covers), seeded from the plan table (`| merged id | platform | score | days |
title | plan cases | state |`). The order is fixed when a row is seeded: score high to low, then estimated days low to high, then the id; it never
moves afterwards, so an agent that takes "the next one" and an agent that reads the page see the same line. The seeded state text is kept
as a note only: nothing is claimed in progress from it.

A row leaves the table when it is done: the agent marks it (API), or the case data says so (every plan case of the row has an online block
on the row's OS). A row whose cases are all marked wrong spec on its OS is aborted (state abort, held by nobody) and stays on the page.
The page and the API show the rows still open and the aborted ones. Nothing links to the page.
"""

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

DDL = """
CREATE TABLE IF NOT EXISTS case_queue (
    item_id    TEXT PRIMARY KEY,
    rank       INTEGER NOT NULL,
    platform   TEXT NOT NULL,
    cases      TEXT NOT NULL,
    title      TEXT NOT NULL,
    score      INTEGER NOT NULL,
    days       REAL NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    state      TEXT NOT NULL DEFAULT 'undone',
    owner      TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    held_by    TEXT NOT NULL DEFAULT ''
);
ALTER TABLE case_queue ADD COLUMN IF NOT EXISTS held_by TEXT NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS case_queue_log (
    id      SERIAL PRIMARY KEY,
    at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    who     TEXT NOT NULL,
    action  TEXT NOT NULL,
    item_id TEXT NOT NULL
);
"""
COLS = ("item_id", "rank", "platform", "cases", "title", "score", "days", "note", "state", "owner", "updated_at")
SELECT = "select " + ", ".join(COLS) + " from case_queue"
STATES = ("undone", "in_progress", "done", "abort")


class QueueError(ValueError):
    """A request the API refuses; the text goes back to the caller (400, 403 or 404 by .code)."""

    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def parse_plan(md):
    """[(id, platform, score, days, title, [case ids], state text)] from the plan table, in file order."""
    rows = []
    for line in md.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 7 and re.fullmatch(r"M[MW]\d?-?\d+", cells[0]) and cells[2].isdigit():
            rows.append((cells[0], cells[1], int(cells[2]), float(cells[3]), cells[4], [c.strip() for c in cells[5].split(",") if c.strip()], cells[6]))
    return rows


def order(rows):
    """The fixed order: score high to low, estimated days low to high, then the id."""
    return sorted(rows, key=lambda r: (-r[2], r[3], r[0]))


def seed(conn, rows):
    """Insert the rows in order; a row that is already there keeps everything it has. Returns how many were new."""
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute("select coalesce(max(rank), 0) from case_queue")
    top = cur.fetchone()[0]
    new = 0
    for item_id, platform, score, days, title, cases, state in order(rows):
        cur.execute("select 1 from case_queue where item_id = %s", (item_id,))
        if cur.fetchone():
            continue
        top += 1
        new += 1
        cur.execute(
            "insert into case_queue (item_id, rank, platform, cases, title, score, days, note) values (%s,%s,%s,%s,%s,%s,%s,%s)",
            (item_id, top, platform, ", ".join(cases), title, score, days, f"plan state when seeded: {state}"),
        )
    conn.commit()
    return new


def sync_cases(conn, payload):
    """Make the queue follow /testcase, the single source of the case list. Runs on every read and claim and after every change of the page.

    1. A plan case that is not on the page (never added, hidden or purged) is dropped from its row; a row left with no case is closed.
    2. A case on the page that is not automated on an OS (no block of that OS, or a block that is not online or invalid) and that no row
       covers for that OS gets a row of its own `<ID>:<os>`, after the plan rows (no plan score for it: score 0, days 0).
    A case whose every block is invalid counts as gone. Returns {"dropped": n, "closed": n, "added": n}."""
    out = {"dropped": 0, "closed": 0, "added": 0}
    if not payload:
        return out
    by_all = {c["id"]: c for c in payload["cases"]}
    by_id = {i: c for i, c in by_all.items() if any(b.get("life") != "invalid" for b in c["os"].values())}  # not a wrong spec on every OS
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute("select pg_advisory_xact_lock(7731)")
    cur.execute("select item_id, platform, cases, state, owner, note from case_queue order by rank")
    covered = set()

    def block(cid, platform):
        return by_all[cid]["os"].get(platform) or {}

    for item_id, platform, cases, state, owner, note in cur.fetchall():
        ids = [c.strip() for c in cases.split(",") if c.strip()]
        covered.update((c, platform) for c in ids)
        if state == "done":
            continue
        present = [c for c in ids if c in by_all]
        if not present:  # every case of the row is gone from the page (never added, hidden or purged)
            cur.execute(
                "update case_queue set state = 'done', owner = '', held_by = '', updated_at = now(), note = %s where item_id = %s",
                (f"closed: {', '.join(ids)} no longer on /testcase", item_id),
            )
            _log(cur, "sync", "closed-case-gone", item_id)
            out["closed"] += 1
            continue
        wrong = [c for c in present if block(c, platform).get("life") == "invalid" or c not in by_id]
        todo = [c for c in present if c not in wrong and block(c, platform).get("life") != "online"]
        if todo:  # something is still to do: keep only the cases still to do; a row that was aborted comes back
            if todo != ids:
                cur.execute("update case_queue set cases = %s, updated_at = now() where item_id = %s", (", ".join(todo), item_id))
                out["dropped"] += len(ids) - len(todo)
            if state == "abort":
                back = "in_progress" if owner else "undone"
                cur.execute("update case_queue set state = %s, updated_at = now(), note = %s where item_id = %s", (back, note.split(" | ")[0], item_id))
                _log(cur, "sync", "abort-lifted", item_id)
        elif wrong and not any(block(c, platform).get("life") == "online" for c in present):  # every case left is a wrong spec: the row is aborted
            if state != "abort":
                cur.execute(
                    "update case_queue set state = 'abort', held_by = '', updated_at = now(), note = %s where item_id = %s",
                    (f"abort: {', '.join(wrong)} marked wrong spec", item_id),
                )
                _log(cur, "sync", "abort-wrong-spec", item_id)
                out["closed"] += 1
    cur.execute("select coalesce(max(rank), 0) from case_queue")
    top = cur.fetchone()[0]
    for cid in sorted(by_id, key=lambda s: (re.sub(r"\d+", "", s), int(re.sub(r"\D", "", s) or 0))):
        c = by_id[cid]
        for platform in ("win", "mac"):
            blk = c["os"].get(platform)
            if (cid, platform) in covered or (blk and blk.get("life") in ("online", "invalid")):
                continue
            top += 1
            item_id = f"{cid}:{platform}"
            note = "not in the plan: added from /testcase" + ("" if blk else f"; no {platform} block yet")
            cur.execute(
                "insert into case_queue (item_id, rank, platform, cases, title, score, days, note) values (%s,%s,%s,%s,%s,0,0,%s) on conflict do nothing",
                (item_id, top, platform, cid, ((blk or next(iter(c["os"].values()))).get("Test Item") or cid)[:200], note),
            )
            out["added"] += 1
    conn.commit()
    return out


def _row(r):
    d = dict(zip(COLS, r))
    d["status"] = {"undone": "undone", "in_progress": "in progress", "done": "done", "abort": "abort"}.get(d["state"], d["state"])
    d["cases"] = [c.strip() for c in d["cases"].split(",") if c.strip()]
    return d


def _closed_by_data(item, payload):
    """True when the case data says the row is over: every plan case has an online block on the row's OS."""
    if not payload:
        return False
    by_id = {c["id"]: c for c in payload["cases"]}
    blocks = [(by_id.get(cid) or {}).get("os", {}).get(item["platform"]) for cid in item["cases"]]
    if not blocks:
        return False
    return all(b and b.get("life") == "online" for b in blocks)


def open_items(conn, payload):
    """[row dicts] still open, in the fixed order (state undone or in progress, not closed by the case data)."""
    cur = conn.cursor()
    cur.execute("select to_regclass('case_queue') is not null")
    if not cur.fetchone()[0]:
        return []
    cur.execute(SELECT + " where state <> 'done' order by rank")
    return [i for i in map(_row, cur.fetchall()) if not _closed_by_data(i, payload)]


def _log(cur, who, action, item_id):
    cur.execute("insert into case_queue_log (who, action, item_id) values (%s,%s,%s)", (who, action, item_id))


def claim_next(conn, who, payload, platform=None):
    """Give `who` the first open undone row in the order (of one OS when `platform` is win or mac); the row `who` already holds is
    returned instead (one at a time). Returns (row dict, already_yours)."""
    if platform not in (None, "win", "mac"):
        raise QueueError("platform must be win or mac")
    cur = conn.cursor()
    cur.execute(DDL)
    mine = [i for i in open_items(conn, payload) if i["state"] == "in_progress" and i["owner"] == who]
    if mine:
        return mine[0], True
    skip = [i["item_id"] for i in open_items(conn, payload)]  # open rows, to tell the data-closed ones from them below
    cur.execute(SELECT + " where state = 'undone' order by rank")
    closed = [i["item_id"] for i in map(_row, cur.fetchall()) if _closed_by_data(i, payload)]
    cur.execute(
        "update case_queue set state = 'in_progress', owner = %s, updated_at = now() where item_id = ("
        "select item_id from case_queue where state = 'undone' and item_id <> all(%s) and (%s::text is null or platform = %s) "
        "order by rank limit 1 for update skip locked) returning " + ", ".join(COLS),
        (who, closed or [""], platform, platform),
    )
    got = cur.fetchone()
    if not got:
        conn.rollback()
        raise QueueError("nothing left in the queue" if not skip else "no undone row left (all are taken)", 404)
    row = _row(got)
    _log(cur, who, "next", row["item_id"])
    conn.commit()
    return row, False


def _owned(conn, item_id, who):
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute(SELECT + " where item_id = %s for update", (item_id.upper(),))
    got = cur.fetchone()
    if not got:
        raise QueueError(f"no queue row {item_id}", 404)
    row = _row(got)
    if row["state"] != "in_progress" or row["owner"] != who:
        raise QueueError(f"{row['item_id']} is {row['status']}" + (f" and held by {row['owner']}" if row["owner"] else "") + f"; only its holder ({row['owner'] or 'nobody'}) can change it", 403)
    return cur, row


def sync_external(conn, covered, who="klin"):
    """Rows whose plan cases are ALL on a branch of a colleague (`covered` = {(case id, os): branch}) are held by that colleague: state in
    progress, owner `who`, so `next` never hands them to an agent. A row held this way that is no longer covered (the branch is gone or
    lost the test) goes back to undone. A row an agent holds is never touched. Returns {"held": n, "released": n}."""
    cur = conn.cursor()
    cur.execute(DDL)
    marker = f"sync:{who}"
    cur.execute("select " + ", ".join(COLS) + ", held_by from case_queue where state <> 'done' order by rank")
    held = released = 0
    for raw in cur.fetchall():
        item, held_by = _row(raw[:-1]), raw[-1]
        branches = [covered.get((cid, item["platform"])) for cid in item["cases"]]
        all_covered = bool(branches) and all(branches)
        if item["state"] == "undone" and all_covered:
            cur.execute("update case_queue set state = 'in_progress', owner = %s, held_by = %s, updated_at = now() where item_id = %s", (who, marker, item["item_id"]))
            cur.execute("update case_queue set note = %s where item_id = %s", (f"{item['note'].split(' | ')[0]} | tests are on branch {', '.join(sorted(set(branches)))}", item["item_id"]))
            _log(cur, who, "held-by-branch", item["item_id"])
            held += 1
        elif held_by == marker and not all_covered:
            cur.execute("update case_queue set state = 'undone', owner = '', held_by = '', updated_at = now() where item_id = %s", (item["item_id"],))
            _log(cur, who, "released-branch-gone", item["item_id"])
            released += 1
    conn.commit()
    return {"held": held, "released": released}


def mark_done(conn, item_id, who):
    cur, row = _owned(conn, item_id, who)
    cur.execute("update case_queue set state = 'done', updated_at = now() where item_id = %s", (row["item_id"],))
    _log(cur, who, "done", row["item_id"])
    conn.commit()
    return row["item_id"]


def release(conn, item_id, who):
    cur, row = _owned(conn, item_id, who)
    cur.execute("update case_queue set state = 'undone', owner = '', held_by = '', updated_at = now() where item_id = %s", (row["item_id"],))
    _log(cur, who, "release", row["item_id"])
    conn.commit()
    return row["item_id"]


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Test case queue</title><style>
@CSS@
table.t{width:100%;border-collapse:collapse;font-size:14px}
table.t th{font-size:12px;text-transform:uppercase;letter-spacing:.5px;color:var(--muted);text-align:left;padding:6px 10px;border-bottom:1px solid var(--border)}
table.t td{padding:7px 10px;border-bottom:1px solid var(--border);vertical-align:top}
.st{font-weight:600}.st.ip{color:var(--warn)}.st.un{color:var(--muted)}.st.ab{color:#c084fc}
.note{font-size:13px;color:var(--muted);line-height:1.7}
</style></head><body><div class="topbar"><span class="logo">SystemTest</span><span class="tag">Test case queue</span></div>
<div class="page"><h1>Not automated yet, in the order to take them</h1>
<p class="muted" style="margin:4px 0 16px">Take the first undone row. A row leaves the table when it is done.</p>
<div id="app"><div class="card">Loading...</div></div></div><script>
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const when=t=>t?String(t).replace('T',' ').slice(0,16):'';
const OSNAME={win:'Windows',mac:'macOS'};
function section(os,items){
 const mine=items.filter(i=>i.platform===os);
 const rows=mine.map((i,n)=>`<tr><td>${n+1}</td><td class="idc">${esc(i.item_id)}</td><td>${esc(i.cases.join(', '))}</td><td>${esc(i.title)}</td>
  <td class="st ${i.state==='in_progress'?'ip':i.state==='abort'?'ab':'un'}">${esc(i.status)}</td><td>${esc(i.owner)}</td><td>${esc(when(i.updated_at))}</td><td class="note">${esc(i.note)}</td></tr>`).join('');
 return `<div class="card"><h2>${OSNAME[os]}</h2><div class="muted" style="margin-bottom:8px">${mine.filter(i=>i.state!=='abort').length} open &middot; ${mine.filter(i=>i.state==='in_progress').length} in progress &middot; ${mine.filter(i=>i.state==='abort').length} abort</div>
 <table class="t"><thead><tr><th>#</th><th>Item</th><th>Plan cases</th><th>Title</th><th>Status</th><th>Owner</th><th>Update time</th><th>Note</th></tr></thead><tbody>${rows}</tbody></table></div>`}
function draw(items){
 document.getElementById('app').innerHTML=section('win',items)+section('mac',items)+`
 <p class="note">Windows and macOS are separate lists with their own count. Order: score high to low, then estimated days low to high; fixed when a row was added. Agents: GET /api/testcase-owner, POST /api/testcase-owner/next[?platform=win|mac], POST /api/testcase-owner/{ITEM}/done, POST /api/testcase-owner/{ITEM}/release (header X-Editor = your agent name).</p>`}
function load(){fetch('/api/testcase-owner',{cache:'no-store'}).then(r=>r.json()).then(d=>draw(d.items)).catch(e=>{document.getElementById('app').innerHTML='<div class="card">Cannot read the queue: '+esc(e.message)+'</div>'})}
load();setInterval(load,60000);
</script></body></html>
"""


def build_page():
    sys.path.insert(0, HERE)
    import core

    return PAGE.replace("@CSS@", core.CSS)


def main_page():
    out = os.path.join(HERE, "owner.html")
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(build_page())
    print("wrote owner.html;", os.path.getsize(out) // 1024, "KB")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seed")
    s.add_argument("plan")
    s.add_argument("--apply", action="store_true")
    sub.add_parser("page")
    y = sub.add_parser("sync")
    y.add_argument("--grs-repo", required=True)
    y.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    if a.cmd == "sync":
        import trace_main

        covered = trace_main.external_branch_cases(a.grs_repo)
        print(f"{len(covered)} (case, OS) pairs on colleague branches")
        if not a.apply:
            print("dry run: nothing written (use --apply)")
            return 0
        sys.path.insert(0, os.path.join(HERE, ".."))
        import dbconn

        print(sync_external(dbconn.connect(), covered, "klin"))
        return 0
    if a.cmd == "page":
        out = os.path.join(HERE, "owner.html")
        with open(out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(build_page())
        print("wrote owner.html;", os.path.getsize(out) // 1024, "KB")
        return 0
    with open(a.plan, encoding="utf-8") as fh:
        rows = parse_plan(fh.read())
    ordered = order(rows)
    print(f"{len(rows)} plan rows")
    for n, r in enumerate(ordered[:12], 1):
        print(f"  {n:2d} {r[0]:8s} {r[1]:4s} score {r[2]} days {r[3]:<4} {', '.join(r[5])}")
    if not a.apply:
        print("dry run: nothing written (use --apply)")
        return 0
    sys.path.insert(0, os.path.join(HERE, ".."))
    import dbconn

    conn = dbconn.connect()
    print("new rows:", seed(conn, rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
