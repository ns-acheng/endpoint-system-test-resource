"""Regression tests for net_perf_ingest -- parsing only, no DB, no GRS checkout.

An interop build has no SystemTest ndjson; the identity of the run and the
location of the record are therefore the two things that can go wrong silently.
Both are pinned here, against the two layouts that actually occur: the raw
download root (record inside backup_nsc_*.zip) and the unzipped ``unz/`` tree
``db.py fetch`` hands to ingest (record as a loose file).
"""

import json
import os
import sys
import tempfile
import unittest
import zipfile

_DBDIR = os.path.join(os.path.dirname(__file__), "..", "system_test_db")
sys.path.insert(0, _DBDIR)

import net_perf_ingest as npi  # noqa: E402

TLS = {
    "fingerprint": {
        "CLIENT_VERSION": "144.0.1.2870 (64-bit)",
        "CLIENT_CONFIG": "GRS-CC2-VDI-A",
        "TUNNEL_PROTOCOL": "TLS",
        "RSC_IPV4": "True",
        "MAPS_REPORTING": "1",
    },
    "bulk": {"n": 12, "median_mibs": 559.8, "min_mibs": 540.1, "max_mibs": 580.2},
    "steered_bulk": {"n": 12, "median_mibs": 179.2, "min_mibs": 170.0, "max_mibs": 190.4},
    "short": {"newconn_ms_per_req": 3.921, "keepalive_ms_per_req": 1.204},
    "sink": {"bulk": "http://10.136.209.50/big.bin"},
}
DTLS = {
    "fingerprint": {"CLIENT_VERSION": "144.0.1.2870 (64-bit)", "TUNNEL_PROTOCOL": "DTLS"},
    "bulk": {"n": 12, "median_mibs": 613.6, "min_mibs": 600.0, "max_mibs": 630.0},
    "steered_bulk": None,
    "short": {"newconn_ms_per_req": 3.816},
    "sink": {"bulk": "http://10.136.209.50/big.bin"},
}


def _zip(path, members):
    with zipfile.ZipFile(path, "w") as zf:
        for name, payload in members.items():
            zf.writestr(name, json.dumps(payload))


