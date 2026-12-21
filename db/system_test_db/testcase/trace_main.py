"""Trace the main branch of the GRS repo and store, in the results DB, when each system-test case became ready and the page data.

    python db/system_test_db/testcase/trace_main.py --grs-repo <GRS clone>           # dry run: prints what it would write
    python db/system_test_db/testcase/trace_main.py --grs-repo <GRS clone> --apply   # writes the tables below

What it does, in order:
  1. fetches origin/main of the GRS repo and of this (spec) repo;
  2. lists every SystemTest test function on origin/main with its case id and OS (the `@pyrobin.case("...")` id, or the id in the
     function name, `test_stress_26_...` -> STRESS-26; the OS from `windows_only` / `mac_only` or the `_win` / `_mac` suffix);
  3. for a (case, OS) it has not seen before, finds the first commit of origin/main that added the function (`git log -S`);
     the commit date is the READY date (the workbook Status lags behind the code, so the code is the truth);
  4. upserts table case_ready (case_id, os, test_name, ready_commit, ready_at, on_main) and marks a test that left main;
  5. builds the page data with build_data.build_payload (the cases of the newest snapshot, with the cases whose test is now on main
     marked done by the ready dates of step 4; no workbook is read) and inserts it into table testcase_snapshot; the report server serves the newest row at
     /testcase/data.json, so the page needs no rebuild and no deploy when this runs.
Re-running is safe: known tests are not searched again, a snapshot is a new row (the newest 20 are kept).
A daily run at midnight is registered with the Windows Task Scheduler (task GRS-TestcaseTraceMain).
"""

import argparse
import ast
import concurrent.futures
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import build_data  # noqa: E402

TESTS_DIR = "golden_regression/tests/SystemTest"
NAME_ID_RE = re.compile(r"^test_([a-z][a-z0-9]*)_(\d+)(?:_|$)")
# The multi-user VDI suites keep one case per FILE: test_vdi01.py, test_mu04.py, test_fc02.py hold test_01_..., test_02_... as its steps, so the case id is in the file name
FILE_CASE_RE = re.compile(r"^test_(vdi|mu|fc)(\d+)\.py$")
STEP_NAME_RE = re.compile(r"^test_\d+_")
DDL = """
CREATE TABLE IF NOT EXISTS case_ready (
    case_id      TEXT NOT NULL,
    os           TEXT NOT NULL,
    test_name    TEXT NOT NULL,
    test_file    TEXT,
    ready_commit TEXT,
    ready_at     TIMESTAMPTZ,
    on_main      BOOLEAN NOT NULL DEFAULT TRUE,
    seen_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (case_id, os)
);
CREATE TABLE IF NOT EXISTS case_created (
    case_id    TEXT PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS case_spec_seen (
    case_id         TEXT PRIMARY KEY,
    first_seen      TIMESTAMPTZ NOT NULL,
    in_first_commit BOOLEAN NOT NULL DEFAULT FALSE,
    recorded_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS testcase_snapshot (
    id        SERIAL PRIMARY KEY,
    built_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    spec_sha  TEXT,
    main_sha  TEXT,
    n_cases   INTEGER,
    payload   JSONB NOT NULL
);
"""


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout.strip() if r.returncode == 0 else ""


def _decorator_facts(fn):
    case_id, os_key = None, None
    for d in fn.decorator_list:
        node = d.func if isinstance(d, ast.Call) else d
        name = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")
        if name == "case" and isinstance(d, ast.Call) and d.args and isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str):
            case_id = d.args[0].value
        elif name == "windows_only":
            os_key = "win"
        elif name == "mac_only":
            os_key = "mac"
    return case_id, os_key


def os_from_dir(path):
    """The OS of a test that carries no OS marker: a folder named `..._mac` is macOS, `..._win` is Windows, any other folder is Windows
    (the suites were Windows first; a macOS suite sits in its own `_mac` folder, like ui_revamp_mac)."""
    folder = os.path.basename(os.path.dirname(path))
    return "mac" if folder.endswith("_mac") else "win"


