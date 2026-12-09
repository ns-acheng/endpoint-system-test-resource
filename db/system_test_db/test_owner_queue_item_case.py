"""A row id with a lowercase platform suffix ("STRESS-21:mac") is found by take / done / release whatever case the caller writes."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "testcase"))

import owner_queue as oq  # noqa: E402


class FakeCur:
    """Holds one stored row; answers the lookup only when the SQL compares case-blind, as a real upper() = upper() would."""

    def __init__(self, stored):
        self.stored, self.sql, self.found = stored, [], False

    def execute(self, sql, params=()):
        self.sql.append((sql, params))
        if "where upper(item_id) = upper(%s)" in sql:
            self.found = params[0].upper() == self.stored[0].upper()
        elif "where item_id = %s" in sql:
            self.found = params[0] == self.stored[0]  # the old exact-case lookup

    def fetchone(self):
        return self.stored if self.found else None


class FakeConn:
    def __init__(self, stored):
        self.cur = FakeCur(stored)

    def cursor(self):
        return self.cur


def _stored(state="in_progress", owner="git55"):
    # the columns of COLS: item_id, rank, platform, cases, title, score, days, note, state, owner, updated_at
    return ("STRESS-21:mac", 1, "mac", "STRESS-21", "t", 0, 0, "n", state, owner, None)


@pytest.mark.parametrize("asked", ["STRESS-21:mac", "stress-21:mac", "STRESS-21:MAC"])
def test_owned_finds_a_lowercase_suffix_row_in_any_case(asked):
    cur, row = oq._owned(FakeConn(_stored()), asked, "git55")
    assert row["item_id"] == "STRESS-21:mac"


def test_owned_still_says_404_for_a_row_that_does_not_exist():
    with pytest.raises(oq.QueueError) as e:
        oq._owned(FakeConn(_stored()), "NOPE-1:mac", "git55")
    assert e.value.code == 404