class _TempDir(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.addCleanup(self._tmp.cleanup)


class TestDiscover(_TempDir):
    def test_record_inside_backup_zip(self):
        _zip(
            os.path.join(self.dir, "backup_nsc_W11-INTEROP_1.zip"),
            {
                "netskope_backup_1/stagent/net_perf.json.tls": TLS,
                "netskope_backup_1/stagent/net_perf.json.dtls": DTLS,
            },
        )
        found = dict(npi.discover(self.dir))
        self.assertEqual(sorted(found), ["dtls", "tls"])
        self.assertEqual(found["tls"]["bulk"]["median_mibs"], 559.8)

    def test_record_as_loose_file_in_unzipped_tree(self):
        """db.py fetch passes unz/; the zip stays in the parent, so the record is loose."""
        sub = os.path.join(self.dir, "unz", "netskope_backup_1", "stagent")
        os.makedirs(sub)
        with open(os.path.join(sub, "net_perf.json.dtls"), "w", encoding="utf-8") as f:
            json.dump(DTLS, f)
        found = dict(npi.discover(self.dir))
        self.assertEqual(list(found), ["dtls"])

    def test_bare_record_names_its_transport(self):
        """An older harness wrote net_perf.json with no suffix; the fingerprint decides."""
        os.makedirs(os.path.join(self.dir, "unz"))
        with open(os.path.join(self.dir, "unz", "net_perf.json"), "w", encoding="utf-8") as f:
            json.dump(DTLS, f)
        self.assertEqual(list(dict(npi.discover(self.dir))), ["dtls"])

    def test_one_record_per_transport(self):
        """A zip plus an extracted copy of the same record is one measurement, not two."""
        _zip(os.path.join(self.dir, "backup_nsc_1.zip"), {"x/net_perf.json.tls": TLS})
        os.makedirs(os.path.join(self.dir, "unz"))
        with open(os.path.join(self.dir, "unz", "net_perf.json.tls"), "w", encoding="utf-8") as f:
            json.dump(TLS, f)
        self.assertEqual(len(npi.discover(self.dir)), 1)

    def test_no_record_is_empty_not_an_error(self):
        self.assertEqual(npi.discover(self.dir), [])

    def test_the_baseline_is_separate_from_the_product_record(self):
        # The pre-run writes net_perf.baseline.json.* beside net_perf.json.*;
        # one is the stack-only control, the other the slot's measurement.
        _zip(
            os.path.join(self.dir, "backup_nsc_1.zip"),
            {
                "x/net_perf.json.tls": TLS,
                "x/net_perf.baseline.json.tls": dict(TLS, interop={"combo": "baseline", "role": "baseline"}),
            },
        )
        product = dict(npi.discover(self.dir))
        baseline = dict(npi.discover(self.dir, role="baseline"))
        self.assertEqual(list(product), ["tls"])
        self.assertEqual(list(baseline), ["tls"])
        self.assertIsNone(product["tls"].get("interop"))
        self.assertEqual(baseline["tls"]["interop"]["combo"], "baseline")

    def test_the_noclient_record_is_its_own_role(self):
        # The pre-run before the install writes net_perf.noclient.json.direct
        # beside the other records; it must not be filed as a product or a
        # baseline.
        _zip(
            os.path.join(self.dir, "backup_nsc_1.zip"),
            {
                "x/net_perf.json.tls": TLS,
                "x/net_perf.noclient.json.direct": dict(
                    TLS, interop={"combo": "noclient", "role": "noclient"}
                ),
            },
        )
        product = dict(npi.discover(self.dir))
        noclient = dict(npi.discover(self.dir, role="noclient"))
        self.assertEqual(list(product), ["tls"])
        self.assertEqual(list(noclient), ["direct"])
        self.assertEqual(noclient["direct"]["interop"]["combo"], "noclient")


class TestRunIdentity(_TempDir):
    def _meta(self, path, url):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"build_url": url}, f)

    def test_build_url_with_host(self):
        """The host must not leak into the run_id (it did: 'http:/host/INTEROP/RUNNER-314')."""
        self._meta(
            os.path.join(self.dir, "slack_meta.json"),
            "http://10.136.208.148:8080/job/INTEROP/job/RUNNER/314/",
        )
        self.assertEqual(npi._build_identity(self.dir, []), ("INTEROP/RUNNER-314", 314, "INTEROP/RUNNER"))

    def test_metadata_one_level_up(self):
        """db.py fetch hands over unz/; slack_meta.json stays in the download root."""
        sub = os.path.join(self.dir, "unz")
        os.makedirs(sub)
        self._meta(
            os.path.join(self.dir, "slack_meta.json"),
            "http://jenkins/job/INTEROP/job/RUNNER/7/",
        )
        self.assertEqual(npi._build_identity(sub, []), ("INTEROP/RUNNER-7", 7, "INTEROP/RUNNER"))

    def test_nearest_metadata_wins_when_both_are_present(self):
        """A stale slack_meta.json one level up must not override the build dir's own."""
        sub = os.path.join(self.dir, "unz")
        os.makedirs(sub)
        self._meta(
            os.path.join(self.dir, "slack_meta.json"),
            "http://jenkins/job/INTEROP/job/RUNNER/313/",
        )
        self._meta(
            os.path.join(sub, "slack_meta.json"),
            "http://jenkins/job/INTEROP/job/RUNNER/314/",
        )
        self.assertEqual(npi._build_identity(sub, []), ("INTEROP/RUNNER-314", 314, "INTEROP/RUNNER"))

    def test_falls_back_to_the_zip_name(self):
        backup = os.path.join(self.dir, "backup_nsc_W11-INTEROP_20261203.zip")
        _zip(backup, {"x/net_perf.json.tls": TLS})
        self.assertEqual(npi._build_identity(self.dir, [backup])[0], "backup_nsc_W11-INTEROP_20261203")


