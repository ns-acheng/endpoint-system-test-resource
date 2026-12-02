"""`db.py ehf-final <release>`: build `release-<N>-ehf-final` from the EHF builds of release-<N> only.

  python db.py ehf-final 144                 classify every non-PASS EHF row, write keep_lists/release-144-ehf-final.json,
                                             print the counts a clone would give (dry run, writes no DB rows)
  python db.py ehf-final 144 --apply         clone the EHF runs of release-144 into release-144-ehf-final
  python db.py ehf-final 144 --apply --redo  drop release-144-ehf-final first (the source keeps receiving builds)
  python db.py ehf-final 144 --regen         the one command to refresh it after more builds (= --apply --redo --reclassify)

An EHF build is N.y.x.build of the release N with y and x not both 0 (144.0.1.2875, 144.1.0.2900). The monthly build
(144.0.0.x), other majors and runs with no product version are not part of this cut. Failures are classified by the same rules as `db.py final` (final_rules.json):
harness, setup, config-sync and probe noise is filtered out, a failure with product evidence is kept, a PASS is always kept.
The source release is never modified. Decisions a person makes live in the keep file's `overrides` and survive a re-run.
"""

import argparse
import json
import os
import sys

import final_snapshot as fs
from version_rules import ehf_re

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ehf_final_config.json")


def settings(release):
    """The settings of ONE release's EHF cut, from ehf_final_config.json (key = the release number, e.g. "144"):
    exclude_tests  regex over test function names that never belong to this EHF report
    keep_gate_types  gate_violation types this report keeps (the dump gate collection); absent = every type
    tickets  the fixed ticket list the report shows (read by report.py)
    A release with no entry is cut with no exclusion, every gate type and the normal ticket query. A --regen keeps it."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            return json.load(fh).get(str(release), {})
    except (OSError, ValueError):
        return {}


EXCLUDE_TESTS = r"^$"  # set per release in main(); this pattern matches no test name

SQL_NONPASS = """
select tr.test_name, r.jenkins_job, r.jenkins_build, tr.verdict,
       coalesce(tr.iterations_passed, 0), tr.iterations_target,
       coalesce(tr.has_dump, false), coalesce(tr.fail_reason, ''), coalesce(tr.duration_s, 0), r.platform
