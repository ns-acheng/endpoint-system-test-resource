"""Unit tests of manual.py (no DB): validation and how hand edits are put on a page payload.   pytest db/system_test_db/testcase"""

import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_data  # noqa: E402
import manual  # noqa: E402

AT = datetime.datetime(2026, 12, 1, 18, 20, tzinfo=datetime.timezone.utc)


FINALS = {"144": "2026-11-20T00:44:50+00:00", "143": "2026-10-22T02:16:03+00:00"}


def payload():
    return {"oses": ["win", "mac"], "finals": FINALS, "cases": [
        {"id": "STRESS-01", "family": "STRESS", "title": "t", "category": "c",
         "os": {"win": {"Test Item": "t", "Category": "c", "Status": "automated-done", "life": "online", "released": "R144"},
                "mac": {"Test Item": "t", "Category": "c", "Status": "spec-only", "life": "plan", "released": ""}}}]}


def test_check_key_uppercases_and_refuses_bad_values():
    assert manual.check_key("epais-28", "win") == ("EPAIS-28", "win")
    for bad in (("", "win"), ("EPAIS28", "win"), ("EPAIS-28", "linux"), ("EPAIS-28", "")):
        with pytest.raises(manual.ManualError):
            manual.check_key(*bad)


def test_clean_accepts_columns_only():
    assert manual.clean({"Status": " spec-only "}) == {"Status": "spec-only"}
    for bad in ({}, [], {"life": "online"}, {"Status": 1}, {"Status": "x" * (manual.MAX_VALUE + 1)}):
        with pytest.raises(manual.ManualError):
            manual.clean(bad)


def test_who_is_required_and_plain():
    assert manual.check_who("austin.cheng") == "austin.cheng"
    for bad in ("", "a" * 41, "x;drop table"):
        with pytest.raises(manual.ManualError):
            manual.check_who(bad)


def test_apply_adds_a_new_case_and_sets_the_lifecycle_from_status():
    out = manual.apply(payload(), [("EPAIS-28", "win", {"Test Item": "Disable", "Status": "spec-only"}, False, AT, "austin", AT)])
    rec = next(c for c in out["cases"] if c["id"] == "EPAIS-28")
    assert rec["family"] == "EPAIS" and rec["title"] == "Disable"
    assert rec["os"]["win"]["life"] == "plan" and "austin" in rec["os"]["win"]["manual"] and "2026-12-01" in rec["os"]["win"]["manual"]


def test_apply_changes_only_the_given_columns_and_follows_a_new_status():
    out = manual.apply(payload(), [("STRESS-01", "mac", {"Status": "automated-done"}, False, AT, "austin", AT)])
    mac = out["cases"][0]["os"]["mac"]
    assert mac["life"] == "online" and mac["Test Item"] == "t"


def test_apply_hides_one_os_and_drops_a_case_with_no_block_left():
    out = manual.apply(payload(), [("STRESS-01", "mac", {}, True, AT, "austin", AT)])
    assert list(out["cases"][0]["os"]) == ["win"]
    out = manual.apply(out, [("STRESS-01", "win", {}, True, AT, "austin", AT)])
    assert out["cases"] == []


def test_apply_invalid_keeps_the_block_and_the_id_and_sets_life_invalid():
    out = manual.apply(payload(), [("STRESS-01", "mac", {}, False, AT, "austin", AT, "steps are wrong")])
    mac = out["cases"][0]["os"]["mac"]
    assert mac["life"] == "invalid" and mac["invalid"] is True and mac["invalid_reason"] == "steps are wrong"
    assert mac["Test Item"] == "t" and out["cases"][0]["id"] == "STRESS-01"  # the text and the id stay
    assert out["cases"][0]["os"]["win"]["life"] == "online"  # the other OS is untouched


def test_apply_invalid_wins_over_a_status_edit_and_marks_nothing_that_is_not_there():
    out = manual.apply(payload(), [("STRESS-01", "mac", {"Status": "automated-done"}, False, AT, "austin", AT, "wrong")])
    assert out["cases"][0]["os"]["mac"]["life"] == "invalid"
    out = manual.apply(payload(), [("NOPE-01", "win", {}, False, AT, "austin", AT, "wrong")])
    assert [c["id"] for c in out["cases"]] == ["STRESS-01"]
    out = manual.apply(payload(), [("STRESS-01", "mac", {}, False, AT, "austin", AT, "")])
    assert out["cases"][0]["os"]["mac"]["life"] == "plan"  # an empty reason is not a mark (a seven-element edit still works too)


def test_a_reason_is_required_and_bounded():
    class Conn:
        def cursor(self):
            raise AssertionError("must refuse before touching the DB")

    for bad in (None, "", "  ", 5, "x" * (manual.MAX_REASON + 1)):
        with pytest.raises(manual.ManualError):
            manual.set_invalid(Conn(), "UPGRADE-12", "win", bad, "austin")


def test_apply_hiding_something_that_is_not_there_is_harmless():
    out = manual.apply(payload(), [("NOPE-01", "win", {}, True, AT, "austin", AT)])
    assert len(out["cases"]) == 1


def test_apply_stamps_a_case_the_api_made_with_its_first_add_time():
    out = manual.apply(payload(), [("EPAIS-28", "win", {"Test Item": "x"}, False, AT, "austin", AT)])
    rec = next(c for c in out["cases"] if c["id"] == "EPAIS-28")
    assert rec["created"].startswith("2026-12-01") and rec["created_in"] == "R145"


def test_apply_leaves_the_creation_time_of_an_existing_case_alone():
    p = payload()
    p["cases"][0]["created"], p["cases"][0]["created_in"] = "2026-11-20T00:44:50+00:00", "R144 or earlier"
    out = manual.apply(p, [("STRESS-01", "win", {"Pass Criteria": "y"}, False, AT, "austin", AT)])
    assert out["cases"][0]["created_in"] == "R144 or earlier"


def test_created_is_never_earlier_than_the_r144_final_and_old_cases_share_it():
    finals = {n: datetime.datetime.fromisoformat(t) for n, t in ((144, FINALS["144"]), (143, FINALS["143"]))}
    base = finals[144]
    old = datetime.datetime(2026, 10, 7, tzinfo=datetime.timezone.utc)
    new = datetime.datetime(2026, 11, 25, tzinfo=datetime.timezone.utc)
    now = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
    assert build_data.created_for("A-1", {"A-1": old}, finals, now) == base
    assert build_data.created_for("A-2", {"A-2": new}, finals, now) == new
    assert build_data.created_for("A-3", {}, finals, now) == now
    assert build_data.created_in(base, finals) == "R144 or earlier"
    assert build_data.created_in(new, finals) == "R145"


def test_an_id_with_two_hyphens_is_a_test_id_and_a_month_stamp_is_not():
    assert build_data.ID_RE.match("STRESS-02-FLOODING") and build_data.ID_RE.match("STRESS-01")
    for bad in ("2026-07-01 00:00:00", "STRESS", "-01", "Test ID"):
        assert not build_data.ID_RE.match(bad)
    assert manual.check_key("stress-02-flooding", "mac") == ("STRESS-02-FLOODING", "mac")


def test_a_cell_is_kept_as_the_workbook_holds_it():
    assert build_data.raw(";") == ";" and build_data.raw("  x \n") == "x" and build_data.raw(None) == ""
