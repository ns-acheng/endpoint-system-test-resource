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


def not_mine(rec):
    """True for a case that does not belong on this queue: every block of it is owned by klin (Kenmin Lin) or is a Linux test (`_linux`).
    The /testcase page lists those cases; this queue is the owner's own todo list, so they are never queued, offered or kept (2026-12-21)."""
    blocks = list((rec.get("os") or {}).values())
    return bool(blocks) and all(
        str(b.get("Owner", "")).strip().lower().startswith("kenmin lin") or str(b.get("ready_test", "")).endswith("_linux") for b in blocks
    )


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
        if all(not_mine(by_all[c]) for c in present):  # klin's cases and Linux tests are on the page, not on this queue
            cur.execute(
                "update case_queue set state = 'done', owner = '', held_by = '', updated_at = now(), note = %s where item_id = %s",
                (f"closed: {', '.join(present)} belong to klin or are Linux tests, not on this queue", item_id),
            )
            _log(cur, "sync", "closed-not-mine", item_id)
            out["closed"] += 1
            continue
        unsup = [c for c in present if block(c, platform).get("life") == "unsupported"]  # cannot run on this OS: never a case to do there
        present = [c for c in present if c not in unsup]
        if not present:  # every case left on the row is unsupported on its OS: the row is over
            cur.execute(
                "update case_queue set state = 'done', owner = '', held_by = '', updated_at = now(), note = %s where item_id = %s",
                (f"closed: {', '.join(unsup)} unsupported on {platform}", item_id),
            )
            _log(cur, "sync", "closed-unsupported", item_id)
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
    # a row added from /testcase keeps the title it had when it was added (the function name, before the case had a spec row): follow the page
    cur.execute("select item_id, platform, cases, title from case_queue where state <> 'done' and note like 'not in the plan%'")
    for item_id, platform, cases, title in cur.fetchall():
        c = by_all.get(cases.strip())
        blk = (c or {}).get("os", {}).get(platform) or next(iter((c or {}).get("os", {}).values()), {})
        new = (blk.get("Test Item") or "")[:200]
        if new and new != title:
            cur.execute("update case_queue set title = %s where item_id = %s", (new, item_id))
    cur.execute("select coalesce(max(rank), 0) from case_queue")
    top = cur.fetchone()[0]
    for cid in sorted(by_id, key=lambda s: (re.sub(r"\d+", "", s), int(re.sub(r"\D", "", s) or 0))):
        c = by_id[cid]
        if not_mine(c):
            continue
        for platform in ("win", "mac"):
            blk = c["os"].get(platform)
            if (cid, platform) in covered or (blk and blk.get("life") in ("online", "invalid", "unsupported")):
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


# Families that belong to another team: not tracked in this queue (owner 2026-12-07).
UNTRACKED_FAMILIES = ("VDI", "UIR")


def tracked(item):
    """False for a row whose cases are all in an untracked family (VDI, UIR): it never shows on the page and is never handed out."""
    return not item["cases"] or any(cid.split("-")[0].upper() not in UNTRACKED_FAMILIES for cid in item["cases"])


def _online(payload, cid, os_name):
    for c in (payload or {}).get("cases", []):
        if c["id"] == cid:
            return ((c.get("os") or {}).get(os_name) or {}).get("life") == "online"
    return False


def win_done(item, payload):
    """True for a mac row whose every case is already automated (online block) on Windows: the mac port is the cheap next step."""
    return item["platform"] == "mac" and bool(item["cases"]) and all(_online(payload, cid, "win") for cid in item["cases"])


def mac_done(item, payload):
    """True for a Windows row whose every case is already automated (online block) on mac: the Windows port is the cheap next step."""
    return item["platform"] == "win" and bool(item["cases"]) and all(_online(payload, cid, "mac") for cid in item["cases"])


