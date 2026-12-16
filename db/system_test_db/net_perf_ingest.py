"""Ingest interop network-performance records into the results DB.

Why a second entry point
------------------------
``ingest.load_build`` parses a SystemTest build: it needs ``iterations_*.ndjson``
and raises ``NoData`` when there is none. An interop build has none -- what it
has is ``backup_nsc_<host>_<ts>.zip``, and inside it the
``net_perf.json.<transport>`` files the lane leaves in ``C:\\backup_nsc`` for
exactly this reason (that folder is what the interop job already zips into the
artifact it archives, so keeping the records needed no Jenkins change).

Identity
--------
``run_id``   from ``slack_meta.json``'s ``build_url`` -- the job already archives
             it -- e.g. ``INTEROP/RUNNER-314``; the build number is the last path
             segment. Missing metadata is not fatal: the run is then keyed by the
             backup zip's own name, which is still unique per build.
``release``  from the record's own fingerprint ``CLIENT_VERSION``, the same
             derivation ``ingest`` uses (``144.0.1.2870`` -> ``release-144``).

Stale records
-------------
``C:\\backup_nsc`` persists on the target between builds, so a build that dies
before the harness writes still zips the previous build's ``net_perf.json``.
The harness stamps the record with its Jenkins build; a record stamped with a
different build than ``slack_meta.json`` is refused, never filed under this
build's run_id. An unstamped record (older harness, hand-run) is kept and
reported as unverified.

Grain
-----
``net_perf_run``           one row per (run_id, transport)
``net_perf_measurement``   one row per (path, probe, metric) -- a number plus
                           its spread, never a bare average
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import zipfile
from urllib.parse import urlsplit

RECORD_NAME = "net_perf.json"
# The stack-only control the pre-run records before the products are installed.
# It rides the same backup zip, so it needs its own name and its own run_id.
BASELINE_RECORD_NAME = "net_perf.baseline.json"
# The state before the client is installed, recorded by the pre-run that runs
# before the install. Same zip, same need for its own name and run_id.
NOCLIENT_RECORD_NAME = "net_perf.noclient.json"
META_NAME = "slack_meta.json"


class NoData(Exception):
    """Nothing in this directory to ingest.

    Deliberately not ``ingest.NoData``: the type is raised on the parsing path,
    and importing ``ingest`` there would drag in the GRS checkout for a file
    that needs none. Only ``ingest.main`` calls this module, and it calls
    ``main()``, which handles this itself.
    """


def _ingest():
    """The sibling SystemTest parser, imported lazily.

    ``ingest``'s module level resolves the GRS checkout (health_gate,
    test_data), so a top-level import here would make parsing a net_perf record
    -- pure file handling -- need the whole suite. Only the release helpers and
    the ``NoData`` type are borrowed, and only on the paths that touch the DB
    or the release label.
    """
    import ingest

    return ingest


# ─────────────────────────── artifact -> model ───────────────────────────


def _read_zip_json(zf, name):
    with zf.open(name) as handle:
        return json.loads(handle.read().decode("utf-8", "replace"))


def _transport_of(name, record):
    """``net_perf.json.tls`` -> 'tls'; a bare name asks the record.

    Both the product record and the baseline carry the same transport suffix;
    the prefix says which record it is, not which transport.
    """
    base = os.path.basename(name)
    for prefix in (NOCLIENT_RECORD_NAME, BASELINE_RECORD_NAME, RECORD_NAME):
        if base == prefix:
            return ((record.get("fingerprint") or {}).get("TUNNEL_PROTOCOL") or "unknown").lower()
        if base.startswith(prefix + "."):
            return base[len(prefix) + 1 :].lower()
    return "unknown"


def _is_baseline(name):
    base = os.path.basename(name)
    return base == BASELINE_RECORD_NAME or base.startswith(BASELINE_RECORD_NAME + ".")


def _is_noclient(name):
    base = os.path.basename(name)
    return base == NOCLIENT_RECORD_NAME or base.startswith(NOCLIENT_RECORD_NAME + ".")


def _is_record(name):
    base = os.path.basename(name)
    return _is_baseline(name) or _is_noclient(name) or base == RECORD_NAME or base.startswith(RECORD_NAME + ".")


def _build_identity(build_dir, backup_paths):
    """(run_id, build_number, job_path) for this build directory; any may be None.

    ``db.py fetch`` hands us the unzipped ``unz/`` folder while ``slack_meta.json``
    stays one level up in the download root, so both are checked -- nearest
    first, and the first file that names a build wins. The zip-name fallback is
    unique per build but unreadable, which is why the metadata wins.

    ``build_number`` is what lets a record prove it came from THIS build: the
    harness stamps it into the record, because ``C:\\backup_nsc`` survives
    between builds and a build that dies before the harness writes would
    otherwise carry the previous build's numbers in its own artifact.

    ``job_path`` ('INTEROP/RUNNER') is stored so ``db.py import-all`` can skip a
    build already in the DB before downloading it; a net_perf run has no
    test_run row to dedupe on.
    """
    run_id = build_number = job_path = None
    for meta_path in (
        os.path.join(build_dir, META_NAME),
        os.path.join(os.path.dirname(os.path.abspath(build_dir)), META_NAME),
    ):
        if not os.path.isfile(meta_path):
            continue
        try:
            with open(meta_path, encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, ValueError):
            continue
        url = meta.get("build_url") or ""
        if not url:
            continue
        # http://host/job/INTEROP/job/RUNNER/314/ -> INTEROP/RUNNER-314, 314
        path = urlsplit(url).path if "//" in url else url
        parts = [p for p in path.split("/") if p and p != "job"]
        if len(parts) >= 2 and parts[-1].isdigit():
            job_path = "/".join(parts[:-1])
            run_id = f"{job_path}-{parts[-1]}"
            build_number = int(parts[-1])
            break
    if not run_id and backup_paths:
        stem = os.path.basename(backup_paths[0])
        run_id = os.path.splitext(stem)[0]
    return run_id, build_number, job_path


def _client_version_of(record):
    """The installed client version, or "". The release label is derived from it
    at insert time, so parsing never needs the SystemTest parser."""
    return (record.get("fingerprint") or {}).get("CLIENT_VERSION") or ""


def _interop_of(record):
    """(combo, title) of the interop combination the numbers were taken under.

    The harness stamps ``{"interop": {"combo", "title"}}`` from the lane's
    NET_PERF_INTEROP_* env. Both are None for a hand run that named neither --
    the columns stay NULL rather than empty strings, so "not recorded" is not
    confused with a recorded empty value.
    """
    interop = record.get("interop") or {}
    combo = (interop.get("combo") or "").strip() or None
    title = (interop.get("title") or "").strip() or None
    return combo, title


def _wanted(name, role):
    if not _is_record(name):
        return False
    if role == "baseline":
        return _is_baseline(name)
    if role == "noclient":
        return _is_noclient(name)
    return not _is_baseline(name) and not _is_noclient(name)


def _records_in_dir(build_dir, role="product"):
    """[(transport, record)] from loose files, for a dir ``db.py fetch`` unzipped."""
    found = []
    for root, _dirs, files in os.walk(build_dir):
        for name in files:
            if not _wanted(name, role):
                continue
            path = os.path.join(root, name)
            try:
                with open(path, encoding="utf-8") as handle:
                    record = json.load(handle)
            except (OSError, ValueError):
                continue
            found.append((_transport_of(name, record), record))
    return found


def _records_in_zips(build_dir, role="product"):
    """[(transport, record)] from every backup zip under ``build_dir``."""
    found = []
    for path in sorted(glob.glob(os.path.join(build_dir, "**", "backup_nsc_*.zip"), recursive=True)):
        try:
            with zipfile.ZipFile(path) as zf:
                for name in zf.namelist():
                    if not _wanted(name, role):
                        continue
                    try:
                        record = _read_zip_json(zf, name)
                    except ValueError:
                        continue
                    found.append((_transport_of(name, record), record))
        except (OSError, zipfile.BadZipFile):
            continue
    return found


def discover(build_dir, role="product"):
    """[(transport, record)] for one build, one record per transport.

    Both layouts occur: the raw download root (record inside
    ``backup_nsc_*.zip``) and the unzipped ``unz/`` tree ``db.py fetch`` passes
    to ingest (record as a loose file). Should both hold the same transport --
    a backup zip and an extracted copy of it -- the last one read wins; they are
    the same record.

    ``role`` selects the product measurement (default) or the stack-only
    baseline, which the pre-run writes as ``net_perf.baseline.json*``.
    """
    by_transport = {}
    for transport, record in _records_in_dir(build_dir, role) + _records_in_zips(build_dir, role):
        by_transport[transport] = record
    return list(by_transport.items())


def _stamp_of(record):
    """The build number the harness stamped into the record, or None.

    The harness runs inside the Jenkins build, so it can write
    ``{"build": {"number": ...}}``. Records from before that stamp existed have
    no ``build`` block; they are accepted (nothing better to compare) and the
    caller is told they could not be verified.
    """
    build = record.get("build") or {}
    number = build.get("number")
    return int(number) if str(number or "").isdigit() else None


def load_build(build_dir, role="product"):
    """Parse one interop build directory into a model ready for insert.

    Raises ``NoData`` when the directory carries no record for ``role``, so a
    caller can fall through to it after a SystemTest parse says the same, and
    the baseline lookup can simply find nothing on an older build.

    A record stamped with a DIFFERENT build than ``slack_meta.json`` is refused,
    not filed: ``C:\\backup_nsc`` persists on the target, so a build that dies
    before its harness writes still zips the previous build's numbers, and
    taking those under this build's run_id would be a wrong number that looks
    right. Stale records are named in the model so the CLI can print them.

    The baseline shares the build with the product measurement, so it gets a
    distinct run_id (``<run_id>-baseline``): ``net_perf_run`` is unique on
    (run_id, transport), and the page pairs the two by the Jenkins build.
    """
    records = discover(build_dir, role)
    name = {"baseline": BASELINE_RECORD_NAME, "noclient": NOCLIENT_RECORD_NAME}.get(role, RECORD_NAME)
    if not records:
        raise NoData(f"no {name}* file or backup_nsc_*.zip member under {build_dir}")
    backups = sorted(glob.glob(os.path.join(build_dir, "**", "backup_nsc_*.zip"), recursive=True))
    run_id, build_number, job_path = _build_identity(build_dir, backups)

    fresh, stale = [], []
    for transport, record in records:
        stamp = _stamp_of(record)
        if build_number is not None and stamp is not None and stamp != build_number:
            stale.append((transport, stamp))
            continue
        fresh.append((transport, record))
    if not fresh:
        raise NoData(
            f"every {name}* under {build_dir} belongs to another build "
            f"({', '.join(f'{t}: build {n}' for t, n in stale)}); this directory is build {build_number}. "
            "The file is stale -- left in C:\\backup_nsc by a previous run."
        )
    if role in ("baseline", "noclient") and run_id:
        run_id = f"{run_id}-{role}"
    return {
        "run_id": run_id,
        "role": role,
        "client_version": _client_version_of(fresh[0][1]),
        "records": fresh,
        "stale": stale,
        "jenkins_job": job_path,
        "build_number": build_number,
        "unstamped": [t for t, r in fresh if _stamp_of(r) is None],
    }


# ─────────────────────────── model -> DB ───────────────────────────


def _rows(record):
    """(path, probe, metric, value, min, max, n) tuples for one record."""
    out = []

    def add(summary, path, probe):
        if not summary:
            return
        out.append(
            (
                path,
                probe,
                "median_mibs",
                summary.get("median_mibs"),
                summary.get("min_mibs"),
                summary.get("max_mibs"),
                summary.get("n"),
            )
        )
        # Endpoint CPU sampled during the same downloads. Absent on records
        # written before the probe started sampling it -- a missing CPU is not
        # a zero, so it is skipped rather than defaulted.
        for key in ("cpu_pct", "cpu_max_pct"):
            value = summary.get(key)
            if value is not None:
                out.append((path, probe, key, value, None, None, summary.get("n")))

    add(record.get("bulk"), "bypassed", "bulk")
    add(record.get("steered_bulk"), "steered", "bulk")
    # Upload through the tunnel, when the lane has a PUT target. Its own probe
    # name so a download and an upload never land on the same (path, probe).
    add(record.get("upload"), "steered", "upload")
    for metric, value in (record.get("short") or {}).items():
        out.append(("bypassed", "short", metric, value, None, None, None))
    return out


def insert_model(conn, model, release_label=None, replace=False, commit=True):
    """Write one model. Idempotent per (run_id, transport): re-ingest replaces."""
    cur = conn.cursor()
    # The label is derived here, not at parse time: it is the only step that
    # needs the SystemTest parser, and this is the path that already has it.
    label = release_label or model.get("release")
    if not label:
        label = _ingest()._release_from_version(model.get("client_version") or "")
    release_id = _ingest()._release_id(cur, label) if label else None

    if replace:
        cur.execute("DELETE FROM net_perf_run WHERE run_id = %s", (model["run_id"],))

    written = 0
    for transport, record in model["records"]:
        cur.execute(
            """
            INSERT INTO net_perf_run
                (run_id, transport, jenkins_job, jenkins_build,
                 interop_combo, interop_title,
                 release_id, client_config, fingerprint, sink)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (run_id, transport) DO UPDATE
                SET jenkins_job = EXCLUDED.jenkins_job,
                    jenkins_build = EXCLUDED.jenkins_build,
                    interop_combo = EXCLUDED.interop_combo,
                    interop_title = EXCLUDED.interop_title,
                    release_id = EXCLUDED.release_id,
                    client_config = EXCLUDED.client_config,
                    fingerprint = EXCLUDED.fingerprint,
                    sink = EXCLUDED.sink
            -- recorded_at is deliberately NOT refreshed: it means "when this run
            -- was first ingested", and the card orders by it. A re-ingest must
            -- not move a week-old run to the top of the page.
            RETURNING id
            """,
            (
                model["run_id"],
                transport,
                model.get("jenkins_job"),
                model.get("build_number"),
                *_interop_of(record),
                release_id,
                (record.get("fingerprint") or {}).get("CLIENT_CONFIG"),
                json.dumps(record.get("fingerprint") or {}),
                json.dumps(record.get("sink") or {}),
            ),
        )
        net_perf_run_id = cur.fetchone()[0]
        cur.execute("DELETE FROM net_perf_measurement WHERE net_perf_run_id = %s", (net_perf_run_id,))
        for row in _rows(record):
            cur.execute(
                """
                INSERT INTO net_perf_measurement
                    (net_perf_run_id, path, probe, metric, value, min_value, max_value, samples_n)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (net_perf_run_id, *row),
            )
            written += 1

    if commit:
        conn.commit()
    return {"run_id": model["run_id"], "transports": len(model["records"]), "measurements": written}


