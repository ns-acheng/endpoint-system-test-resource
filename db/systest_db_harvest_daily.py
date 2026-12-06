#!/usr/bin/env python
"""Hourly cold-store harvest of the SystemTest results DB: runs on the DB server (cron line `harvest-pull` in
system_test_db/crontab), never on a workstation.

What it does, in order:
  1. `harvest.py pull <lanes>`  keep only iterations_*.ndjson and resource_samples.jsonl of every finished build, gzipped
     (1 to 18 KB per build), into the store folder. Jenkins rotates builds out after 7 to 14 days; the store is what the DB is
     rebuilt from, so a build that is not pulled before it rotates out is gone for good.
  2. `db.py gaps`  the three-way audit (Jenkins / store / DB). A `rescuable` verdict re-pulls. A `store-only` verdict (builds in
     the store that the DB lacks) is only logged: replaying them (`harvest.py ingest-all`) writes into the live DB and moves
     report numbers, so it runs from this job only with GRS_DB_HARVEST_AUTO_INGEST=1. The audit runs again and the verdict
     after the fix is written to the state file.
  3. A state file and a sentinel file beside the log: the run itself writes them, so a later reader can tell "ran and
     failed" from "did not run".

Store folder: GRS_DB_STORE, default ~/grs_store/systest_db_store. It is a plain folder on the server; the weekly off-box copy
takes it with the DB backup. Nothing here commits or pushes to git, and nothing here registers a scheduled task.

The ingest poller on the DB host runs from a deployed copy of the ingest files. That copy is NOT refreshed by this job (the
old workstation job did it as a last step, `deploy_ingest_host.py --if-stale`; it stopped on 2026-11-19). After a change to
ingest code, run `python system_test_db/deploy_ingest_host.py` by hand.

Env: GRS_DB_HARVEST_JOBS (space separated lane aliases), GRS_DB_STORE, GRS_DB_HARVEST_ALARM_AFTER (failed runs in a row before
the sentinel file is written, default 2).

    python systest_db_harvest_daily.py [run]
"""

import glob
import json
import os
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
HARVEST = os.environ.get("GRS_DB_HARVEST_TOOL", os.path.join(_HERE, "system_test_db", "harvest.py"))
# mac1 is retired (real Mac hardware testing ended 2026-09-30): do not add it back.
JOBS = (os.environ.get("GRS_DB_HARVEST_JOBS") or "reg reg2 reg3 reg3-mu localtest local2 mac2 mac2-ssh").split()
LOG_DIR = os.path.join(os.path.expanduser("~"), "grs_tools", "logs")
LOG = os.path.join(LOG_DIR, "systest_db_harvest.log")
MAX_LOG_BYTES = 5 * 1024 * 1024
STATE = LOG + ".state.json"
SENTINEL = os.path.join(LOG_DIR, "SYSTEST_DB_HARVEST_BROKEN.txt")
ALARM_AFTER = int(os.environ.get("GRS_DB_HARVEST_ALARM_AFTER", "2"))

# Jenkins artifact retention per lane: the real deadline for the rescue inputs.
RETENTION_DAYS = {"reg": 7, "reg2": 7, "reg3": 7, "reg3-mu": 7, "localtest": 14, "local2": 14, "mac2": 14, "mac2-ssh": 7}


def _store_root():
    return os.environ.get("GRS_DB_STORE") or os.path.join(os.path.expanduser("~"), "grs_store", "systest_db_store")


# harvest.py and db.py read the store folder from this variable: set it once so the children use the same folder
os.environ["GRS_DB_STORE"] = _store_root()


def _store_freshness():
    """Per lane {newest_build, newest_build_ts, age_days}, read from each build's harvest.json (build_ts is the BUILD's start,
    not the harvest time), so "the store stopped advancing" is measured against the build, not against this script's last run."""
    out = {}
    for job in JOBS:
        newest_n, newest_ts = None, None
        for hj in glob.glob(os.path.join(_store_root(), job, "*", "harvest.json")):
            try:
                with open(hj, encoding="utf-8") as f:
                    d = json.load(f)
                n, ts = int(d.get("build") or 0), float(d.get("build_ts") or 0)
            except (OSError, ValueError, TypeError):
                continue
            if newest_n is None or n > newest_n:
                newest_n, newest_ts = n, ts
        if newest_n is not None:
            out[job] = {
                "newest_build": newest_n,
                "newest_build_ts": newest_ts,
                "age_days": round((time.time() - newest_ts) / 86400.0, 1) if newest_ts else None,
                "retention_days": RETENTION_DAYS.get(job),
            }
    return out


