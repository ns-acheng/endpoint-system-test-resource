"""Read regression/system_test_all.xlsx and write cases.json: one record per test id, one block per OS.

    python db/system_test_db/testcase/build_data.py [--xlsx PATH] [--out cases.json]

Default input is `git show origin/main:regression/system_test_all.xlsx` of the repo that holds this file, so the data is the
merged spec, never a working copy. A sheet is an OS: Windows_System_Test_Plan -> "win", Mac_System_Test_Plan -> "mac"; a new OS
is one more entry in SHEETS. Rows whose first cell is not a test id (month stamps, notes) are skipped and counted.
"""

import argparse
import collections
import io
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

MAIN_READY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main_ready.json")
FINALS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "release_finals.json")
SHEETS = {"win": "Windows_System_Test_Plan", "mac": "Mac_System_Test_Plan"}
COLUMNS = ["Test Item", "Category", "Status", "Execution Steps", "Pass Criteria", "Failure Impact",
           "IMF/Escalation Correlation", "Source", "Owner"]
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+$")  # STRESS-01, and STRESS-02-FLOODING (a real row of the Mac sheet)

# The Status word -> where the case is in its life. This is an assumption of the prototype page, shown in its legend:
# plan = only a spec row; dev = being built or built but not yet in the online set; online = automated and run.
LIFECYCLE = {
    "spec-only": "plan", "planned": "plan", "more info": "plan", "": "plan",
    "automated-in-progress": "dev", "in-progress": "dev", "implemented": "dev",
    "automated-done": "online", "automated (win/mac)": "online",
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


def load_workbook(path):
    import openpyxl

    if path:
        return openpyxl.load_workbook(path, data_only=True)
    repo = os.path.dirname(os.path.abspath(__file__))
    raw = subprocess.run(["git", "-C", repo, "show", "origin/main:regression/system_test_all.xlsx"],
                         capture_output=True, check=True).stdout
    return openpyxl.load_workbook(io.BytesIO(raw), data_only=True)


def build(wb):
    cases, skipped = collections.OrderedDict(), collections.Counter()
    for os_key, sheet in SHEETS.items():
        rows = list(wb[sheet].iter_rows(values_only=True))
        head = [cell(h) for h in rows[0]]
        idx = {c: head.index(c) for c in COLUMNS if c in head}
        for r in rows[1:]:
            tid = cell(r[0])
            if not tid:
                continue
            if not ID_RE.match(tid):
                skipped[os_key] += 1
                continue
            rec = cases.setdefault(tid, {"id": tid, "family": tid.split("-")[0], "os": {}})
            block = {c: raw(r[i]) for c, i in idx.items()}
            block["life"] = lifecycle(block.get("Status", ""))
            rec["os"][os_key] = block
    out = list(cases.values())
    for rec in out:
        first = next(iter(rec["os"].values()))
        rec["title"] = first.get("Test Item", "")
        rec["category"] = first.get("Category", "")
    return out, dict(skipped)

# Cases that exist in a feature plan but not (yet) as a row of the spec workbook. They are shown as spec-only, with where they come from.
EXTRA_PLANS = [("nplans/sysplan-nplan-4237.xlsx", "SYSPLAN", "sysplan NPLAN-4237")]


def add_extras(cases, load_blob):
    """Append plan-only cases (ids not already a spec row); returns the list of ids added."""
    import openpyxl

    have = {c["id"]: c for c in cases}
    added = []
    for path, sheet, label in EXTRA_PLANS:
        wb = openpyxl.load_workbook(io.BytesIO(load_blob(path)), data_only=True)
        rows = list(wb[sheet].iter_rows(values_only=True))
        head = [cell(h) for h in rows[0]]
        for r in rows[1:]:
            tid = cell(r[0])
            if not ID_RE.match(tid) or tid in have:
                continue
            get = lambda name: raw(r[head.index(name)]) if name in head else ""
            cat = get("Category")
            os_key = "mac" if "macos" in cat.lower() else "win"
            block = {c: get(c) for c in COLUMNS}
            block.update({"Status": "spec-only", "Owner": "", "Source": label, "life": "plan", "released": "", "plan_only": label})
            rec = {"id": tid, "family": tid.split("-")[0], "os": {os_key: block}, "title": block["Test Item"], "category": cat}
            cases.append(rec); have[tid] = rec; added.append(tid)
    return added


def _blob_from_git(path):
    repo = _git_repo()
    return subprocess.run(["git", "-C", repo, "show", "origin/main:" + path], capture_output=True, check=True).stdout



def _git_repo():
    return os.path.dirname(os.path.abspath(__file__))


def workbook_history(sheets=SHEETS):
    """(done, seen): done = {(test id, os): (first commit time in UTC, is_oldest_commit)} -- when the workbook first held the case
    as done; seen = {test id: time of the first commit that has a row of the id}.

    Walks every commit of regression/system_test_all.xlsx oldest to newest and keeps the first one in which the case's
    Status is a done word (lifecycle() == "online"). The history starts at its oldest commit; a case already done there
    is only known to be done by then, so the flag is_oldest_commit marks it (shown as "R143 or earlier")."""
    import openpyxl

    repo = _git_repo()
    log = subprocess.run(["git", "-C", repo, "log", "--reverse", "--format=%H %aI", "origin/main", "--", ":(top)regression/system_test_all.xlsx"],
                         capture_output=True, text=True, check=True).stdout.splitlines()
    commits = [l.split() for l in log if l.strip()]
    first, first_seen, seen = {}, {}, 0
    for sha, iso in commits:
        raw = subprocess.run(["git", "-C", repo, "show", f"{sha}:regression/system_test_all.xlsx"], capture_output=True).stdout
        try:
            wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except Exception:
            continue
        when = datetime.fromisoformat(iso).astimezone(timezone.utc)
        for os_key, sheet in sheets.items():
            if sheet not in wb.sheetnames:
                continue
            rows = wb[sheet].iter_rows(values_only=True)
            head = [cell(h) for h in next(rows, [])]
            if "Status" not in head:
                continue
            si = head.index("Status")
            for r in rows:
                tid = cell(r[0])
                if ID_RE.match(tid):
                    first_seen.setdefault(tid, when)
                if ID_RE.match(tid) and lifecycle(cell(r[si])) == "online" and (tid, os_key) not in first:
                    first[(tid, os_key)] = (when, seen == 0)
        seen += 1
    return first, first_seen


def done_since(sheets=SHEETS):
    """Only the `done` half of workbook_history()."""
    return workbook_history(sheets)[0]


OLD_CASES_AS_OF = 144  # every case that existed at this release's final report counts as created at that report


def created_for(case_id, first_seen, finals, now):
    """When a case was created: the first workbook commit with its row (or `now` for a case that is not in the workbook,
    i.e. first seen today), but never earlier than the R144-final report: older cases all count as created at that report."""
    base = finals[OLD_CASES_AS_OF]
    return max(first_seen.get(case_id) or now, base)


def created_in(when, finals):
    """The release label of a creation time: "R144 or earlier" up to the R144-final report, then by the release rule."""
    if when <= finals[OLD_CASES_AS_OF]:
        return f"R{OLD_CASES_AS_OF} or earlier"
    return f"R{release_of(when, finals)}"


def release_of(when, finals):
    """The release a case was automated in, by the rule: before the first R144-final report it is R144, before the first
    R143-final report it is R143, and so on downwards; after the newest final report it is the release after it
    (R145 while 144 is the newest final; when R145-final exists, a later case is R146).

    `finals` is {release number: time of its first final report}. Start at the newest final; while the case turned done
    before the final of the release below, step down. R140-final was built after the fact (2026-11-20), so the walk down
    stops at the first release whose final came before the case, which keeps it in time order."""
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
        block["released"] = f"R{release_of(when, finals)}"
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



def build_payload(finals, ready=None, created_known=None):
    """Everything the page needs: the merged workbook cases, the plan-only cases, the done dates and releases.

    `finals` = {release number: time of its first final report}; `ready` = {"<id>|<os>": {...}} of tests on main (None = main_ready.json)."""
    cases, skipped = build(load_workbook(None))
    added = add_extras(cases, _blob_from_git)
    since, first_seen = workbook_history()
    for rec in cases:
        for os_key, block in rec["os"].items():
            hit = since.get((rec["id"], os_key))
            if block["life"] != "online" or not hit:
                block["released"] = ""
                continue
            n = release_of(hit[0], finals)
            block["released"] = f"R{n}"
            block["released_note"] = ("first seen done at the oldest commit of the workbook history (2026-10-05)"
                                      if hit[1] else f"first done in the workbook on {hit[0]:%Y-%m-%d}")
            block["done_on"] = f"{hit[0]:%Y-%m-%d}"
            block["or_earlier"] = hit[1]
    moved = apply_main_ready(cases, finals, ready)
    now, known, created_new = datetime.now(timezone.utc), created_known or {}, {}
    for rec in cases:  # a creation time, once stored in the DB (created_known), never moves again
        # 2026-12-02 (the person's order): a case whose test is on main was created when its test first reached main (the commit time of
        # the oldest OS), not at the R144-final report; its release label comes from that time by the same rule as "released".
        # A case whose spec row existed BEFORE its test reached main (STRESS-12, DEM-06: row first, automation later) was created when the row
        # first showed up in the workbook history; only the automation is new. The earlier of the two times is the creation time.
        arrived = [datetime.fromisoformat(b["ready_at"]) for b in rec["os"].values() if b.get("ready_at")]
        if arrived:
            when = min(arrived + ([first_seen[rec["id"]]] if first_seen.get(rec["id"]) else [])).astimezone(timezone.utc)
            rec["created"] = when.isoformat(timespec="seconds")
            rec["created_in"] = f"R{release_of(when, finals)}"
            continue
        when = known.get(rec["id"])
        if when is None:
            when = created_new[rec["id"]] = created_for(rec["id"], first_seen, finals, now)
        rec["created"] = when.astimezone(timezone.utc).isoformat(timespec="seconds")
        rec["created_in"] = created_in(when, finals)
    payload = {"oses": list(SHEETS), "cases": cases, "finals": {str(n): t.isoformat(timespec="seconds") for n, t in finals.items()}}
    return payload, {"skipped": skipped, "plan_only_added": added, "from_main": moved, "created_new": created_new}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh-finals", action="store_true", help="first re-read the final-report times from the results DB")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases.json"))
    a = ap.parse_args()
    if a.refresh_finals:
        refresh_finals()
    with open(FINALS, encoding="utf-8") as fh:
        meta = json.load(fh)
    finals = {int(n): datetime.fromisoformat(v.replace("Z", "+00:00")) for n, v in meta["finals"].items()}
    payload, info = build_payload(finals)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    print(f"{len(payload['cases'])} cases -> {a.out}; {info}")


if __name__ == "__main__":
    main()
