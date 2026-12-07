"""The order agents take rows from the owner queue: mac rows that are done on Windows first, and mac first while it is behind."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "testcase"))

import owner_queue as oq  # noqa: E402


def _case(cid, win=None, mac=None):
    os_ = {}
    if win:
        os_["win"] = {"life": win}
    if mac:
        os_["mac"] = {"life": mac}
    return {"id": cid, "os": os_}


PAYLOAD = {"cases": [_case("A-01", "online"), _case("A-02", "online", "online"), _case("B-01", "plan", None), _case("C-01", "online")]}


def _item(item_id, platform, cases, rank):
    return {"item_id": item_id, "platform": platform, "cases": cases, "rank": rank}


def test_win_done_only_for_mac_rows_whose_cases_are_all_online_on_windows():
    assert oq.win_done(_item("x", "mac", ["A-01"], 1), PAYLOAD)
    assert oq.win_done(_item("x", "mac", ["A-01", "C-01"], 1), PAYLOAD)
    assert not oq.win_done(_item("x", "mac", ["A-01", "B-01"], 1), PAYLOAD)
    assert not oq.win_done(_item("x", "win", ["A-01"], 1), PAYLOAD)


def test_mac_is_behind_while_it_has_fewer_online_cases_than_windows():
    assert oq.mac_behind(PAYLOAD)  # win 3, mac 1
    assert not oq.mac_behind({"cases": [_case("A-01", "online", "online")]})


def test_pick_order_puts_win_done_mac_rows_first_and_mac_before_win_without_a_platform():
    items = [
        dict(_item("W1", "win", ["B-01"], 1)),
        dict(_item("M2", "mac", ["B-01"], 2)),
        dict(_item("M3", "mac", ["A-01"], 3), win_done=True),
    ]
    assert [i["item_id"] for i in oq.pick_order(items, PAYLOAD)] == ["M3", "M2", "W1"]
    # a platform asked for: only the win-done rule moves rows, the mac-first rule is off
    assert [i["item_id"] for i in oq.pick_order(items, PAYLOAD, "win")] == ["M3", "W1", "M2"]
    # mac has caught up: no mac-first, the win-done mac row still comes first
    even = {"cases": [_case("A-01", "online", "online")]}
    assert [i["item_id"] for i in oq.pick_order(items, even)] == ["M3", "W1", "M2"]


def test_win_done_rows_of_the_newest_release_sort_first():
    payload = {
        "cases": [
            {"id": "O-01", "os": {"win": {"life": "online", "released": "R143", "ready_at": "2026-11-20T01:00:00+00:00"}}},
            {"id": "N-01", "os": {"win": {"life": "online", "released": "R145", "ready_at": "2026-12-01T01:00:00+00:00"}}},
            {"id": "N-02", "os": {"win": {"life": "online", "released": "R145", "ready_at": "2026-12-03T01:00:00+00:00"}}},
        ]
    }
    rows = []
    for rank, cid in enumerate(("O-01", "N-01", "N-02"), 1):
        i = _item(cid + ":mac", "mac", [cid], rank)
        i["win_done"] = True
        i["win_stamp"] = oq.win_stamp(i, payload)
        rows.append(i)
    assert [i["item_id"] for i in oq.pick_order(rows, payload, "mac")] == ["N-02:mac", "N-01:mac", "O-01:mac"]


def test_vdi_and_uir_rows_are_not_tracked():
    assert not oq.tracked(_item("UIR-05:mac", "mac", ["UIR-05"], 1))
    assert not oq.tracked(_item("VDI-01:win", "win", ["VDI-01", "VDI-02"], 1))
    assert oq.tracked(_item("STRESS-21:mac", "mac", ["STRESS-21"], 1))
    assert oq.tracked(_item("MM-001", "mac", ["DEM-06", "UIR-05"], 1))  # a row that also covers a tracked case stays


def test_mac_done_marks_windows_rows_and_sorts_them_first():
    payload = {"cases": [_case("M-01", "plan", "online"), _case("M-02", "plan", "plan")]}
    assert oq.mac_done(_item("M-01", "win", ["M-01"], 2), payload)
    assert not oq.mac_done(_item("M-02", "win", ["M-02"], 1), payload)
    assert not oq.mac_done(_item("M-01:mac", "mac", ["M-01"], 3), payload)
    rows = [dict(_item("M-02", "win", ["M-02"], 1)), dict(_item("M-01", "win", ["M-01"], 2), mac_done=True)]
    assert [i["item_id"] for i in oq.pick_order(rows, payload, "win")] == ["M-01", "M-02"]