def win_stamp(item, payload, os_name="win"):
    """(release number, ready_at) of the newest Windows completion among the row's cases, e.g. (145, '2026-12-02T...'); (0, '') if none.
    Rows done on Windows in the newest release sort first."""
    best = (0, "")
    for c in (payload or {}).get("cases", []):
        if c["id"] in item["cases"]:
            w = (c.get("os") or {}).get(os_name) or {}
            rel = str(w.get("released") or "")
            stamp = (int(rel[1:]) if rel[1:].isdigit() else 0, w.get("ready_at") or "")
            best = max(best, stamp)
    return best


def _sort_key(i):
    """win-done mac rows first, newest Windows release first (R145 before R144 ...), then the newest ready time, then the rank."""
    rel, at = i.get("win_stamp") or i.get("mac_stamp") or (0, "")
    return (0 if (i.get("win_done") or i.get("mac_done")) else 1, -rel, _neg(at), i.get("rank", 0))


def _neg(text):
    """A sort key that puts the later ISO time first."""
    return tuple(-ord(ch) for ch in text)


def mac_behind(payload):
    """True while fewer cases are online on macOS than on Windows. The rule: a pick without a platform takes mac first until the two meet."""
    n = {"win": 0, "mac": 0}
    for c in (payload or {}).get("cases", []):
        for os_name in n:
            if ((c.get("os") or {}).get(os_name) or {}).get("life") == "online":
                n[os_name] += 1
    return n["mac"] < n["win"]


def pick_order(items, payload, platform=None):
    """The order an agent takes rows. Rank is the base; two rules sit on top of it (owner 2026-12-07):
    1. a mac row whose cases are all done on Windows comes before every other row of its OS (agents pick these first);
    2. a pick without a platform takes a mac row first while mac is behind Windows."""
    mac_first = platform is None and mac_behind(payload)
    return sorted(items, key=lambda i: (0 if (mac_first and i["platform"] == "mac") else 1,) + _sort_key(i))


def open_items(conn, payload):
    """[row dicts] still open (state undone or in progress, not closed by the case data), in the order agents take them: the fixed
    rank, with the mac rows that are already done on Windows moved up (`win_done` is set on them)."""
    cur = conn.cursor()
    cur.execute("select to_regclass('case_queue') is not null")
    if not cur.fetchone()[0]:
        return []
    cur.execute(SELECT.replace("select ", "select rank, ", 1) + " where state <> 'done' order by rank")
    items = []
    for r in cur.fetchall():
        i = _row(r[1:])
        i["rank"] = r[0]
        if tracked(i) and not _closed_by_data(i, payload):
            i["win_done"] = win_done(i, payload)
            i["mac_done"] = mac_done(i, payload)
            if i["win_done"]:
                i["win_stamp"] = win_stamp(i, payload)
            if i["mac_done"]:
                i["mac_stamp"] = win_stamp(i, payload, "mac")
            items.append(i)
    return sorted(items, key=_sort_key)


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
    open_now = open_items(conn, payload)
    skip = [i["item_id"] for i in open_now]  # open rows, to tell the data-closed ones from the taken ones
    cur.execute("select item_id from case_queue where state = 'undone' order by rank for update skip locked")
    free = {r[0] for r in cur.fetchall()}
    cands = [i for i in open_now if i["item_id"] in free and (platform is None or i["platform"] == platform)]
    got = None
    for item in pick_order(cands, payload, platform):
        cur.execute(
            "update case_queue set state = 'in_progress', owner = %s, updated_at = now() where item_id = %s and state = 'undone' returning "
            + ", ".join(COLS),
            (who, item["item_id"]),
        )
        got = cur.fetchone()
        if got:
            break
    if not got:
        conn.rollback()
        raise QueueError("nothing left in the queue" if not skip else "no undone row left (all are taken)", 404)
    row = _row(got)
    _log(cur, who, "next", row["item_id"])
    conn.commit()
    return row, False


