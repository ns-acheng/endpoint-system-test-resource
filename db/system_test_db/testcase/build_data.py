"""Build the data of the /testcase page: one record per test id, one block per OS (the shape of cases.json).

    python db/system_test_db/testcase/build_data.py --base <newest snapshot payload, json> [--out cases.json]

No workbook is read any more (2026-12-03). The base is the payload of the newest row of testcase_snapshot; this module copies it and
updates only what main knows: a case whose test is now on main becomes done (apply_main_ready). A hand edit lives in testcase_manual
and is laid over the snapshot when the page is served, so it never enters a snapshot. OS keys: "win", "mac" (SHEETS).
"""

import argparse
import copy
import json
import os
import re
import sys
from datetime import datetime, timezone

MAIN_READY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main_ready.json")
FINALS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "release_finals.json")
SHEETS = {"win": "Windows_System_Test_Plan", "mac": "Mac_System_Test_Plan"}
# The OS blocks a case can carry. SHEETS is only the two workbooks the history was read from; Linux cases are made through the API
# (the page shows a Linux column from the first case that has a linux block, see oses_of).
OS_KEYS = ("win", "mac", "linux")


def oses_of(cases):
    """The OS columns of a page: win and mac always, any later OS (linux) once a case has a block for it, in OS_KEYS order."""
    present = {k for c in cases for k in c.get("os", {})}
    return [o for o in OS_KEYS if o in SHEETS or o in present] + sorted(present - set(OS_KEYS))
COLUMNS = ["Test Item", "Category", "Status", "Execution Steps", "Pass Criteria", "Failure Impact",
           "IMF/Escalation Correlation", "Source", "Owner"]
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+$")  # STRESS-01, and STRESS-02-FLOODING (a real row of the Mac sheet)

# The Status word -> where the case is in its life. This is an assumption of the prototype page, shown in its legend:
# plan = only a spec row; dev = being built or built but not yet in the online set; online = automated and run.
LIFECYCLE = {
    "spec-only": "plan", "planned": "plan", "more info": "plan", "": "plan",
    "automated-in-progress": "dev", "in-progress": "dev", "implemented": "dev",
    "automated-done": "online", "automated (win/mac)": "online",
    "unsupported": "unsupported",  # the case cannot run on this OS and never will: not a case to do
}


def lifecycle(status):
    word = (status or "").strip().lower()
    if word in LIFECYCLE:
        return LIFECYCLE[word]
    for key, life in LIFECYCLE.items():  # "implemented; live PASS on QA tenant ..." starts with a known word
        if key and word.startswith(key):
            return life
    return "plan"  # prose in the Status cell (a shifted row): shown as plan, the raw text stays in `status`


def raw(v):
    """A cell as the workbook holds it, only stripped: the API answers the Excel content, so a lone ';' stays a ';'."""
    return "" if v is None else str(v).strip()


def cell(v):
    text = "" if v is None else str(v).strip()
    return "" if re.fullmatch(r"[;,.\s]*", text) else text  # a lone ";" in a cell is a typo, not a value




def created_for(case_id, first_seen, finals, now):
    """When a case was created: the first workbook commit with its row, or `now` for a case that is not in the workbook
    (first seen today). No clamp: an old case keeps its real first-seen time (2026-12-05, was clamped to the R144 final)."""
    return first_seen.get(case_id) or now


FLOOR_DATE = datetime(2026, 8, 20, tzinfo=timezone.utc)  # the person's order (2026-12-05): a case whose real date is lost (already in the oldest
# commit of the workbook history) is dated 2026-08-20, the day before the R141 final report, so it belongs to R141


def ordered_finals(finals):
    """The final-report times that are in release order. R140's final was built after the fact (2026-11-20, later than R141's), so it is
    left out: a time before the R141 final then reads R141, the first release we have a real final report for."""
    return {n: t for n, t in finals.items() if all(finals[m] >= t for m in finals if m > n)}


