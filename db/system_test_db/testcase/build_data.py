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
from datetime import datetime, timezone

FINALS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "release_finals.json")
SHEETS = {"win": "Windows_System_Test_Plan", "mac": "Mac_System_Test_Plan"}
COLUMNS = ["Test Item", "Category", "Status", "Execution Steps", "Pass Criteria", "Failure Impact",
           "IMF/Escalation Correlation", "Source", "Owner"]
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*-[A-Za-z0-9]+$")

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
            block = {c: cell(r[i]) for c, i in idx.items()}
            block["life"] = lifecycle(block.get("Status", ""))
            rec["os"][os_key] = block
    out = list(cases.values())
    for rec in out:
        first = next(iter(rec["os"].values()))
        rec["title"] = first.get("Test Item", "")
        rec["category"] = first.get("Category", "")
    return out, dict(skipped)


def _git_repo():
    return os.path.dirname(os.path.abspath(__file__))


def done_since(sheets=SHEETS):
    """{(test id, os): (first commit time in UTC, is_oldest_commit)} -- when the workbook first held the case as done.

    Walks every commit of regression/system_test_all.xlsx oldest to newest and keeps the first one in which the case's
    Status is a done word (lifecycle() == "online"). The history starts at its oldest commit; a case already done there
    is only known to be done by then, so the flag is_oldest_commit marks it (shown as "R143 or earlier")."""
    import openpyxl

    repo = _git_repo()
    log = subprocess.run(["git", "-C", repo, "log", "--reverse", "--format=%H %aI", "origin/main", "--", ":(top)regression/system_test_all.xlsx"],
                         capture_output=True, text=True, check=True).stdout.splitlines()
    commits = [l.split() for l in log if l.strip()]
    first, seen = {}, 0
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
                if ID_RE.match(tid) and lifecycle(cell(r[si])) == "online" and (tid, os_key) not in first:
                    first[(tid, os_key)] = (when, seen == 0)
        seen += 1
    return first


def release_of(when, finals):
    """The release a case was automated in: before the first R144-final report it is R144, before R143-final it is R143, ...

    `finals` is {release number: time of the first final report}. The smallest release whose final report came after
    `when` wins; after the last final report it is the release in progress."""
    for n in sorted(finals):
        if when < finals[n]:
            return n
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases.json"))
    a = ap.parse_args()
    cases, skipped = build(load_workbook(a.xlsx))
    with open(FINALS, encoding="utf-8") as fh:
        meta = json.load(fh)
    finals = {int(n): datetime.fromisoformat(v.replace("Z", "+00:00")) for n, v in meta["finals"].items()}
    since = done_since()
    for rec in cases:
        for os_key, block in rec["os"].items():
            hit = since.get((rec["id"], os_key))
            if block["life"] != "online" or not hit:
                block["released"] = ""
                continue
            n = release_of(hit[0], finals) or meta["current"]
            block["released"] = f"R{n}"
            block["released_note"] = ("done by the oldest commit of the workbook history (2026-10-05); the real date may be earlier"
                                      if hit[1] else f"first done in the workbook on {hit[0]:%Y-%m-%d}")
            block["done_on"] = f"{hit[0]:%Y-%m-%d}"
            block["or_earlier"] = hit[1]
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump({"oses": list(SHEETS), "cases": cases}, fh, ensure_ascii=False, indent=1)
    print(f"{len(cases)} cases -> {a.out}; rows skipped (first cell is not a test id): {skipped}")


if __name__ == "__main__":
    main()
