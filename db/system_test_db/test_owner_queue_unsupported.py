"""A case marked unsupported on an OS is never queued for that OS, and a row that already holds it is closed."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "testcase"))

import owner_queue as oq  # noqa: E402


class FakeCur:
    def __init__(self, rows):
        self.rows, self.sql, self.last = rows, [], ""

    def execute(self, sql, params=()):
        self.sql.append((sql, params))
        self.last = sql

    def fetchall(self):
        return self.rows if "from case_queue order by rank" in self.last else []

    def fetchone(self):
        return (0,)


class FakeConn:
    def __init__(self, rows):
        self.cur = FakeCur(rows)

    def cursor(self):
        return self.cur

    def commit(self):
        pass


def _payload(mac_life):
    return {"cases": [{"id": "S-04", "os": {"win": {"life": "online", "Test Item": "t"}, "mac": {"life": mac_life, "Test Item": "t"}}}]}


def test_a_row_whose_only_case_is_unsupported_is_closed():
    conn = FakeConn([("S-04:mac", "mac", "S-04", "undone", "", "not in the plan")])
    out = oq.sync_cases(conn, _payload("unsupported"))
    assert out["closed"] == 1
    assert any("state = 'done'" in s and "unsupported on mac" in p[0] for s, p in conn.cur.sql if p)


def test_an_unsupported_block_gets_no_new_row():
    conn = FakeConn([])
    out = oq.sync_cases(conn, _payload("unsupported"))
    assert out["added"] == 0
    assert not any("insert into case_queue" in s for s, _p in conn.cur.sql)


def test_a_plain_missing_mac_block_still_gets_a_row():
    conn = FakeConn([])
    payload = {"cases": [{"id": "S-05", "os": {"win": {"life": "online", "Test Item": "t"}}}]}
    assert oq.sync_cases(conn, payload)["added"] == 1
