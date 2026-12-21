"""trace_main / build_data: what the page does with tests on main (no DB, no git)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_data  # noqa: E402
import trace_main  # noqa: E402

FINALS = {n: __import__("datetime").datetime.fromisoformat(t) for n, t in {144: "2026-11-20T00:44:50+00:00", 143: "2026-10-22T02:16:03+00:00"}.items()}


def payload():
    blk = {c: "" for c in build_data.COLUMNS}
    blk.update({"Status": "spec-only", "life": "plan", "released": ""})
    return [{"id": "STRESS-02-FLOODING", "family": "STRESS", "os": {"win": dict(blk)}, "title": "t", "category": "c"}]


def ready(cid, osk):
    return {f"{cid}|{osk}": {"id": cid, "os": osk, "test": "test_x", "file": "f.py", "commit": "abc12345", "date": "2026-12-02T01:00:00+00:00"}}


def test_a_test_on_main_without_any_spec_row_is_shown():
    cases = payload()
    build_data.apply_main_ready(cases, FINALS, ready("MU-04", "win"))
    mu = next(c for c in cases if c["id"] == "MU-04")
    assert mu["os"]["win"]["life"] == "online" and mu["os"]["win"]["Status"] == "(no row in the workbook)"
    assert mu["os"]["win"]["ready_on"] == "2026-12-02"


def test_the_flood_has_one_name_in_code_and_on_both_sheets():
    assert not hasattr(trace_main, "CODE_TO_SHEET_ID")  # the sheet id STRESS-27 is the code id, so no mapping is needed
    cases = payload()
    cases[0]["id"] = "STRESS-27"
    build_data.apply_main_ready(cases, FINALS, ready("STRESS-27", "win"))
    assert cases[0]["os"]["win"]["life"] == "online" and len(cases) == 1


def test_file_cases_are_named_by_their_file():
    assert trace_main.FILE_CASE_RE.match("test_mu04.py").groups() == ("mu", "04")
    assert trace_main.FILE_CASE_RE.match("test_vdi01.py").groups() == ("vdi", "01")
    assert not trace_main.FILE_CASE_RE.match("test_stress_p0.py")
    assert trace_main.STEP_NAME_RE.match("test_01_setup_x") and not trace_main.STEP_NAME_RE.match("test_stress_27_x")


def test_a_linux_test_is_recognised():
    base = "golden_regression/tests/SystemTest/"
    assert trace_main.is_linux_test(base + "linux_resilience/test_config_update_blackout.py", "test_cfg_13_config_update_blackout_linux")
    assert trace_main.is_linux_test(base + "linux_resilience/test_x.py", "test_cfg_99_no_suffix")  # a Linux folder alone is enough
    assert trace_main.is_linux_test(base + "x/test_y.py", "test_net_08_exception_route_interface_linux")  # the suffix alone is enough
    assert not trace_main.is_linux_test(base + "ui_revamp/test_uir_01_baseline_idle.py", "test_uir_01_baseline_idle")
    assert not trace_main.is_linux_test(base + "ui_revamp_mac/test_a.py", "test_stress_01_x_mac")


def test_a_linux_test_stored_as_a_windows_block_moves_to_the_linux_block():
    blk = {c: "" for c in build_data.COLUMNS}
    blk.update({"life": "online", "released": "", "ready_test": "test_cfg_13_config_update_blackout_linux"})
    keep = dict(blk, ready_test="test_cfg_01_x_win")
    cases = [{"id": "CFG-13", "os": {"win": dict(blk)}}, {"id": "CFG-01", "os": {"win": keep}}, {"id": "MIX-01", "os": {"win": dict(blk), "mac": dict(keep)}}]
    out = build_data.move_linux_blocks(cases)
    assert list(out[0]["os"]) == ["linux"] and out[0]["os"]["linux"]["ready_test"].endswith("_linux")
    assert list(out[1]["os"]) == ["win"]  # a Windows test stays Windows
    assert sorted(out[2]["os"]) == ["linux", "mac"]  # only the Linux block of a mixed case moves
    assert build_data.oses_of(out) == ["win", "mac", "linux"]


def test_a_test_with_no_os_marker_takes_its_os_from_its_folder():
    """UIR tests (test_uir_01_... in ui_revamp/ and ui_revamp_mac/) carry no windows_only / mac_only and no _win / _mac suffix; they were left out of the trace."""
    import trace_main

    base = "golden_regression/tests/SystemTest/"
    assert trace_main.os_from_dir(base + "ui_revamp/test_uir_01_baseline_idle.py") == "win"
    assert trace_main.os_from_dir(base + "ui_revamp_mac/test_uir_01_baseline_idle.py") == "mac"
    assert trace_main.os_from_dir(base + "test_dem_p0.py") == "win"