from test_result tr
join test_run r on r.id = tr.run_id
join release rel on rel.id = r.release_id
where rel.label = %s and tr.verdict != 'PASS' and r.product_version ~ %s and tr.test_name !~ %s
order by tr.test_name, r.jenkins_job, r.jenkins_build
"""


def fetch_rows(conn, label, rx):
    with conn.cursor() as cur:
        cur.execute(SQL_NONPASS, (label, rx, EXCLUDE_TESTS))
        cols = ["test_name", "job", "build", "verdict", "passed", "target", "has_dump", "reason", "duration_s", "platform"]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def fetch_pass_index(conn, label, rx):
    idx = {}
    with conn.cursor() as cur:
        cur.execute(
            """select tr.test_name, r.jenkins_job, r.jenkins_build from test_result tr
               join test_run r on r.id = tr.run_id join release rel on rel.id = r.release_id
               where rel.label = %s and tr.verdict = 'PASS' and r.product_version ~ %s and tr.test_name !~ %s""",
            (label, rx, EXCLUDE_TESTS),
        )
        for t, j, b in cur.fetchall():
            idx.setdefault((t, j), []).append(b)
    return idx


def fetch_never_passed(conn, label, rx):
    with conn.cursor() as cur:
        cur.execute(
            """select tr.test_name from test_result tr
               join test_run r on r.id = tr.run_id join release rel on rel.id = r.release_id
               where rel.label = %s and r.product_version ~ %s and tr.test_name !~ %s group by tr.test_name
               having count(*) filter (where tr.verdict = 'PASS') = 0 and count(*) filter (where tr.verdict = 'FAIL') > 0""",
            (label, rx, EXCLUDE_TESTS),
        )
        return {row[0] for row in cur.fetchall()}


def counts(conn, label, rx=None, excl=None):
    """(runs, PASS rows, result rows) of a release; with rx only the runs whose product version matches it are counted,
    with excl the results of the excluded test names are left out."""
    extra = (" and r.product_version ~ %s" if rx else "") + (" and (tr.test_name is null or tr.test_name !~ %s)" if excl else "")
    args = (label,) + ((rx,) if rx else ()) + ((excl,) if excl else ())
    with conn.cursor() as cur:
        cur.execute(
            "select count(distinct r.id), count(*) filter (where tr.verdict='PASS'), count(tr.id) "
            "from test_run r join release rel on rel.id=r.release_id left join test_result tr on tr.run_id=r.id "
            "where rel.label=%s" + extra,
            args,
        )
        return cur.fetchone()


def main(argv, db):
    """`db` is the db module (cmd_clone_release / cmd_drop_release / dbconn)."""
    ap = argparse.ArgumentParser(prog="db.py ehf-final", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("release", help="144, release-144 or 144-final")
    ap.add_argument("--apply", action="store_true", help="clone with the keep file (default is classify + dry run)")
    ap.add_argument("--redo", action="store_true", help="with --apply: drop the existing -ehf-final release first")
    ap.add_argument("--keep-file", help="keep list to write/use (default keep_lists/release-<N>-ehf-final.json)")
    ap.add_argument("--regen", action="store_true", help="one flag to rebuild after more builds: --apply --redo --reclassify (overrides are kept)")
    ap.add_argument("--reclassify", action="store_true", help="with --apply: rebuild the keep file from the rules first")
    a = ap.parse_args(argv)
    if a.regen:
        a.apply = a.redo = a.reclassify = True

    n = fs.parse_release(a.release)
    rx = ehf_re(n)
    global EXCLUDE_TESTS
    cfg = settings(n)
    EXCLUDE_TESTS = cfg.get("exclude_tests") or r"^$"
    src, tgt = f"release-{n}", f"release-{n}-ehf-final"
    keep_file = a.keep_file or os.path.join(fs.KEEP_DIR, f"{tgt}.json")

    overrides = {"keep": [], "filter": []}
    if os.path.exists(keep_file):
        with open(keep_file, encoding="utf-8") as f:
            overrides = json.load(f).get("overrides") or overrides

    conn = db.dbconn.connect()
    try:
        if counts(conn, src, rx)[0] == 0:
            print(f"[error] release '{src}' has no EHF run (product version {n}.y.x.build with y and x not both 0)")
            return 2
        if not a.apply or a.reclassify or not os.path.exists(keep_file):
            rows = fetch_rows(conn, src, rx)
            tickets = fs.fetch_tickets(conn)
            never_passed = fetch_never_passed(conn, src, rx)
            on_main = fs.tests_on_main()
            if on_main is None:
                print("[ehf-final] WARNING: could not read origin/main of the GRS repo; the main-never-passed guard is OFF")
            decided, conflicts = fs.classify_all(
                rows, fs.load_rules(), tickets, overrides, never_passed, on_main, fetch_pass_index(conn, src, rx)
            )
            doc = fs.build_doc(n, decided, conflicts, overrides, len(tickets))
            doc["target_release"] = tgt
            doc["generated_by"] = f"db.py ehf-final (rules: final_rules.json; only EHF builds {n}.y.x.build, y and x not both 0)"
            doc["snapshot_note"] = "Point-in-time copy. Re-run `db.py ehf-final <N> --apply --redo` after more builds finish."
            os.makedirs(os.path.dirname(keep_file), exist_ok=True)
            with open(keep_file, "w", encoding="utf-8", newline="\n") as f:
                json.dump(doc, f, indent=1, ensure_ascii=False)
                f.write("\n")
            c = doc["counts"]
            print(f"[ehf-final] {src} EHF builds: {c['non_pass_rows']} non-PASS rows -> {c['kept']} kept, {c['non_pass_rows'] - c['kept']} filtered")
            print(f"[ehf-final] wrote {keep_file}; excluded test names: {cfg.get('exclude_tests') or 'none'}")
            for k, v in doc["by_rule"].items():
                print(f"    {v:4d}  {k}")
            if doc["ambiguous_for_review"]:
                print(f"[ehf-final] {len(doc['ambiguous_for_review'])} unresolved failure(s) kept; read them in ambiguous_for_review")
        ns = argparse.Namespace(source=src, target=tgt, keep_file=keep_file, dry_run=not a.apply, label=tgt, yes=True, only_ehf=n, exclude_tests=cfg.get("exclude_tests"), keep_gate_types=cfg.get("keep_gate_types"), run_suffix="-ehf")  # run_id must stay unique: release-N-final already holds the same runs with the -int suffix
        if a.apply and a.redo:
            with conn.cursor() as cur:
                cur.execute("select 1 from release where label=%s", (tgt,))
                exists = cur.fetchone() is not None
            if exists:
                rc = db.cmd_drop_release(ns)
                if rc not in (0, None):
                    return rc
        before = counts(conn, src)
        rc = db.cmd_clone_release(ns)
        if rc not in (0, None):
            if fs._target_exists(conn, tgt) and not a.redo:
                print(f"[ehf-final] {tgt} already exists; to regenerate it: python db.py ehf-final {n} --apply --redo")
            return rc
        if not a.apply:
            print(f"[ehf-final] dry run only. Apply: python db.py ehf-final {n} --apply" + (" --redo" if fs._target_exists(conn, tgt) else ""))
            return 0
        after = counts(conn, src)
        t = counts(conn, tgt)
        src_pass = counts(conn, src, rx, EXCLUDE_TESTS)[1]
        ok = before == after and t[1] == src_pass
        print(f"[ehf-final] verify: {src} unchanged={before == after}; {tgt} runs={t[0]} PASS={t[1]} (EHF PASS in source={src_pass}) -> {'OK' if ok else 'MISMATCH'}")
        print(f"[ehf-final] report: {fs.REPORT_BASE}/{n}-ehf-final   (data refreshes within the 30 s cache)")
        return 0 if ok else 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit("run it as: python db.py ehf-final <release>")