def created_in(when, finals, floor=False):
    """The release label of a time, one rule for every case and for the Released column: plain R<n> by the release rule
    (release_of). A case whose real date is lost (`floor`) is taken as FLOOR_DATE, so it reads R141."""
    return f"R{release_of(FLOOR_DATE if floor else when, finals)}"


def release_of(when, finals):
    """The release a case was automated in, by the rule: before the first R144-final report it is R144, before the first
    R143-final report it is R143, and so on downwards; after the newest final report it is the release after it
    (R145 while 144 is the newest final; when R145-final exists, a later case is R146).

    `finals` is {release number: time of its first final report}; only the finals in release order count (ordered_finals).
    Start at the newest final; while the case turned done before the final of the release below, step down."""
    finals = ordered_finals(finals)
    nums = sorted(finals)
    newest = nums[-1]
    if when >= finals[newest]:
        return newest + 1
    rel = newest
    for n in reversed(nums[:-1]):
        if when < finals[n]:
            rel = n
        else:
            break
    return rel


def refresh_finals():
    """Rewrite release_finals.json from the results DB (needs the DB settings of dbconn.py on this machine)."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    import dbconn

    cur = dbconn.connect().cursor()
    cur.execute("select label, created_at from release where label ~ '^release-[0-9]+-final$' order by ordinal")
    finals = {re.search(r"\d+", lab).group(): ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") for lab, ts in cur.fetchall()}
    with open(FINALS, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"source": "results DB, table release, created_at of the row release-<N>-final; written by build_data.py --refresh-finals",
                   "finals": finals}, fh, indent=2)
        fh.write("\n")
    print("release_finals.json:", finals)

def apply_main_ready(cases, finals, ready=None):
    """A test on main is the truth about "done": the workbook Status lags behind the code. For every (case, OS) that has a test
    on main (main_ready.json) the case is done from the commit date of the first main commit that carries the test, and the
    release is taken from that date by the same rule. Returns how many cells changed state or date."""
    if ready is None:
        if not os.path.exists(MAIN_READY):
            return 0
        ready = json.load(open(MAIN_READY, encoding="utf-8"))["ready"]
    by_id = {c["id"]: c for c in cases}
    changed = 0
    for key, r in ready.items():
        rec = by_id.get(r["id"])
        if not rec:  # code on main with no spec row of any OS (the MU-01..08 suites): shown, so the page never hides what GRS holds
            empty = {c: "" for c in COLUMNS}
            empty.update({"Test Item": r["test"], "Status": "(no row in the workbook)", "life": "plan", "released": ""})
            rec = {"id": r["id"], "family": r["id"].split("-")[0], "os": {r["os"]: empty}, "title": r["test"], "category": "(no spec row: found in the tests on main)"}
            cases.append(rec)
            by_id[r["id"]] = rec
        block = rec["os"].get(r["os"])
        if block is None:  # a test for an OS the workbook has no row for: show it with the fields of the case's other row
            other = next(iter(rec["os"].values()))
            block = dict(other)
            block.update({"Status": "(no row for this OS)", "Owner": other.get("Owner", ""), "plan_only": ""})
            rec["os"][r["os"]] = block
        when = datetime.fromisoformat(r["date"]).astimezone(timezone.utc)
        was = (block["life"], block.get("done_on", ""))
        block["life"] = "online"
        block["released"] = created_in(when, finals)
        block["done_on"] = f"{when:%Y-%m-%d}"
        block["ready_on"] = f"{when:%Y-%m-%d}"
        block["ready_at"] = when.isoformat(timespec="seconds")  # the exact commit time: the case's creation time when it is on main
        block["ready_commit"] = r["commit"]
        block["ready_test"] = r["test"]
        block["or_earlier"] = False
        block["released_note"] = f"ready on main {when:%Y-%m-%d} (commit {r['commit']}, {r['test']})"
        block.pop("plan_only", None) if block.get("plan_only") == "" else None
        changed += 1 if was != (block["life"], block["done_on"]) else 0
    return changed



def move_linux_blocks(cases):
    """A snapshot is copied forward as it is, so the five Linux tests stored as Windows blocks before trace_main knew the Linux OS
    (CFG-13, DNS-03, IPC-02, NET-08, STRESS-30) would stay Windows for ever. A non-Linux block whose test on main is a `_linux` function
    moves to the case's `linux` block (an existing `linux` block wins); a case keeps its other blocks."""
    for rec in cases:
        for k in [k for k, b in rec["os"].items() if k != "linux" and str(b.get("ready_test", "")).endswith("_linux")]:
            blk = rec["os"].pop(k)
            rec["os"].setdefault("linux", blk)
    return cases