def is_linux_test(path, name):
    """True for a Linux test: a `_linux` function name, or a file in a folder whose name starts with `linux` (linux_resilience).
    The page has only the win and mac blocks; such a test fell to os_from_dir (any folder that is not `_mac` is Windows), so CFG-13 and four
    more showed as Windows done and the owner queue then added a `:mac` row for each (2026-12-21). They are left out until the page has a
    Linux block."""
    return name.endswith("_linux") or os.path.basename(os.path.dirname(path)).startswith("linux")


def main_tests(grs_repo, ref="origin/main"):
    """[{name, id, os, file}] of every SystemTest test function on `ref` (origin/main unless a branch is given) that has a case id and an OS.
    A test with a case id and no OS marker (no windows_only / mac_only, no _win / _mac suffix) takes its OS from its folder (os_from_dir), so a
    suite such as ui_revamp is never dropped. Only a test with no case id at all is left out."""
    out = []
    for path in git(grs_repo, "ls-tree", "-r", "--name-only", ref, TESTS_DIR).splitlines():
        if not path.endswith(".py") or not os.path.basename(path).startswith("test_"):
            continue
        try:
            tree = ast.parse(git(grs_repo, "show", f"{ref}:{path}"))
        except SyntaxError:
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or not fn.name.startswith("test_"):
                continue
            if is_linux_test(path, fn.name):
                continue
            case_id, os_key = _decorator_facts(fn)
            by_file = False
            if not case_id:
                m = NAME_ID_RE.match(fn.name)
                case_id = f"{m.group(1).upper()}-{m.group(2)}" if m else None
            if not case_id:
                fm = FILE_CASE_RE.match(os.path.basename(path))
                if fm and STEP_NAME_RE.match(fn.name):  # a step of a one-case-per-file suite: the case is the file
                    case_id, os_key, by_file = f"{fm.group(1).upper()}-{fm.group(2)}", os_key or "win", True
            if not case_id:
                continue
            case_id = case_id[4:] if case_id.startswith("SYS-") else case_id
            os_key = os_key or ("win" if fn.name.endswith("_win") else "mac" if fn.name.endswith("_mac") else None)
            from_dir = False
            if not os_key and not by_file:
                os_key, from_dir = os_from_dir(path), True
            if os_key and by_file:
                if any(o["id"] == case_id and o["os"] == os_key for o in out):
                    continue  # one record per file case: its first step stands for it
                out.append({"name": os.path.basename(path), "id": case_id, "os": os_key, "file": os.path.basename(path), "path": path})
            elif os_key:
                rec = {"name": fn.name, "id": case_id, "os": os_key, "file": os.path.basename(path)}
                # The same function name sits in the win and the mac folder. A mac test is dated by its own FILE (the day the _mac folder
                # reached main); a win test keeps the function lookup, because a rename of its folder makes the FILE look new on that day.
                if from_dir and os_key == "mac":
                    rec["path"] = path
                out.append(rec)
    return out


def external_branch_cases(grs_repo, prefix="klin/"):
    """{(case id, os): branch} for every test on a remote branch of a colleague (origin/<prefix>*): work someone else already did or is doing."""
    out = {}
    for ref in git(grs_repo, "for-each-ref", "--format=%(refname:short)", f"refs/remotes/origin/{prefix}").splitlines():
        for t in main_tests(grs_repo, ref):
            out.setdefault((t["id"], t["os"]), ref[len("origin/"):])
    return out


def first_commit_of_file(grs_repo, path):
    """[sha, committer date] of the commit that ADDED the file (a one-case-per-file suite is ready when its file first reaches main)."""
    line = git(grs_repo, "log", "--diff-filter=A", "--reverse", "--format=%H|%cI", "origin/main", "--", path).splitlines()
    return line[0].split("|") if line else None


