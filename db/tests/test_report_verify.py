"""report_verify: the whole-word compare that stops 'HF only' from matching inside 'EHF only'."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "system_test_db"))
import report_verify as rv  # noqa: E402


class FindExact(unittest.TestCase):
    def test_word_inside_longer_word_is_not_a_match(self):
        self.assertEqual(rv.find_exact("<option>EHF only</option>", "HF only"), 0)

    def test_full_markup_matches(self):
        page = '<option value="ehf">EHF only</option><option value="hf">HF only</option>'
        self.assertEqual(rv.find_exact(page, '<option value="hf">HF only</option>'), 1)

    def test_markup_of_the_wrong_option_is_not_found(self):
        page = '<option value="ehf">EHF only</option>'
        self.assertEqual(rv.find_exact(page, '<option value="hf">HF only</option>'), 0)

    def test_empty_needle_never_matches(self):
        self.assertEqual(rv.find_exact("anything", ""), 0)

    def test_path_forms(self):
        self.assertEqual(rv.normalize_path("report/144"), "/report/144")
        self.assertEqual(rv.normalize_path("/report/144?version=hf"), "/report/144?version=hf")
        self.assertIsNone(rv.normalize_path("C:/Program Files/Git/report/144"))

    def test_verdict_rows(self):
        rows = rv.verdicts("abc HF only", ["HF only"], ["zzz"])
        self.assertTrue(all(r[0] for r in rows))
        rows = rv.verdicts("EHF only", ["HF only"], [])
        self.assertFalse(rows[0][0])


if __name__ == "__main__":
    unittest.main()