def _load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            d = json.load(f)
        return int(d.get("consecutive_failures", 0)), d.get("first_failure_at")
    except (OSError, ValueError, TypeError):
        return 0, None


def _save_state(n, first_at, ok, summary, gap_state=None, gap_state_before=None):
    try:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "consecutive_failures": n,
                    "first_failure_at": first_at,
                    "last_run_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_run_epoch": time.time(),
                    "last_ok": ok,
                    "last_ok_at": time.strftime("%Y-%m-%d %H:%M:%S") if ok else None,
                    "last_ok_epoch": time.time() if ok else None,
                    "last_summary": summary,
                    "jobs": JOBS,
                    "store": _store_freshness(),
                    # clean | store-only | rescuable | error | unknown: the verdict AFTER this run's fix, and the one found on arrival
                    "gap_state": gap_state,
                    "gap_state_before": gap_state_before,
                },
                f,
                indent=1,
            )
    except OSError:
        pass


def _clear_sentinel():
    try:
        if os.path.exists(SENTINEL):
            os.remove(SENTINEL)
    except OSError:
        pass


def _write_sentinel(n, first_at, summary, detail):
    """One discoverable file naming what broke, since when, and the deadline."""
    try:
        with open(SENTINEL, "w", encoding="utf-8", errors="replace") as f:
            f.write(
                f"SystemTest cold-store HARVEST has failed {n} consecutive run(s).\n"
                f"first failure : {first_at}\n"
                f"latest        : {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"log           : {LOG}\n\n"
                f"summary: {summary or '(none)'}\n\n"
                "Jenkins keeps REG / REG2 / MAC2-SSH builds 7 days and LOCAL1 / LOCAL2 / MAC2 14 days; every day this stays\n"
                "broken, the builds that fall off the far end are lost for good.\n\n"
                "Check, in this order:\n"
                "  1. python grs_jenkins.py jobs DEV      (job renamed? 404?)\n"
                "  2. python system_test_db/harvest.py pull <job>     (run it by hand)\n"
                "  3. the output below\n\n"
                "Job aliases live in grs_jenkins.py ALIASES (one source, never copied).\n"
                "This file is deleted by the next successful run.\n\n"
                f"--- last output ---\n{(detail or '').strip()[:2000]}\n"
            )
    except OSError:
        pass


def log(msg):
    os.makedirs(LOG_DIR, exist_ok=True)
    if os.path.isfile(LOG) and os.path.getsize(LOG) > MAX_LOG_BYTES:
        try:
            os.replace(LOG, LOG + ".1")
        except OSError:
            pass
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}"
    with open(LOG, "a", encoding="utf-8", errors="replace") as f:
        f.write(line + "\n")
    if sys.stdout is not None:
        try:
            print(line)
        except (OSError, ValueError):
            pass


def run(cmd, cwd=None, timeout=1800):
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
    )


def _summary_line(stdout, prefix="[pull]"):
    """The tool's own one-line summary (it carries the counts), or a short tail when it never printed one. Exit code 0 alone is
    not evidence: a step can exit 0 having done nothing."""
    for ln in reversed((stdout or "").splitlines()):
        if ln.startswith(prefix):
            return ln.strip()
    return ((stdout or "").strip()[-160:]) or "(no summary line)"


def _audit(gaps_tool):
    """Run `db.py gaps` and map its output to a verdict: clean | store-only | rescuable | error | unknown."""
    if not os.path.isfile(gaps_tool):
        return "unknown", ""
    gr = run([sys.executable, gaps_tool, "gaps"], timeout=900)
    out = (gr.stdout or "") + (gr.stderr or "")
    if gr.returncode != 0:
        log(f"      gap audit rc={gr.returncode} (non-fatal): {out.strip()[-200:]}")
        return "error", out
    if "ACT NOW" in out:
        return "rescuable", out
    if "Recoverable without a deadline" in out:
        return "store-only", out
    return "clean", out


