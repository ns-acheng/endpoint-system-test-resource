"""The one-screen page: the verdict and the two numbers behind it.

No DB: `analyse` and `render` take the shaped rows the dashboard uses.
"""

from __future__ import annotations

import os
import sys
import unittest

_DBDIR = os.path.join(os.path.dirname(__file__), "..", "system_test_db")
sys.path.insert(0, _DBDIR)

import net_perf_simple as nps  # noqa: E402


def _row(**kw):
    base = {
        "run": "r",
        "combo": "combo_x",
        "av": "CrowdStrike",
        "name": "Umbrella + Squid · CrowdStrike",
        "steered": 380.0,
        "ts": "2026-12-10T02:21:00+00:00",
        "transport": "TLS",
        "build": 100,
        "release": "release-144",
    }
    base.update(kw)
    return base


class TestAnalyse(unittest.TestCase):
    def test_the_av_effect_uses_the_same_day_stack_control(self):
        rows = [
            _row(run="b1", combo="baseline", av="", name="Baseline (stack only)", steered=400),
            _row(run="n1", av="", name="Umbrella + Squid", steered=380),
            _row(run="p1", av="CrowdStrike", steered=380),
        ]
        out = nps.analyse(rows)
        cs = [a for a in out["avs"] if a["name"] == "CrowdStrike"][0]
        self.assertEqual(cs["pairs"], 1)
        self.assertAlmostEqual(cs["effect"], 100.0)

    def test_a_run_without_a_same_day_control_has_no_effect(self):
        rows = [
            _row(run="b1", combo="baseline", av="", name="Baseline (stack only)", steered=400),
            _row(run="p1", av="CrowdStrike", steered=380, ts="2026-12-14T02:21:00+00:00"),
        ]
        out = nps.analyse(rows)
        cs = [a for a in out["avs"] if a["name"] == "CrowdStrike"][0]
        self.assertIsNone(cs["effect"])
        self.assertEqual(cs["pairs"], 0)

    def test_a_combination_is_measured_against_the_client_only_baseline(self):
        rows = [
            _row(run="b1", combo="baseline", av="", name="Baseline (stack only)", steered=400),
            _row(run="p1", av="CrowdStrike", steered=200),
        ]
        out = nps.analyse(rows)
        combo = [c for c in out["combos"] if c["name"].startswith("Umbrella")][0]
        self.assertAlmostEqual(combo["retained"], 50.0)

    def test_the_verdict_names_a_product_that_costs(self):
        rows = []
        for i in range(3):
            day = 10 + i
            rows += [
                _row(run="b%d" % i, combo="baseline", av="", name="Baseline (stack only)", steered=400,
                     build=i, ts="2026-12-%02dT02:21:00+00:00" % day),
                _row(run="n%d" % i, av="", name="Umbrella + Squid", steered=400,
                     build=i, ts="2026-12-%02dT05:00:00+00:00" % day),
                _row(run="p%d" % i, av="CrowdStrike", steered=200,
                     build=i, ts="2026-12-%02dT02:21:00+00:00" % day),
            ]
        out = nps.analyse(rows)
        tone, headline, _sub = nps._verdict(out)
        self.assertEqual(tone, "bad")
        self.assertIn("CrowdStrike", headline)
        self.assertIn("50", headline)

    def test_the_verdict_is_good_when_nothing_costs(self):
        rows = []
        for i in range(3):
            day = 10 + i
            rows += [
                _row(run="b%d" % i, combo="baseline", av="", name="Baseline (stack only)", steered=400,
                     build=i, ts="2026-12-%02dT02:21:00+00:00" % day),
                _row(run="n%d" % i, av="", name="Umbrella + Squid", steered=380,
                     build=i, ts="2026-12-%02dT05:00:00+00:00" % day),
                _row(run="p%d" % i, av="CrowdStrike", steered=380,
                     build=i, ts="2026-12-%02dT02:21:00+00:00" % day),
            ]
        tone, headline, _sub = nps._verdict(nps.analyse(rows))
        self.assertEqual(tone, "good")
        self.assertIn("沒有產品", headline)

    def test_the_page_renders_the_verdict_and_cards(self):
        rows = [_row(run="b1", combo="baseline", av="", name="Baseline (stack only)", steered=400)]
        page = nps.render(rows)
        self.assertIn("網路速度有沒有變慢", page)
        self.assertIn("資料還不夠", page)


if __name__ == "__main__":
    unittest.main()
