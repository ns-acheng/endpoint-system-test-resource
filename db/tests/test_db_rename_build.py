"""db.py rename-test --build: a name that two cases share is renamed only in the builds that ran one of them.

No live DB: the connection is a fake that returns three rows (builds 16, 17, 26) for the old name.
"""

import argparse
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "system_test_db")))

import db  # noqa: E402


class _Cur:
    def __init__(self):
        self.updates = []
        self._last = ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self._last = sql
        if sql.lstrip().startswith("UPDATE test_result"):
            self.updates.append(params)

    def fetchall(self):
        # id, job, build, verdict, run already holds the new name
        return [(1, "DEV/J", 16, "PASS", False), (2, "DEV/J", 17, "PASS", False), (3, "DEV/J", 26, "PASS", False)]

    def fetchone(self):
        return (4,)

    rowcount = 0


class _Conn:
    def __init__(self):
        self.cur = _Cur()

    def cursor(self):
        return self.cur

    def commit(self):
        pass

    def close(self):
        pass


def _args(**kw):
    base = dict(old="a", new="b", allow_new=False, tickets_only=False, build=None, fix=True)
    base.update(kw)
    return argparse.Namespace(**base)


class TestRenameBuildFilter(unittest.TestCase):
    def test_only_the_named_builds_are_updated(self):
        conn = _Conn()
        with mock.patch.object(db.dbconn, "connect", return_value=conn):
            self.assertEqual(db.cmd_rename_test(_args(build=[16, 26])), 0)
        self.assertEqual(conn.cur.updates, [("b", [1, 3])])

    def test_no_filter_updates_every_row(self):
        conn = _Conn()
        with mock.patch.object(db.dbconn, "connect", return_value=conn):
            self.assertEqual(db.cmd_rename_test(_args()), 0)
        self.assertEqual(conn.cur.updates, [("b", [1, 2, 3])])

    def test_a_build_with_no_row_fails_before_any_update(self):
        conn = _Conn()
        with mock.patch.object(db.dbconn, "connect", return_value=conn):
            self.assertEqual(db.cmd_rename_test(_args(build=[99])), 2)
        self.assertEqual(conn.cur.updates, [])


if __name__ == "__main__":
    unittest.main()
