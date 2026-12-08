"""A block whose Status is "unsupported" is its own life state, not a case to do, and the page draws it as a badge."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "system_test_db", "testcase"))
import build_data  # noqa: E402
import page  # noqa: E402


def test_unsupported_status_is_its_own_life_state():
    assert build_data.lifecycle("unsupported") == "unsupported"
    assert build_data.lifecycle("spec-only") == "plan"


def test_the_page_draws_an_unsupported_block_as_a_badge():
    assert "b.life==='unsupported'" in page.JS
    assert ".b-unsup" in page.CSS