def first_commit(grs_repo, name, os_key):
    """[sha, committer date] of the first commit of origin/main that added the test, robust against a rename.

    A test is looked up by its family and number (`def test_stress_26_`), not by its full function name, because the
    functions were renamed and split into _win / _mac versions over time (STRESS-01 was one function before it got a suffix).
    Windows: the first commit that adds a `def test_<family>_<n>_...` that does NOT end in `_mac` (the Windows tests came first, but a
    mac port can land before the Windows case of the same number: STRESS-27 had its mac function on 2026-09-04 and its Windows one on
    2026-12-07, and the page dated the Windows case from the mac commit). macOS: the first commit that adds
    `def test_<family>_<n>_..._mac(`. A name without a family and number falls back to the exact function name."""
    m = NAME_ID_RE.match(name)
    if m:
        prefix = f"def test_{m.group(1)}_{m.group(2)}_"
        # POSIX ERE has no negation: "the name does not end in _mac" is spelled as the four ways its last four characters can differ
        not_mac = r"[A-Za-z0-9_]*([^c]|[^a]c|[^m]ac|[^_]mac)\("
        args = ["-G", prefix + (r".*_mac\(" if os_key == "mac" else not_mac)]
    else:
        args = ["-S", f"def {name}("]
    line = git(grs_repo, "log", "--reverse", "--format=%H|%cI", *args, "origin/main", "--", "golden_regression/tests").splitlines()
    return line[0].split("|") if line else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--grs-repo", required=True, help="a clone of the GRS repo (its origin/main is read)")
    ap.add_argument("--apply", action="store_true", help="write case_ready and testcase_snapshot (default: dry run)")
    ap.add_argument("--refresh", action="store_true", help="look every test up again (after the lookup rule changed)")
    ap.add_argument("--skip-queue", action="store_true", help="do not sync the work queue with the colleague branches (112 branches, tens of minutes); the nightly run does")
    ap.add_argument("--log", help="append everything this run prints to this file (for the scheduled run, which has no console)")
    ap.add_argument("--pull-self", action="store_true", help="first fast-forward the clone this script lives in (a stale script would build a stale page)")
    a = ap.parse_args()
    if a.log:
        sys.stdout = sys.stderr = open(a.log, "a", encoding="utf-8", buffering=1)
        print("==== trace_main", datetime.now().isoformat(timespec="seconds"), "====")
    if a.pull_self:
        print("pull:", git(HERE, "pull", "--ff-only", "origin", "main") or "(not fast-forwarded: left as it is)")
    spec_repo = git(HERE, "rev-parse", "--show-toplevel")
    for repo in (a.grs_repo, spec_repo):
        git(repo, "fetch", "-q", "origin", "main")
    tests = main_tests(a.grs_repo)
    print(f"{len(tests)} tests on origin/main with a case id and an OS")
    import dbconn

    conn = dbconn.connect()
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute("select case_id, os, test_name, ready_commit, ready_at from case_ready")
    stored = {(r[0], r[1]): r for r in cur.fetchall()}
    known = {} if a.refresh else stored
    todo = [t for t in tests if (t["id"], t["os"]) not in known or known[(t["id"], t["os"])][2] != t["name"] or not known[(t["id"], t["os"])][3]]
    print(f"{len(todo)} new or changed tests to look up in the git history")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hits = list(pool.map(lambda t: first_commit_of_file(a.grs_repo, t["path"]) if t.get("path") else first_commit(a.grs_repo, t["name"], t["os"]), todo))
    found = {}
    for t, hit in zip(todo, hits):
        if not hit:
            print("  no commit found for", t["name"])
            continue
        key = (t["id"], t["os"])
        if key not in found or hit[1] < found[key][1]["date"]:
            found[key] = (t, {"commit": hit[0][:8], "date": hit[1]})
    if not a.apply:
        for key, (t, h) in sorted(found.items())[:15]:
            print("  would store", key, h["date"][:10], h["commit"], t["name"])
        for key, (t, h) in sorted(found.items()):  # the rows whose stored commit would change (what a --refresh after a rule change moves)
            old = (stored.get(key) or (None,) * 4)[3]
            if old and old != h["commit"]:
                print("  would CHANGE", key, "commit", old, "->", h["commit"], h["date"][:10], t["name"])
        print("dry run: nothing written (use --apply)")
        return 0
    for (cid, osk), (t, h) in found.items():
        cur.execute(
            "insert into case_ready(case_id, os, test_name, test_file, ready_commit, ready_at, on_main, seen_at) values (%s,%s,%s,%s,%s,%s,true,now()) "
            "on conflict (case_id, os) do update set test_name=excluded.test_name, test_file=excluded.test_file, ready_commit=excluded.ready_commit, "
            "ready_at=excluded.ready_at, on_main=true, seen_at=now()",
            (cid, osk, t["name"], t["file"], h["commit"], h["date"]),
        )
    on_main = {(t["id"], t["os"]) for t in tests}
    cur.execute("update case_ready set on_main = false where on_main")  # re-mark below from this run's list
    for cid, osk in on_main:
        cur.execute("update case_ready set on_main = true where case_id=%s and os=%s", (cid, osk))
    cur.execute("select case_id, os, test_name, test_file, ready_commit, ready_at from case_ready where on_main and ready_at is not null")
    ready = {
        f"{r[0]}|{r[1]}": {"id": r[0], "os": r[1], "test": r[2], "file": r[3], "commit": r[4], "date": r[5].astimezone(timezone.utc).isoformat()}
        for r in cur.fetchall()
    }
    cur.execute("select label, created_at from release where label ~ '^release-[0-9]+-final$'")
    finals = {int(re.search(r"\d+", lab).group()): ts.astimezone(timezone.utc) for lab, ts in cur.fetchall()}
    cur.execute("select case_id, created_at from case_created")
    created_known = {r[0]: r[1].astimezone(timezone.utc) for r in cur.fetchall()}
    cur.execute("select payload from testcase_snapshot order by id desc limit 1")
    newest = cur.fetchone()  # the page data starts from the newest snapshot; no workbook is read
    if not newest:
        print("no snapshot to start from: refusing to build from nothing")
        return 1
    cur.execute("select case_id, first_seen, in_first_commit from case_spec_seen")  # written by spec_first_seen.py --apply
    spec_seen = {r[0]: (r[1].astimezone(timezone.utc), r[2]) for r in cur.fetchall()}
    payload, info = build_data.build_payload(finals, ready, created_known, base=newest[0], spec_seen=spec_seen)
    for cid, when in info.pop("created_new").items():  # first time this case is seen: its creation time is fixed from now on
        cur.execute("insert into case_created(case_id, created_at) values (%s,%s) on conflict (case_id) do nothing", (cid, when))
    try:  # the work queue (owner_queue.py): a plan item whose cases are all on a colleague's branch is held by that colleague, not offered to an agent
        if a.skip_queue:
            raise RuntimeError("--skip-queue")
        import owner_queue

        held = owner_queue.sync_external(conn, external_branch_cases(a.grs_repo), "klin")
        print("work queue: external hold sync", held)
    except Exception as exc:  # noqa: BLE001 - the queue must never stop the page data
        conn.rollback()
        print("work queue sync skipped:", exc)
    payload["built_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload["main_sha"] = git(a.grs_repo, "rev-parse", "--short", "origin/main")
    payload["spec_sha"] = git(spec_repo, "rev-parse", "--short", "origin/main")
    cur.execute(
        "insert into testcase_snapshot(spec_sha, main_sha, n_cases, payload) values (%s,%s,%s,%s)",
        (payload["spec_sha"], payload["main_sha"], len(payload["cases"]), json.dumps(payload, ensure_ascii=False)),
    )
    cur.execute("delete from testcase_snapshot where id not in (select id from testcase_snapshot order by id desc limit 20)")
    conn.commit()
    print(f"stored: {len(found)} ready dates, a snapshot of {len(payload['cases'])} cases (main {payload['main_sha']}, spec {payload['spec_sha']}); {info}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
