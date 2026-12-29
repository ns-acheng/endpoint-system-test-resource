"""done on a row nobody took says to take it first (2026-12-29: the bare 'only its holder (nobody)' read like a permission error)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "testcase"))

import owner_queue as oq  # noqa: E402
from test_owner_queue_unsupported import FakeConn  # noqa: E402


class _OneRowCur:
    def __init__(self, row):
        self.row = row

    def execute(self, sql, params=()):
        pass

    def fetchone(self):
        return self.row


class _Conn(FakeConn):
    def __init__(self, row):
        self.cur = _OneRowCur(row)


def _row(state, owner):
    return ("DOWNGRADE-01:win", 100, "win", "DOWNGRADE-01", "t", 0, 0.0, "n", state, owner, "2026-12-29")


def test_done_on_an_untaken_row_says_take_first():
    with pytest.raises(oq.QueueError) as e:
        oq.mark_done(_Conn(_row("undone", "")), "DOWNGRADE-01:win", "git")
    assert e.value.code == 403
    assert "take it first" in str(e.value)


def test_done_on_a_row_of_another_holder_is_still_refused():
    with pytest.raises(oq.QueueError) as e:
        oq.mark_done(_Conn(_row("in_progress", "git22")), "DOWNGRADE-01:win", "git")
    assert e.value.code == 403
    assert "only its holder (git22)" in str(e.value)