def take(conn, item_id, who, payload):
    """Give `who` one named row (the case is already chosen, e.g. a branch exists). Same one-at-a-time rule as claim_next: a holder of
    another row is refused; the row it already holds comes back. Only an undone, tracked row that the case data has not closed can be taken."""
    cur = conn.cursor()
    cur.execute(DDL)
    mine = [i for i in open_items(conn, payload) if i["state"] == "in_progress" and i["owner"] == who]
    if mine:
        if mine[0]["item_id"].upper() == item_id.upper():
            return mine[0], True
        raise QueueError(f"{who} already holds {mine[0]['item_id']}; mark it done or release it first", 409)
    # case-blind on BOTH sides: a seeded id is "STRESS-21:mac" (lowercase platform), so upper() on the argument alone never matched it
    cur.execute(SELECT + " where upper(item_id) = upper(%s) for update", (item_id,))
    got = cur.fetchone()
    if not got:
        raise QueueError(f"no queue row {item_id}", 404)
    row = _row(got)
    if not tracked(row) or _closed_by_data(row, payload):
        raise QueueError(f"{row['item_id']} is not open (closed by the case data or not tracked here)", 409)
    if row["state"] != "undone":
        raise QueueError(f"{row['item_id']} is {row['status']}" + (f" and held by {row['owner']}" if row["owner"] else ""), 409)
    cur.execute("update case_queue set state = 'in_progress', owner = %s, updated_at = now() where item_id = %s returning " + ", ".join(COLS), (who, row["item_id"]))
    row = _row(cur.fetchone())
    _log(cur, who, "take", row["item_id"])
    conn.commit()
    return row, False


def _owned(conn, item_id, who):
    cur = conn.cursor()
    cur.execute(DDL)
    # case-blind on BOTH sides: a seeded id is "STRESS-21:mac" (lowercase platform), so upper() on the argument alone never matched it
    cur.execute(SELECT + " where upper(item_id) = upper(%s) for update", (item_id,))
    got = cur.fetchone()
    if not got:
        raise QueueError(f"no queue row {item_id}", 404)
    row = _row(got)
    if row["state"] != "in_progress" or row["owner"] != who:
        if row["state"] == "undone":  # nobody holds it: the caller skipped `take`, so say what to do, not who may not
            raise QueueError(f"{row['item_id']} is undone and nobody holds it; take it first (POST /api/testcase-owner/{row['item_id']}/take), then done or release", 403)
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
 const rows=mine.map((i,n)=>`<tr><td>${n+1}</td><td class="idc">${esc(i.item_id)}</td><td>${esc(i.cases.join(', '))}${i.win_done?'<br><span class="st ip">(Win done)</span>':''}${i.mac_done?'<br><span class="st ip">(Mac done)</span>':''}</td><td>${esc(i.title)}</td>
  <td class="st ${i.state==='in_progress'?'ip':i.state==='abort'?'ab':'un'}">${esc(i.status)}</td><td>${esc(i.owner)}</td><td>${esc(when(i.updated_at))}</td><td class="note">${esc(i.note)}</td></tr>`).join('');
 return `<div class="card"><h2>${OSNAME[os]}</h2><div class="muted" style="margin-bottom:8px">${mine.filter(i=>i.state!=='abort').length} open &middot; ${mine.filter(i=>i.state==='in_progress').length} in progress &middot; ${mine.filter(i=>i.state==='abort').length} abort</div>
 <table class="t"><thead><tr><th>#</th><th>Item</th><th>Plan cases</th><th>Title</th><th>Status</th><th>Owner</th><th>Update time</th><th>Note</th></tr></thead><tbody>${rows}</tbody></table></div>`}
function draw(items){
 document.getElementById('app').innerHTML=section('win',items)+section('mac',items)+`
 <p class="note">Windows and macOS are separate lists with their own count. Order: a row whose other OS is already done comes first (mac rows marked Win done, Windows rows marked Mac done), the newest release (R145) at the very top; then score high to low, then estimated days low to high (fixed when a row was added). Rule: with no platform given, <b>next</b> takes macOS first until macOS has caught up with Windows. Agents: GET /api/testcase-owner, POST /api/testcase-owner/next[?platform=win|mac], POST /api/testcase-owner/{ITEM}/take, POST /api/testcase-owner/{ITEM}/done, POST /api/testcase-owner/{ITEM}/release (header X-Editor = your agent name).</p>`}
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
