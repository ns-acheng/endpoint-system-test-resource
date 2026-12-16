"""Pin the HF product-version option -- no server, no DB (same convention as test_report_filter_bar.py).

An HF build is X.M.N.build with M = 1..99 (144.1.0.2884). The option has to exist in the dropdown, label the exact HF versions, stay
out of the EHF filter, and be accepted by the server (a 400 here is how the option vanished from the page once).
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "system_test_db")))

import report  # noqa: E402
import report_server as rs  # noqa: E402


class TestHfRule(unittest.TestCase):
    def test_hf_builds_match_and_are_never_ehf(self):
        for v in ("144.1.0.2884", "144.1.1.2890", "146.1.0.3000", "140.1.4.2805"):
            self.assertTrue(report.is_hf(v), v)
            self.assertFalse(report.is_ehf(v), v)

    def test_other_builds_are_not_hf(self):
        for v in ("144.0.0.2870", "144.0.1.2880", "144.100.100.10450", "211.100.100.10556", "144.1", "", None):
            self.assertFalse(report.is_hf(v), v)

    def test_ehf_builds_stay_ehf(self):
        self.assertTrue(report.is_ehf("144.0.1.2880"))
        self.assertFalse(report.is_hf("144.0.1.2880"))


class TestHfDropdown(unittest.TestCase):
    def _bar(self, version=None, ehf_cut=False, options=()):
        return report.filter_bar(
            "release-144", None, None, None, ["mac", "windows"], [], [], version=version, version_options=options, ehf_cut=ehf_cut
        )

    def test_option_is_listed_next_to_ehf(self):
        html = self._bar()
        self.assertIn('<option value="hf">HF only</option>', html)
        self.assertIn('<option value="ehf">EHF only</option>', html)

    def test_selected_when_chosen(self):
        self.assertIn('<option value="hf" selected>HF only</option>', self._bar(version="hf"))

    def test_exact_versions_are_labelled(self):
        html = self._bar(options=("144.1.0.2884", "144.0.1.2880", "144.0.0.2870"))
        self.assertIn(">144.1.0.2884 (HF)<", html)
        self.assertIn(">144.0.1.2880 (EHF)<", html)
        self.assertIn(">144.0.0.2870<", html)

    def test_label_of_an_ehf_cut_is_always_ehf(self):
        self.assertEqual(report._version_label("144.0.1.2880", ehf_cut=True), "144.0.1.2880 (EHF)")


class TestHfServerInput(unittest.TestCase):
    def test_version_token_accepted(self):
        self.assertEqual(rs._norm_version("hf"), "hf")
        self.assertEqual(rs._norm_version("HF"), "hf")

    def test_other_tokens_unchanged(self):
        self.assertEqual(rs._norm_version("ehf"), "ehf")
        self.assertEqual(rs._norm_version("non-ehf"), "non-ehf")
        self.assertIs(rs._norm_version("hfx"), False)

    def test_hf_final_release_label_is_accepted(self):
        self.assertEqual(rs._norm_release("144.1-final"), "release-144.1-final")
        self.assertEqual(rs._norm_release("144.1"), "release-144.1")
        self.assertEqual(rs._norm_release("144-ehf-final"), "release-144-ehf-final")

    def test_junk_release_still_refused(self):
        self.assertIsNone(rs._norm_release("144.1.2"))
        self.assertIsNone(rs._norm_release("144/../x"))
        self.assertIsNone(rs._norm_release("a b"))


if __name__ == "__main__":
    unittest.main()
