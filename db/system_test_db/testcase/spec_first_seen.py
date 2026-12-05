"""When did the spec first hold each case? Read it from the git history of regression/system_test_all.xlsx.

    python db/system_test_db/testcase/spec_first_seen.py            # dry run: prints the labels it would give, writes nothing
    python db/system_test_db/testcase/spec_first_seen.py --apply    # writes table case_spec_seen (case_id, first_seen, in_first_commit)

The workbook was the spec until 2026-12-03 (the spec is now the /testcase data), and its git history is the only record of when a row
first appeared. The history starts at its oldest commit, so a case already in that commit is only known to be older than it
(in_first_commit = true); the page labels it "R140 or earlier" like every other case older than the R141 final report.
Needs openpyxl. A commit that cannot be read is skipped.
"""

import argparse
import io
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import build_data  # noqa: E402

XLSX = "regression/system_test_all.xlsx"
DDL = """
CREATE TABLE IF NOT EXISTS case_spec_seen (
    case_id         TEXT PRIMARY KEY,
    first_seen      TIMESTAMPTZ NOT NULL,
    in_first_commit BOOLEAN NOT NULL DEFAULT FALSE,
    recorded_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def repo_root():
    return subprocess.run(["git", "-C", HERE, "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True).stdout.strip()


def first_seen_from_workbook(repo=None):
    """{case id: (time of the first workbook commit with a row of the id, true when that is the oldest commit)}."""
    import openpyxl

    repo = repo or repo_root()
    log = subprocess.run(["git", "-C", repo, "log", "--reverse", "--format=%H %aI", "origin/main", "--", ":(top)" + XLSX],
                         capture_output=True, text=True, check=True).stdout.splitlines()
    commits = [line.split() for line in log if line.strip()]
    seen, n = {}, 0
    for sha, iso in commits:
        blob = subprocess.run(["git", "-C", repo, "show", f"{sha}:{XLSX}"], capture_output=True).stdout
        try:
            wb = openpyxl.load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
        except Exception:  # noqa: BLE001 - one unreadable commit must not stop the walk
            continue
        when = datetime.fromisoformat(iso).astimezone(timezone.utc)
        for sheet in build_data.SHEETS.values():
            if sheet not in wb.sheetnames:
                continue
            for row in wb[sheet].iter_rows(values_only=True):
                tid = build_data.cell(row[0]) if row else ""
                if build_data.ID_RE.match(tid) and tid not in seen:
                    seen[tid] = (when, n == 0)
        n += 1
    return seen, n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--cases", help="json file of the page data, to print the label of every case (default: the live /testcase/data.json)")
    a = ap.parse_args()
    seen, n = first_seen_from_workbook()
    print(f"{n} workbook commits read, {len(seen)} case ids found")
    with open(build_data.FINALS, encoding="utf-8") as fh:
        finals = {int(k): datetime.fromisoformat(v.replace("Z", "+00:00")) for k, v in json.load(fh)["finals"].items()}
    counts = {}
    for tid, (when, first) in seen.items():
        lab = build_data.created_in(when, finals, floor=first)
        counts[lab] = counts.get(lab, 0) + 1
    print("labels by first workbook commit:", dict(sorted(counts.items())))
    if not a.apply:
        print("dry run: nothing written (use --apply)")
        return 0
    import dbconn

    conn = dbconn.connect()
    cur = conn.cursor()
    cur.execute(DDL)
    for tid, (when, first) in seen.items():
        cur.execute(
            "insert into case_spec_seen(case_id, first_seen, in_first_commit) values (%s,%s,%s) "
            "on conflict (case_id) do update set first_seen = excluded.first_seen, in_first_commit = excluded.in_first_commit",
            (tid, when, first),
        )
    conn.commit()
    print("written:", len(seen), "rows into case_spec_seen")
    return 0


if __name__ == "__main__":
    sys.exit(main())
