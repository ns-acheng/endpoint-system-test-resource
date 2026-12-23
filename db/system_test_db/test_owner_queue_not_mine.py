"""klin's cases and Linux tests are on the /testcase page but never on the owner queue (2026-12-21)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "testcase"))

import owner_queue as oq  # noqa: E402
from test_owner_queue_unsupported import FakeConn  # noqa: E402


def _case(cid, owner="Austin Cheng", ready_test="", title="t"):
    return {"id": cid, "os": {"win": {"life": "online", "Test Item": title, "Owner": owner, "ready_test": ready_test}}}


def test_not_mine_klin_and_linux():
    assert oq.not_mine(_case("CFG-03", owner="Kenmin Lin"))
    assert oq.not_mine(_case("CFG-13", ready_test="test_cfg_13_x_linux"))
    assert oq.not_mine(_case("X-1", owner="Kenmin Lin (Windows POC, code after the review)"))
    assert not oq.not_mine(_case("CFG-01"))
    mixed = _case("M-1", owner="Kenmin Lin")
    mixed["os"]["mac"] = {"life": "online", "Owner": "Austin Cheng"}
    assert not oq.not_mine(mixed)  # one block of the owner's own keeps the case on the queue
    assert not oq.not_mine({"id": "E-1", "os": {}})


def test_a_klin_case_gets_no_row():
    conn = FakeConn([])
    assert oq.sync_cases(conn, {"cases": [_case("CFG-03", owner="Kenmin Lin")]})["added"] == 0
    assert not any("insert into case_queue" in s for s, _p in conn.cur.sql)


def test_a_case_of_the_owner_still_gets_a_row():
    assert oq.sync_cases(FakeConn([]), {"cases": [_case("CFG-01")]})["added"] == 1


def test_an_existing_row_of_a_klin_case_is_closed():
    conn = FakeConn([("CFG-03:mac", "mac", "CFG-03", "undone", "", "not in the plan: added from /testcase")])
    out = oq.sync_cases(conn, {"cases": [_case("CFG-03", owner="Kenmin Lin")]})
    assert out["closed"] == 1
    assert any("state = 'done'" in s and "belong to klin" in p[0] for s, p in conn.cur.sql if p)