class TestStaleRecords(_TempDir):
    """C:\\backup_nsc survives between builds; the stamp is what stops a stale file being filed."""

    def _meta(self, url):
        with open(os.path.join(self.dir, "slack_meta.json"), "w", encoding="utf-8") as f:
            json.dump({"build_url": url}, f)

    def _record(self, name, build_number=None):
        record = dict(TLS)
        if build_number is not None:
            record["build"] = {"job": "INTEROP/RUNNER", "number": str(build_number)}
        os.makedirs(os.path.join(self.dir, "unz"), exist_ok=True)
        with open(os.path.join(self.dir, "unz", name), "w", encoding="utf-8") as f:
            json.dump(record, f)

    def test_stale_record_is_refused(self):
        self._meta("http://jenkins/job/INTEROP/job/RUNNER/314/")
        self._record("net_perf.json.tls", build_number=313)
        with self.assertRaises(Exception) as ctx:
            npi.load_build(self.dir)
        self.assertIn("build 313", str(ctx.exception))
        self.assertIn("build 314", str(ctx.exception))

    def test_stamped_record_for_this_build_is_kept(self):
        self._meta("http://jenkins/job/INTEROP/job/RUNNER/314/")
        self._record("net_perf.json.tls", build_number=314)
        model = npi.load_build(self.dir)
        self.assertEqual(len(model["records"]), 1)
        self.assertEqual(model["stale"], [])

    def test_the_model_carries_the_jenkins_identity(self):
        # import-all dedupes a net_perf run through these two values; without
        # them the 5-minute poll re-downloads the build forever.
        self._meta("http://jenkins/job/INTEROP/job/RUNNER/314/")
        self._record("net_perf.json.tls", build_number=314)
        model = npi.load_build(self.dir)
        self.assertEqual(model["jenkins_job"], "INTEROP/RUNNER")
        self.assertEqual(model["build_number"], 314)

    def test_unstamped_record_is_kept_and_named(self):
        """Older harness: no stamp. Keep it, but say it could not be verified."""
        self._meta("http://jenkins/job/INTEROP/job/RUNNER/314/")
        self._record("net_perf.json.tls")
        model = npi.load_build(self.dir)
        self.assertEqual(model["unstamped"], ["tls"])

    def test_mixed_stale_and_fresh_keeps_only_fresh(self):
        self._meta("http://jenkins/job/INTEROP/job/RUNNER/314/")
        self._record("net_perf.json.tls", build_number=313)
        self._record("net_perf.json.dtls", build_number=314)
        model = npi.load_build(self.dir)
        self.assertEqual([t for t, _ in model["records"]], ["dtls"])
        self.assertEqual(model["stale"], [("tls", 313)])


class TestBaselineRun(_TempDir):
    """The stack-only control is a second run of the same build, not a column."""

    def _meta(self, url):
        with open(os.path.join(self.dir, "slack_meta.json"), "w", encoding="utf-8") as f:
            json.dump({"build_url": url}, f)

    def _baseline(self, name="net_perf.baseline.json.tls", build_number=314):
        record = dict(
            TLS,
            interop={"combo": "baseline", "title": "Interop baseline / stack only", "role": "baseline"},
        )
        record["build"] = {"job": "INTEROP/RUNNER", "number": str(build_number)}
        os.makedirs(os.path.join(self.dir, "unz"), exist_ok=True)
        with open(os.path.join(self.dir, "unz", name), "w", encoding="utf-8") as f:
            json.dump(record, f)

    def test_the_baseline_gets_its_own_run_id(self):
        # net_perf_run is unique on (run_id, transport); sharing the build's
        # run_id would make the baseline replace the product measurement.
        self._meta("http://jenkins/job/INTEROP/job/RUNNER/314/")
        self._baseline()
        model = npi.load_build(self.dir, role="baseline")
        self.assertEqual(model["run_id"], "INTEROP/RUNNER-314-baseline")
        self.assertEqual(model["role"], "baseline")
        self.assertEqual(model["build_number"], 314)

    def test_the_noclient_gets_its_own_run_id(self):
        self._meta("http://jenkins/job/INTEROP/job/RUNNER/314/")
        record = dict(
            TLS,
            interop={"combo": "noclient", "title": "No client (direct)", "role": "noclient"},
        )
        record["build"] = {"job": "INTEROP/RUNNER", "number": "314"}
        os.makedirs(os.path.join(self.dir, "unz"), exist_ok=True)
        with open(os.path.join(self.dir, "unz", "net_perf.noclient.json.direct"), "w", encoding="utf-8") as f:
            json.dump(record, f)
        model = npi.load_build(self.dir, role="noclient")
        self.assertEqual(model["run_id"], "INTEROP/RUNNER-314-noclient")
        self.assertEqual(model["role"], "noclient")
        self.assertEqual([t for t, _r in model["records"]], ["direct"])

    def test_a_build_without_a_baseline_raises_no_data(self):
        # Older builds (and lanes that have not adopted the pre-run) have no
        # baseline; the caller treats that as "nothing to insert", not an error.
        self._meta("http://jenkins/job/INTEROP/job/RUNNER/314/")
        with self.assertRaises(npi.NoData):
            npi.load_build(self.dir, role="baseline")