def build_payload(finals, ready=None, created_known=None, base=None, spec_seen=None):
    """Everything the page needs. No workbook is read (2026-12-03: the spec lives in the database): the cases of `base`, the payload
    of the newest snapshot, are copied as they are, and only one thing is updated from main: a case whose test is now on main becomes
    done, with its done date and release (apply_main_ready); a test on main with no case yet is added.

    `finals` = {release number: time of its first final report}; `ready` = {"<id>|<os>": {...}} of tests on main (None = main_ready.json);
    `base` = the newest snapshot payload (required)."""
    if not base or not base.get("cases"):
        raise ValueError("build_payload needs the newest snapshot as `base`; there is no workbook to start from")
    cases, skipped, added, first_seen = copy.deepcopy(base["cases"]), {}, [], {}
    cases = move_linux_blocks(cases)
    moved = apply_main_ready(cases, finals, ready)
    now, known, created_new = datetime.now(timezone.utc), created_known or {}, {}
    spec_seen = spec_seen or {}
    for rec in cases:
        # One creation time per case (2026-12-05, the person's order: one rule, plain R<n> labels): the earliest of
        # the first workbook commit that held the case's row (spec_seen; a row already in the oldest commit is only known to be older,
        # so floor) and the day its test first reached main. A case with neither (made through the API) keeps the time it was stored with.
        # The label is always computed from the time, never stored on its own, so every label follows the one rule.
        cands = []
        seen = spec_seen.get(rec["id"])
        if seen:
            cands.append((seen[0], bool(seen[1])))
        arrived = [datetime.fromisoformat(b["ready_at"]) for b in rec["os"].values() if b.get("ready_at")]
        if arrived:
            cands.append((min(arrived).astimezone(timezone.utc), False))
        if cands:
            when, floor = min(cands, key=lambda c: c[0])
        else:
            floor = False
            when = known.get(rec["id"]) or (datetime.fromisoformat(rec["created"]) if rec.get("created") else None)
            if when is None:
                when = created_new[rec["id"]] = created_for(rec["id"], first_seen, finals, now)
        if floor:
            when = FLOOR_DATE
        rec["created"] = when.astimezone(timezone.utc).isoformat(timespec="seconds")
        rec["created_in"] = created_in(when.astimezone(timezone.utc), finals, floor)
    payload = {"oses": oses_of(cases), "cases": cases, "finals": {str(n): t.isoformat(timespec="seconds") for n, t in finals.items()}}
    return payload, {"skipped": skipped, "plan_only_added": added, "from_main": moved, "created_new": created_new}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="json file: the payload of the newest snapshot (the cases to start from)")
    ap.add_argument("--refresh-finals", action="store_true", help="first re-read the final-report times from the results DB")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases.json"))
    a = ap.parse_args()
    if a.refresh_finals:
        refresh_finals()
    with open(FINALS, encoding="utf-8") as fh:
        meta = json.load(fh)
    finals = {int(n): datetime.fromisoformat(v.replace("Z", "+00:00")) for n, v in meta["finals"].items()}
    with open(a.base, encoding="utf-8") as fh:
        base = json.load(fh)
    payload, info = build_payload(finals, base=base)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    print(f"{len(payload['cases'])} cases -> {a.out}; {info}")


if __name__ == "__main__":
    main()
