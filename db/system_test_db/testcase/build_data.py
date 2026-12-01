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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases.json"))
    a = ap.parse_args()
    cases, skipped = build(load_workbook(a.xlsx))
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump({"oses": list(SHEETS), "cases": cases}, fh, ensure_ascii=False, indent=1)
    print(f"{len(cases)} cases -> {a.out}; rows skipped (first cell is not a test id): {skipped}")


if __name__ == "__main__":
    main()
