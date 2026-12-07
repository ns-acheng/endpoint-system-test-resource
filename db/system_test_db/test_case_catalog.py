"""case_catalog: the one list of cases and families the four pages share."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import case_catalog as cc  # noqa: E402
import query  # noqa: E402

PAYLOAD = {
    "cases": [
        {"id": "STRESS-26", "os": {"win": {"life": "online", "ready_test": "test_stress_26_x_win"}, "mac": {"life": "online", "ready_test": "test_stress_26_x_mac"}}},
        {"id": "DEM-05", "os": {"win": {"life": "plan"}, "mac": {"life": "online", "ready_test": "test_dem_05_y_mac"}}},
        {"id": "FC-02", "os": {"win": {"life": "online", "ready_test": "test_fc02.py"}}},
        {"id": "OLD-01", "os": {"win": {"life": "invalid"}}},
    ]
}


def test_a_case_with_only_wrong_blocks_is_not_a_case():
    assert [c["id"] for c in cc.cases(PAYLOAD)] == ["STRESS-26", "DEM-05", "FC-02"]
    assert cc.summary(PAYLOAD)["rows"] == 4 and cc.summary(PAYLOAD)["cases"] == 3


def test_families_and_done_counts():
    assert cc.families(PAYLOAD) == ["DEM", "FC", "STRESS"]
    assert cc.families(PAYLOAD, done_only=True) == ["DEM", "FC", "STRESS"]
    s = cc.summary(PAYLOAD)
    assert (s["done_win"], s["done_mac"]) == (2, 2)
    assert cc.family_counts(PAYLOAD)["STRESS"] == {"cases": 1, "done_win": 1, "done_mac": 1}


def test_a_file_name_as_ready_test_is_listed_as_odd_not_as_a_test():
    assert "test_fc02.py" not in cc.done_tests(PAYLOAD)
    assert cc.odd_ready_tests(PAYLOAD) == [("FC-02", "win", "test_fc02.py")]
    assert cc.summary(PAYLOAD)["done_tests"] == 3


def test_map_name_by_ready_test_then_by_case_id():
    assert cc.map_name("test_stress_26_x_win", PAYLOAD) == ("STRESS-26", "win", "ready_test")
    assert cc.map_name("test_dem_05_other_win", PAYLOAD) == ("DEM-05", "win", "id")
    assert cc.map_name("test_01_single_user_baseline", PAYLOAD) is None  # a step with no case id
    assert cc.map_name("test_zzz_01_x_win", PAYLOAD) is None  # a case id the spec does not hold


def test_summary_line_round_trips_through_the_parser():
    line = cc.summary_text(PAYLOAD)
    assert cc.parse_summary_text("<p>" + line + "</p>") == (3, 3, 2, 2, 3)


def test_query_uses_the_same_name_regex_and_lists_the_done_names():
    assert query._NAME_ID_RE is cc.NAME_ID_RE
    listed, others = query.name_lists({"test_stress_26_x_win": 4, "test_old_name": 1}, PAYLOAD)
    assert listed == sorted(cc.done_tests(PAYLOAD)) and others == ["test_old_name"]
    # a payload that is not there yet: every name with a result is listed (the page does not go empty)
    assert query.name_lists({"b": 1, "a": 2}, None) == (["a", "b"], [])
