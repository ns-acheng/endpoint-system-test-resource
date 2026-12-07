"""Unit tests for the /resource page: query parsing, which names a pick selects, the chart data shape, the nav and the shared
major expression. No database: the SQL itself is shared with the release report through report.major_sql()."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import report  # noqa: E402
import resource_page as rp  # noqa: E402


def test_query_parsing_keeps_valid_families_and_tests():
    fams, tests, plat = rp.selected_from_query("/resource?family=Stress&family=bad;drop&test=a&test=a&test=b&platform=mac")
    assert fams == ["stress"]
    assert tests == ["a", "b"]
    assert plat == "mac"


def test_query_without_params_is_empty_and_platform_all():
    assert rp.selected_from_query("/resource") == ([], [], "all")
    assert rp.selected_from_query("/resource?platform=linux")[2] == "all"


def test_picked_names_unions_cases_and_families():
    names = ["test_stress_01_a_win", "test_stress_02_b_win", "test_dem_01_c_win", "test_01_no_case_id"]
    assert rp.picked_names(names, ["stress"], []) == ["test_stress_01_a_win", "test_stress_02_b_win"]
    assert rp.picked_names(names, ["stress"], ["test_dem_01_c_win"]) == [
        "test_dem_01_c_win",
        "test_stress_01_a_win",
        "test_stress_02_b_win",
    ]
    assert rp.picked_names(names, [], ["unknown_name"]) == []


def test_chart_data_has_gap_not_zero_and_one_axis_for_every_chart():
    rows = [
        (140, "stAgentSvc.exe", 1.0, 5.0, 10.0, 12.0, 1.0, 2.0),
        (142, "stAgentSvc.exe", 2.0, 6.0, None, None, None, None),
        (142, "stAgentUI.exe", 3.0, 7.0, 20.0, 21.0, 0.5, 0.6),
    ]
    cd = rp.chart_data(rows)
    assert cd["labels"] == ["R140", "R142"]
    assert cd["processes"] == ["stAgentSvc.exe", "stAgentUI.exe"]
    assert set(cd["charts"]) == {k for k, _t, _c in rp._CHARTS}
    svc_mem = cd["charts"]["mem_worst"][0]["data"]
    assert svc_mem == [12.0, None]  # not measured is a gap, never 0
    ui = cd["charts"]["cpu_worst"][1]
    assert ui["data"] == [None, 7.0] and ui["pointRadius"] == 7  # one measured version: a big dot


def test_nav_says_query_and_links_resource():
    assert ">Query</a>" in report.HTML_TEMPLATE and "Query API" not in report.HTML_TEMPLATE
    assert 'href="/resource"' in report.HTML_TEMPLATE


def test_major_sql_maps_the_special_builds_to_144():
    sql = report.major_sql("run")
    for b in report.SPECIAL_144_BUILDS:
        assert f"'{b}'" in sql
    assert "THEN 144" in sql