class TestInteropField(unittest.TestCase):
    def test_the_combination_is_read_from_the_record(self):
        record = dict(TLS, interop={"combo": "sentinelone", "title": "Interop AV-only / SentinelOne"})
        self.assertEqual(npi._interop_of(record), ("sentinelone", "Interop AV-only / SentinelOne"))

    def test_a_record_without_one_stays_null(self):
        # NULL, not "": "not recorded" must not read as a recorded empty value.
        self.assertEqual(npi._interop_of(dict(TLS)), (None, None))
        self.assertEqual(npi._interop_of(dict(TLS, interop={})), (None, None))
        self.assertEqual(npi._interop_of(dict(TLS, interop={"combo": "  ", "title": ""})), (None, None))


class TestRows(unittest.TestCase):
    def test_bulk_steered_and_short(self):
        rows = {r[0:3]: r[3:] for r in npi._rows(TLS)}
        self.assertEqual(rows[("bypassed", "bulk", "median_mibs")], (559.8, 540.1, 580.2, 12))
        self.assertEqual(rows[("steered", "bulk", "median_mibs")], (179.2, 170.0, 190.4, 12))
        self.assertEqual(rows[("bypassed", "short", "newconn_ms_per_req")], (3.921, None, None, None))

    def test_missing_steered_sink_is_absent_not_zero(self):
        """No steered measurement means no row; a 0 would read as 'measured, very slow'."""
        paths = {r[0] for r in npi._rows(DTLS)}
        self.assertEqual(paths, {"bypassed"})

    def test_cpu_beside_the_throughput(self):
        """The probe samples the endpoint CPU during the downloads.

        An AV that costs throughput and one that costs CPU are different
        findings (the MDE escalation turns on telling them apart), so the CPU
        lands as its own measurement instead of being folded into MiB/s.
        """
        record = {
            "bulk": {
                "n": 12,
                "median_mibs": 500.0,
                "min_mibs": 480.0,
                "max_mibs": 520.0,
                "cpu_pct": 37.0,
                "cpu_max_pct": 61.0,
            }
        }
        rows = {r[0:3]: r[3] for r in npi._rows(record)}
        self.assertEqual(rows[("bypassed", "bulk", "median_mibs")], 500.0)
        self.assertEqual(rows[("bypassed", "bulk", "cpu_pct")], 37.0)
        self.assertEqual(rows[("bypassed", "bulk", "cpu_max_pct")], 61.0)

    def test_a_record_without_cpu_writes_no_cpu_row(self):
        rows = npi._rows({"bulk": {"n": 12, "median_mibs": 500.0, "min_mibs": 480.0, "max_mibs": 520.0}})
        self.assertEqual([r[2] for r in rows], ["median_mibs"])

    def test_upload_is_its_own_probe(self):
        """A download and an upload must never share a (path, probe)."""
        record = {
            "steered_bulk": {"n": 12, "median_mibs": 300.0, "min_mibs": 280.0, "max_mibs": 320.0},
            "upload": {"n": 3, "median_mibs": 90.0, "min_mibs": 85.0, "max_mibs": 95.0},
        }
        rows = {r[0:3]: r[3] for r in npi._rows(record)}
        self.assertEqual(rows[("steered", "bulk", "median_mibs")], 300.0)
        self.assertEqual(rows[("steered", "upload", "median_mibs")], 90.0)

    def test_no_upload_target_means_no_row(self):
        record = {"steered_bulk": {"n": 12, "median_mibs": 300.0, "min_mibs": 280.0, "max_mibs": 320.0}, "upload": None}
        self.assertEqual([r[1] for r in npi._rows(record)], ["bulk"])


if __name__ == "__main__":
    unittest.main()