# ─────────────────────────── CLI ───────────────────────────


def main(argv, prior_no_data=None):
    """Same argument surface as ``ingest.main`` so ``db.py ingest <dir>`` reaches
    this module without a new subcommand.

    ``prior_no_data`` is the ``ingest.NoData`` that sent the caller here: an
    interop build legitimately has no SystemTest ndjson, so that reason is only
    worth printing when this parser finds nothing either.
    """
    ap = argparse.ArgumentParser(
        description="Ingest an interop build's network-performance records."
    )
    ap.add_argument("build_dir", help="dir containing backup_nsc_*.zip (and slack_meta.json)")
    ap.add_argument("--release", help="release label e.g. release-144 (links the run to a release)")
    ap.add_argument("--replace", action="store_true", help="overwrite if this run_id exists")
    ap.add_argument("--dry-run", action="store_true", help="parse + print summary, no DB")
    ap.add_argument(
        "--check-insert",
        action="store_true",
        help="run the real INSERTs inside a transaction, then ROLLBACK",
    )
    ap.add_argument(
        "--expect-build",
        type=int,
        help="build number this dir is supposed to be (`db.py fetch` parity). When the record "
        "carries its own build stamp, a different one is refused",
    )
    a = ap.parse_args(argv)

    try:
        model = load_build(a.build_dir)
    except NoData as e:
        print(f"[no-data] {prior_no_data or e}")
        return 3
    if not model["run_id"]:
        print(f"[no-data] cannot establish a run_id for {a.build_dir}")
        return 3

    # The stack-only control is optional: an older build (or a lane that has
    # not adopted the pre-run) simply has no baseline record.
    try:
        baseline = load_build(a.build_dir, role="baseline")
    except NoData:
        baseline = None
    if baseline is not None and not baseline["run_id"]:
        baseline = None

    # The no-client state is optional in the same way: a build from before the
    # pre-run existed has none, and the pre-run skips when a client is present.
    try:
        noclient = load_build(a.build_dir, role="noclient")
    except NoData:
        noclient = None
    if noclient is not None and not noclient["run_id"]:
        noclient = None

    if (
        a.expect_build is not None
        and model.get("build_number") is not None
        and a.expect_build != model["build_number"]
    ):
        print(
            f"[no-data] {RECORD_NAME}* under {a.build_dir} is build {model['build_number']}, "
            f"expected {a.expect_build}"
        )
        return 3
    for transport, stamp in model.get("stale") or []:
        print(f"[warn] {transport} record belongs to build {stamp}, not {model.get('build_number')}: skipped")
    for transport in model.get("unstamped") or []:
        print(f"[warn] {transport} record carries no build stamp; cannot verify it came from this build")

    release = a.release or _ingest()._release_from_version(model.get("client_version") or "")
    print(
        f"[parsed] run_id={model['run_id']}  release={release}  "
        f"transports={len(model['records'])}"
    )
    if not release:
        # The card joins release, so a NULL release_id means an ingested run that
        # no report page can show. Say so instead of printing a bare [ok].
        print("[warn] no CLIENT_VERSION in the record and no --release given; the run will not appear on any release page")
    for transport, record in model["records"]:
        bulk = record.get("bulk") or {}
        steered = record.get("steered_bulk") or {}
        print(
            f"  - {transport:5} bulk={bulk.get('median_mibs')} MiB/s "
            f"(n={bulk.get('n')})  steered={steered.get('median_mibs')} MiB/s  "
            f"client={((record.get('fingerprint') or {}).get('CLIENT_VERSION'))!r}"
        )
    if baseline is not None:
        print(f"[parsed] baseline run_id={baseline['run_id']}  transports={len(baseline['records'])}")
        for transport, record in baseline["records"]:
            bulk = record.get("bulk") or {}
            steered = record.get("steered_bulk") or {}
            print(
                f"  - baseline {transport:5} bulk={bulk.get('median_mibs')} MiB/s "
                f"steered={steered.get('median_mibs')} MiB/s"
            )
    if noclient is not None:
        print(f"[parsed] noclient run_id={noclient['run_id']}  transports={len(noclient['records'])}")
        for transport, record in noclient["records"]:
            bulk = record.get("bulk") or {}
            steered = record.get("steered_bulk") or {}
            print(
                f"  - noclient {transport:5} bulk={bulk.get('median_mibs')} MiB/s "
                f"steered={steered.get('median_mibs')} MiB/s"
            )

    if a.dry_run:
        print("[dry-run] no DB writes")
        return 0

    import dbconn

    conn = dbconn.connect()
    try:
        result = insert_model(
            conn, model, release_label=a.release, replace=a.replace, commit=not a.check_insert
        )
        if baseline is not None:
            insert_model(
                conn, baseline, release_label=a.release, replace=a.replace, commit=not a.check_insert
            )
        if noclient is not None:
            # The no-client record carries no CLIENT_VERSION (there is no
            # client), so its own release lookup finds nothing. Use the
            # build's release so the row is not filtered out of the page.
            insert_model(
                conn, noclient, release_label=a.release or release, replace=a.replace, commit=not a.check_insert
            )
        if a.check_insert:
            conn.rollback()
            print("[check-insert] OK")
        else:
            print(
                f"[ok] ingested run_id={result['run_id']} "
                f"transports={result['transports']} measurements={result['measurements']}"
            )
            if baseline is not None:
                print(f"[ok] ingested baseline run_id={baseline['run_id']}")
            if noclient is not None:
                print(f"[ok] ingested noclient run_id={noclient['run_id']}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main(sys.argv[1:]))
