"""report_update.py: a verdict cell is a ticket number or typed words, nothing an agent wrote."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "system_test_db")))
import report_update as ru  # noqa: E402


def test_a_ticket_number_is_the_cell():
    assert ru.cell_value("ENG-1455025", None) == "ENG-1455025"


@pytest.mark.parametrize("bad", ["ENG-1455025 CNSCom2::recvHandshakeReqfromClient", "crash", "ENG-", "eng-12", "ENG-12 and more"])
def test_text_that_is_not_a_ticket_number_is_refused(bad):
    with pytest.raises(ValueError):
        ru.cell_value(bad, None)


def test_several_ticket_numbers_make_a_comma_list_and_one_bad_one_refuses_all():
    assert ru.cell_value(["ENG-1457084", "ENG-1457169"], None) == "ENG-1457084, ENG-1457169"
    with pytest.raises(ValueError):
        ru.cell_value(["ENG-1457084", "see the other ticket"], None)


def test_typed_words_are_kept_exactly_and_must_be_one_line():
    assert ru.cell_value(None, "  duplicated ") == "duplicated"
    with pytest.raises(ValueError):
        ru.cell_value(None, "two\nlines")
    with pytest.raises(ValueError):
        ru.cell_value(None, "ab")


def test_both_or_neither_is_refused():
    with pytest.raises(ValueError):
        ru.cell_value("ENG-1", "words")
    with pytest.raises(ValueError):
        ru.cell_value(None, None)


def test_write_verdicts_keeps_the_other_entries(tmp_path):
    p = tmp_path / "v.json"
    p.write_text(json.dumps({"LOCAL1:184": "duplicated", "MAC2:361": "old"}), encoding="utf-8")
    keys = ru.write_verdicts(str(p), "MAC2", [361, 362], "ENG-1455025")
    assert keys == ["MAC2:361", "MAC2:362"]
    assert json.loads(p.read_text(encoding="utf-8")) == {"LOCAL1:184": "duplicated", "MAC2:361": "ENG-1455025", "MAC2:362": "ENG-1455025"}


def test_link_only_links_and_leaves_the_cell_alone(tmp_path, monkeypatch):
    p = tmp_path / "v.json"
    p.write_text(json.dumps({"MAC2:363": "ENG-1455025"}), encoding="utf-8")
    calls = []

    listing = "job build ticket\nDEV/GRS-SYSTEMTEST-MAC2 363 ENG-1457084\n\n1 gate row(s)\n"

    class Done:
        returncode = 0
        stderr = ""

        def __init__(self, stdout=""):
            self.stdout = stdout

    monkeypatch.setattr(ru, "VERDICTS", str(p))
    monkeypatch.setattr(ru.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Done(listing if "list" in cmd else ""))
    assert ru.main(["set", "--lane", "MAC2", "--build", "363", "--ticket", "ENG-1457084", "--link-only"]) == 0
    assert json.loads(p.read_text(encoding="utf-8")) == {"MAC2:363": "ENG-1455025"}
    assert [c for c in calls if "set" in c and "ENG-1457084" in c and "363" in c]
    assert ru.main(["set", "--lane", "MAC2", "--build", "363", "--words", "x y z", "--link-only"]) == 2  # no ticket, nothing linked


def _fake_db(monkeypatch, tmp_path, listing):
    """Run report_update against a fake db.py: `issue list` prints `listing`, `issue set` is recorded. Returns (calls, cell file)."""
    p = tmp_path / "v.json"
    p.write_text(json.dumps({}), encoding="utf-8")
    calls = []

    class Done:
        returncode = 0
        stderr = ""

        def __init__(self, stdout=""):
            self.stdout = stdout

    monkeypatch.setattr(ru, "VERDICTS", str(p))
    monkeypatch.setattr(ru.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Done(listing if "list" in cmd else ""))
    return calls, p


def test_a_build_with_no_gate_row_needs_a_test_and_nothing_is_written(monkeypatch, tmp_path):
    # 2026-12-31: LOCAL2 build 721 (0 gate rows) was linked as a whole build and its number went into the crash cell
    calls, p = _fake_db(monkeypatch, tmp_path, "job build\n\n0 gate row(s)\n")
    assert ru.main(["set", "--lane", "LOCAL2", "--build", "721", "--ticket", "ENG-1562558"]) == 2
    assert not [c for c in calls if "set" in c]  # no link was written
    assert json.loads(p.read_text(encoding="utf-8")) == {}  # and no crash-table cell


def test_a_test_level_link_is_read_back_and_leaves_the_crash_cell_alone(monkeypatch, tmp_path):
    case = "test_upgrade_10_device_id_flag_recomputes_cloned_id_win"
    listing = f"0 gate row(s)\nENG-1562558  DEV/GRS-SYSTEMTEST-LOCAL2  721  {case}\n"
    calls, p = _fake_db(monkeypatch, tmp_path, listing)
    assert ru.main(["set", "--lane", "LOCAL2", "--build", "721", "--ticket", "ENG-1562558", "--test", case]) == 0
    assert [c for c in calls if "set" in c and "--test" in c and case in c]
    assert json.loads(p.read_text(encoding="utf-8")) == {}


def test_a_link_that_the_list_does_not_show_is_not_reported_as_done(monkeypatch, tmp_path):
    _calls, _p = _fake_db(monkeypatch, tmp_path, "0 gate row(s)\n")  # the list shows no row for the ticket
    assert ru.main(["set", "--lane", "LOCAL2", "--build", "721", "--ticket", "ENG-1562558", "--test", "test_x_win"]) == 1


def test_crash_rows_reads_lane_build_and_verdict():
    page = (
        "<h2>Crash / BSOD dumps</h2><table><tr><th>gate</th><th>t</th><th>lane</th><th>build</th><th>dt</th><th>v</th><th>detail</th><th>verdict</th></tr>"
        "<tr><td>crash_dump</td><td>x</td><td>MAC2</td><td>361</td><td>d</td><td>145.0</td><td>detail</td><td>ENG-1455025</td></tr></table>"
    )
    assert ru.crash_rows(page) == [("MAC2", "361", "ENG-1455025")]
