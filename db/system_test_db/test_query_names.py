"""query.is_done_name: the /query pick list keeps the names of done cases only.   pytest db/system_test_db/test_query_names.py"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import query  # noqa: E402

PAYLOAD = {"cases": [
    {"id": "STRESS-01", "os": {"win": {"life": "online"}, "mac": {"life": "plan"}}},
    {"id": "DEM-05", "os": {"win": {"life": "plan"}, "mac": {"life": "online"}}},
    {"id": "UIR-01", "os": {"win": {"life": "online"}}},
]}


def test_a_name_is_kept_when_its_case_is_done_on_the_os_of_the_name():
    assert query.is_done_name("test_stress_01_connection_storm_win", PAYLOAD)
    assert query.is_done_name("test_dem_05_uninstall_removes_dem_agent_mac", PAYLOAD)


def test_a_name_is_dropped_when_its_case_is_not_done_or_not_on_the_page():
    assert not query.is_done_name("test_stress_01_connection_storm", PAYLOAD)  # old name with no _win / _mac: dropped even though the case is done
    assert not query.is_done_name("test_uir_01_baseline_idle", PAYLOAD)
    assert not query.is_done_name("test_stress_01_connection_storm_mac", PAYLOAD)
    assert not query.is_done_name("test_dem_05_uninstall_removes_dem_agent_win", PAYLOAD)
    assert not query.is_done_name("test_ghost_99_never_added", PAYLOAD)


def test_a_number_with_a_letter_still_carries_a_case_id():
    assert not query.is_done_name("test_uir_01b_full_teardown_leak", PAYLOAD)  # no _win / _mac: an old name


def test_a_name_with_no_case_id_stays():
    assert query.is_done_name("test_01_single_user_baseline", PAYLOAD)
    assert query.is_done_name("test_stress_01_connection_storm_win", None)


class _Cur:
    def __init__(self, jobs):
        self.jobs = jobs

    def execute(self, sql):
        pass

    def fetchall(self):
        return [(j,) for j in self.jobs]


def test_a_job_that_no_lane_names_becomes_a_lane():
    known = [j for _, jobs in query.LANES for j in jobs if j]
    out = query.lanes(_Cur(known + ["DEV/GRS-SYSTEMTEST-REG3", "DEV/GRS-SYSTEMTEST-REG"]))
    assert out[: len(query.LANES)] == query.LANES
    assert out[len(query.LANES):] == [("REG3", ["DEV/GRS-SYSTEMTEST-REG3"])]
    assert query.lanes(_Cur(known))[len(query.LANES):] == []
