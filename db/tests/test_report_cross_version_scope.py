"""Pin the scope rule of the cross-version resource charts -- no server, no DB (same convention as test_report_hf_option.py).

On a page with a product-version filter (one version, EHF only, Non-EHF, HF only) or an EHF cut, the page's own major N is drawn in the
page's scope and every OLDER major is drawn whole, as the baseline to compare with. N is any major: 144, 145 (also 145.1), 146, ...
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "system_test_db")))

import report  # noqa: E402

MAJOR = report.major_sql()
VERSION_SCOPE = " AND (%(ehf_re)s IS NULL OR run.product_version ~ %(ehf_re)s)"
PAGE_CUT = " AND (NOT %(final_view)s OR r.label = 'release-144-ehf-final')"
OLDER_CUT = " AND (NOT %(final_view)s OR r.label = 'release-143-final')"


class TestCrossVersionFilter(unittest.TestCase):
    def test_older_majors_skip_the_version_filter(self):
        sql = report.cross_version_sql(144, MAJOR, VERSION_SCOPE)
        # the filter sits on the right of an OR whose left side is "major < 144"
        self.assertIn(f"(({MAJOR}) < 144 OR (TRUE{VERSION_SCOPE}))", sql)
        self.assertTrue(sql.startswith(" AND ("))

    def test_same_rule_for_every_page_major(self):
        for n in (145, 146, 150):
            sql = report.cross_version_sql(n, MAJOR, VERSION_SCOPE)
            self.assertIn(f"< {n} OR (TRUE", sql)
            self.assertNotIn(f"< {n - 1} OR", sql)


class TestCrossCut(unittest.TestCase):
    def test_older_majors_use_the_monthly_cut_and_the_page_major_its_own(self):
        sql = report.cross_cut_sql(144, MAJOR, PAGE_CUT, OLDER_CUT)
        self.assertIn(f"(({MAJOR}) < 144{OLDER_CUT})", sql)
        self.assertIn(f"(({MAJOR}) >= 144{PAGE_CUT})", sql)
        self.assertNotIn(") = 144", sql)  # a version filter alone (no EHF / HF) lets newer majors through

    def test_ehf_and_hf_pages_keep_nothing_newer_than_their_major(self):
        sql = report.cross_cut_sql(144, MAJOR, PAGE_CUT, OLDER_CUT, only_page_major=True)
        self.assertIn(f"(({MAJOR}) >= 144{PAGE_CUT} AND ({MAJOR}) = 144)", sql)

    def test_the_older_cut_is_never_inside_the_page_branch(self):
        sql = report.cross_cut_sql(145, MAJOR, PAGE_CUT, OLDER_CUT, only_page_major=True)
        page_branch = sql.split(") OR (")[1]
        self.assertNotIn("release-143-final", page_branch)
        self.assertIn("release-144-ehf-final", page_branch)


if __name__ == "__main__":
    unittest.main()
