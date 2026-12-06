"""systest_db_harvest_daily: the run records what happened (state, sentinel, verdict).   pytest db/system_test_db/test_harvest_daily.py"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import systest_db_harvest_daily as hd  # noqa: E402


def _point_at(tmp_path, monkeypatch):
    monkeypatch.setattr(hd, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(hd, "LOG", str(tmp_path / "h.log"))
    monkeypatch.setattr(hd, "STATE", str(tmp_path / "h.log.state.json"))
    monkeypatch.setattr(hd, "SENTINEL", str(tmp_path / "BROKEN.txt"))
    monkeypatch.setenv("GRS_DB_STORE", str(tmp_path / "store"))


def test_summary_line_is_the_tools_own_line_or_a_short_tail():
    assert hd._summary_line("x\n[pull] new=2 failed=0\n") == "[pull] new=2 failed=0"
    assert hd._summary_line("") == "(no summary line)"


def test_one_failure_writes_state_two_in_a_row_write_the_sentinel(tmp_path, monkeypatch):
    _point_at(tmp_path, monkeypatch)
    hd._fail("pull broke", "detail")
    assert json.load(open(hd.STATE))["consecutive_failures"] == 1
    assert not os.path.exists(hd.SENTINEL)
    hd._fail("pull broke", "detail")
    assert json.load(open(hd.STATE))["consecutive_failures"] == 2
    assert os.path.exists(hd.SENTINEL)


def test_a_good_run_resets_the_counter_and_removes_the_sentinel(tmp_path, monkeypatch):
    _point_at(tmp_path, monkeypatch)
    hd._fail("x", "y")
    hd._fail("x", "y")
    hd._save_state(0, None, ok=True, summary="[pull] ok", gap_state="clean", gap_state_before="clean")
    hd._clear_sentinel()
    d = json.load(open(hd.STATE))
    assert d["consecutive_failures"] == 0 and d["last_ok"] is True and d["gap_state"] == "clean"
    assert not os.path.exists(hd.SENTINEL)


def test_store_freshness_reads_the_newest_build_of_each_lane(tmp_path, monkeypatch):
    _point_at(tmp_path, monkeypatch)
    for n in (10, 12):
        d = tmp_path / "store" / "reg" / str(n)
        d.mkdir(parents=True)
        (d / "harvest.json").write_text(json.dumps({"build": n, "build_ts": 1.0}), encoding="utf-8")
    monkeypatch.setattr(hd, "JOBS", ["reg", "reg2"])
    out = hd._store_freshness()
    assert out["reg"]["newest_build"] == 12 and "reg2" not in out


class _Done:
    def __init__(self, out="[pull] new=0 failed=0\n"):
        self.returncode, self.stdout, self.stderr = 0, out, ""


def _run_once(tmp_path, monkeypatch, auto):
    _point_at(tmp_path, monkeypatch)
    tool = tmp_path / "harvest.py"
    tool.write_text("", encoding="utf-8")
    monkeypatch.setattr(hd, "HARVEST", str(tool))
    monkeypatch.setattr(hd, "_audit", lambda _g: ("store-only", ""))
    calls = []
    monkeypatch.setattr(hd, "run", lambda cmd, **kw: calls.append(cmd) or _Done())
    if auto:
        monkeypatch.setenv("GRS_DB_HARVEST_AUTO_INGEST", "1")
    else:
        monkeypatch.delenv("GRS_DB_HARVEST_AUTO_INGEST", raising=False)
    assert hd._main() == 0
    return [c[2] for c in calls if len(c) > 2]


def test_a_store_only_verdict_does_not_write_the_db_unless_asked(tmp_path, monkeypatch):
    assert "ingest-all" not in _run_once(tmp_path, monkeypatch, auto=False)


def test_a_store_only_verdict_replays_the_store_when_asked(tmp_path, monkeypatch):
    assert "ingest-all" in _run_once(tmp_path, monkeypatch, auto=True)


def test_audit_maps_the_gap_tool_output_to_one_verdict(tmp_path, monkeypatch):
    tool = tmp_path / "g.py"
    tool.write_text("print('ACT NOW - these lanes')", encoding="utf-8")
    assert hd._audit(str(tool))[0] == "rescuable"
    tool.write_text("print('Recoverable without a deadline')", encoding="utf-8")
    assert hd._audit(str(tool))[0] == "store-only"
    tool.write_text("print('all in db')", encoding="utf-8")
    assert hd._audit(str(tool))[0] == "clean"
    assert hd._audit(str(tmp_path / "missing.py"))[0] == "unknown"
