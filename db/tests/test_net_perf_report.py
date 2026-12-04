"""The /interop dashboard: shaping and rendering, no DB.

The page embeds its rows as JSON and filters in the browser, so the only
server-side logic worth pinning is what a row becomes on the way in: the
combination label, the client fallback, and the fact that an older row without
the new fields still appears (unlabelled) instead of vanishing.
"""

import datetime
import os
import sys
import unittest

_DBDIR = os.path.join(os.path.dirname(__file__), "..", "system_test_db")
sys.path.insert(0, _DBDIR)

import net_perf_report as npr  # noqa: E402

TS = datetime.datetime(2026, 12, 4, 8, 31, 5)


def _row(**kw):
    base = {
        "run_id": "INTEROP/RUNNER-315",
        "transport": "tls",
        "interop_combo": "globalprotect",
        "interop_title": "trial",
        "vendors": "globalprotect",
        "client": "144.0.1.2870 (64-bit)",
        "client_config": "GRS-CC2-VDI-A",
        "release": "release-144",
        "recorded_at": TS,
        "bulk": 655.93,
        "bulk_min": 640.0,
        "bulk_max": 670.0,
        "bulk_n": 3,
        "steered": 176.8,
        "newconn": 4.28,
    }
    base.update(kw)
    return base


class TestShape(unittest.TestCase):
    def test_transport_is_upper_cased(self):
        self.assertEqual(npr.shape([_row()])[0]["transport"], "TLS")

    def test_combo_falls_back_to_the_title(self):
        # A record from a harness that had a title but no combo still needs a label.
        self.assertEqual(npr.shape([_row(interop_combo=None)])[0]["combo"], "trial")

    def test_a_row_with_neither_is_dropped(self):
        # It predates the combination field, so it cannot say which product
        # pair it belongs to. The row stays in the DB; the page does not show it.
        self.assertEqual(npr.shape([_row(interop_combo=None, interop_title=None)]), [])

    def test_detected_vendors_are_carried(self):
        self.assertEqual(npr.shape([_row()])[0]["vendors"], "globalprotect")
        self.assertEqual(npr.shape([_row(vendors=None)])[0]["vendors"], "")

    def test_missing_client_is_named_not_blank(self):
        self.assertEqual(npr.shape([_row(client=None)])[0]["client"], "unknown")

    def test_time_label_and_iso(self):
        row = npr.shape([_row()])[0]
        self.assertEqual(row["label"], "12-04 08:31")
        self.assertEqual(row["ts"], TS.isoformat())

    def test_missing_time_does_not_crash(self):
        row = npr.shape([_row(recorded_at=None)])[0]
        self.assertIsNone(row["ts"])
        self.assertEqual(row["label"], "")


class TestRender(unittest.TestCase):
    def test_empty_page_still_renders(self):
        html = npr.render([])
        self.assertIn("Interop Test Lab", html)
        self.assertIn("No measurements match", html)
        self.assertIn("const ROWS = [];", html)

    def test_rows_are_embedded_and_charts_exist(self):
        html = npr.render(npr.shape([_row()]))
        self.assertIn("globalprotect", html)
        for canvas in ("cBulk", "cSteered", "cConn"):
            self.assertIn(f'id="{canvas}"', html)
        self.assertIn("chart.umd.min.js", html)
        self.assertIn("Detected on VM", html)
        self.assertIn("globalprotect", html)

    def test_a_closing_script_in_a_value_cannot_end_the_block(self):
        html = npr.render(npr.shape([_row(interop_combo="</script><script>alert(1)</script>")]))
        self.assertNotIn("</script><script>alert(1)", html)
        self.assertIn("<\\/script>", html)


if __name__ == "__main__":
    unittest.main()
