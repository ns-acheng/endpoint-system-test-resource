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


def test_the_mac_flood_in_code_lands_on_its_sheet_row():
    assert trace_main.CODE_TO_SHEET_ID == {"STRESS-27": "STRESS-02-FLOODING"}
    cases = payload()
    build_data.apply_main_ready(cases, FINALS, ready("STRESS-02-FLOODING", "win"))
    assert cases[0]["os"]["win"]["life"] == "online"  # the windows sibling is done once its test reaches main
    assert len(cases) == 1


def test_file_cases_are_named_by_their_file():
    assert trace_main.FILE_CASE_RE.match("test_mu04.py").groups() == ("mu", "04")
    assert trace_main.FILE_CASE_RE.match("test_vdi01.py").groups() == ("vdi", "01")
    assert not trace_main.FILE_CASE_RE.match("test_stress_p0.py")
    assert trace_main.STEP_NAME_RE.match("test_01_setup_x") and not trace_main.STEP_NAME_RE.match("test_stress_27_x")