def _fail(summary, detail):
    """Record a failure; from ALARM_AFTER failures in a row, also write the sentinel file."""
    n, first_at = _load_state()
    n += 1
    first_at = first_at or time.strftime("%Y-%m-%d %H:%M:%S")
    _save_state(n, first_at, ok=False, summary=summary)
    if n >= ALARM_AFTER:
        _write_sentinel(n, first_at, summary, detail)
        log(f"      ALARM: {n} consecutive failure(s), wrote {SENTINEL}")


def main():
    argv = sys.argv[1:]
    if argv and argv[0] != "run":
        print(f"unknown argument {argv[0]!r}; use: run")
        return 2
    # A crash anywhere below must leave a trace: the log, the state and the sentinel are written by this process, so a crash
    # that is not recorded here looks like a day that never happened.
    try:
        return _main()
    except BaseException as e:  # noqa: BLE001 - deliberately including KeyboardInterrupt
        import traceback

        detail = traceback.format_exc()
        try:
            log(f"rc=1  CRASHED: {type(e).__name__}: {str(e)[:200]}")
            for ln in detail.splitlines()[-12:]:
                log(f"  | {ln}")
        except Exception:  # noqa: BLE001
            pass
        _fail(f"CRASHED: {type(e).__name__}", detail)
        return 1


def _main():
    if not os.path.isfile(HARVEST):
        log(f"rc=1  harvest.py NOT FOUND at {HARVEST}")
        _fail("harvest.py NOT FOUND", f"expected at {HARVEST}")
        return 1

    r = run([sys.executable, HARVEST, "pull"] + JOBS)
    summary = ""
    for ln in (r.stdout or "").splitlines():
        if ln.startswith("[pull]"):
            summary = ln.strip()
    if r.returncode != 0 or not summary:
        log(f"rc={r.returncode}  {summary or '(no summary line)'}")
        for stream in (r.stdout, r.stderr):
            for ln in (stream or "").splitlines()[-15:]:
                log(f"  | {ln}")
        _fail(summary, (r.stdout or "") + "\n" + (r.stderr or ""))
        return r.returncode or 1
    log(f"rc=0  {summary}")

    # The pull above only moves forward. The audit sees the holes in the middle of the window (a finished build that was never
    # pulled and never ingested), and this process already holds the Jenkins connection, so it acts on the verdict: a
    # rescuable build is pulled again (the download is what shows whether it carries data), a store-only build is replayed
    # into the DB.
    gaps_tool = os.path.join(_HERE, "system_test_db", "db.py")
    gap_state, gap_out = _audit(gaps_tool)
    gap_state_before = gap_state
    if gap_state in ("rescuable", "store-only"):
        if gap_state == "rescuable":
            log("      GAP AUDIT: builds Jenkins still serves are in NEITHER store nor DB")
            for ln in gap_out.splitlines():
                if "RESCUABLE NOW" in ln:
                    log(f"      | {ln.strip()}")
            rr = run([sys.executable, HARVEST, "pull"] + JOBS)
            log(f"      -> re-pull rc={rr.returncode}: {_summary_line(rr.stdout)}")
        if gap_state == "store-only" or gap_state_before == "rescuable":
            # Replaying the store writes old builds into the live DB and moves report numbers: only when asked for.
            if os.environ.get("GRS_DB_HARVEST_AUTO_INGEST") == "1":
                ir = run([sys.executable, HARVEST, "ingest-all"])
                log(f"      -> ingest-all rc={ir.returncode}: {_summary_line(ir.stdout, '[ingest-all]')}")
            else:
                log("      -> store holds builds the DB lacks; not replayed (set GRS_DB_HARVEST_AUTO_INGEST=1 to replay)")
        gap_state, gap_out = _audit(gaps_tool)
        log(f"      gap audit after remediation: {gap_state} (was {gap_state_before})")
    elif gap_state == "clean":
        log("      gap audit clean (every finished build is in the DB or accounted for)")
    _save_state(0, None, ok=True, summary=summary, gap_state=gap_state, gap_state_before=gap_state_before)
    _clear_sentinel()
    return 0


if __name__ == "__main__":
    sys.exit(main())
