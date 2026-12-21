"""db_dump: the pure parts (order, DDL text, folder verification, restore plan) and a restore run against a recording cursor."""

import gzip
import hashlib
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "system_test_db"))
import db_dump as dd  # noqa: E402


def _csv_gz(path, text):
    with gzip.GzipFile(filename="", mode="wb", fileobj=open(path, "wb"), mtime=0) as gz:
        gz.write(text.encode("utf-8"))


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _make_dump(folder, tampered=False):
    """A two-table dump: parent `run` (2 rows, one with a quoted newline) and child `result` (1 row)."""
    _csv_gz(os.path.join(folder, "run.csv.gz"), 'id,note\n1,"two\nlines"\n2,plain\n')
    _csv_gz(os.path.join(folder, "result.csv.gz"), "id,run_id\n7,1\n")
    with open(os.path.join(folder, "schema_live.sql"), "w", encoding="utf-8") as f:
        f.write("-- x\n")
    man = {
        "format": dd.FORMAT,
        "created_utc": "2026-12-21T00:00:00+00:00",
        "server_version": "14.23",
        "restore_order": ["run", "result"],
        "sequences": {"run_id_seq": 2, "result_id_seq": None},
        "tables": {
            "run": {"rows": 2, "sha256": _sha(os.path.join(folder, "run.csv.gz")), "columns": ["id", "note"], "references": []},
            "result": {
                "rows": 1,
                "sha256": _sha(os.path.join(folder, "result.csv.gz")),
                "columns": ["id", "run_id"],
                "references": ["run"],
            },
        },
    }
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f)
    if tampered:
        _csv_gz(os.path.join(folder, "result.csv.gz"), "id,run_id\n7,1\n8,1\n")
    return man


class Order(unittest.TestCase):
    def test_parents_come_first(self):
        self.assertEqual(dd.toposort({"a", "b", "c"}, {"c": {"b"}, "b": {"a"}}), ["a", "b", "c"])

    def test_self_reference_and_unknown_table_are_ignored(self):
        self.assertEqual(dd.toposort({"a"}, {"a": {"a", "elsewhere"}}), ["a"])

    def test_cycle_raises(self):
        with self.assertRaises(ValueError):
            dd.toposort({"a", "b"}, {"a": {"b"}, "b": {"a"}})


class Verify(unittest.TestCase):
    def test_sound_dump_has_no_problems_and_counts_a_quoted_newline_once(self):
        with tempfile.TemporaryDirectory() as d:
            _make_dump(d)
            self.assertEqual(dd.count_csv_records(os.path.join(d, "run.csv.gz")), 2)
            self.assertEqual(dd.verify_dir(d, log=lambda s: None), [])

    def test_changed_file_is_named(self):
        with tempfile.TemporaryDirectory() as d:
            _make_dump(d, tampered=True)
            self.assertTrue(any("result: sha256 differs" in p for p in dd.verify_dir(d, log=lambda s: None)))

    def test_missing_file_extra_file_and_missing_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(dd.verify_dir(d)[0].startswith("no manifest.json"))
            _make_dump(d)
            os.remove(os.path.join(d, "result.csv.gz"))
            _csv_gz(os.path.join(d, "stray.csv.gz"), "a\n1\n")
            got = " | ".join(dd.verify_dir(d, log=lambda s: None))
            self.assertIn("result: result.csv.gz is missing", got)
            self.assertIn("stray.csv.gz is in the folder but not in the manifest", got)

    def test_row_count_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            man = _make_dump(d)
            man["tables"]["run"]["rows"] = 5
            with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump(man, f)
            self.assertTrue(any("csv holds 2 records, manifest says 5" in p for p in dd.verify_dir(d, log=lambda s: None)))


CATALOG = {
    "tables": [
        {
            "name": "result",
            "columns": [
                {"name": "id", "type": "integer", "notnull": True, "default": "nextval('result_id_seq'::regclass)", "generated": False, "identity": ""},
                {"name": "run_id", "type": "integer", "notnull": True, "default": None, "generated": False, "identity": ""},
                {"name": "undone", "type": "integer", "notnull": False, "default": "(total - done)", "generated": True, "identity": ""},
            ],
            "constraints": [
                {"name": "result_pkey", "type": "p", "def": "PRIMARY KEY (id)", "refs": None},
                {"name": "result_run_id_fkey", "type": "f", "def": "FOREIGN KEY (run_id) REFERENCES run(id)", "refs": "run"},
            ],
            "indexes": [{"name": "idx_result_run", "def": "CREATE INDEX idx_result_run ON public.result USING btree (run_id)"}],
            "pk": ["id"],
        },
        {"name": "run", "columns": [{"name": "id", "type": "integer", "notnull": True, "default": None, "generated": False, "identity": ""}],
         "constraints": [], "indexes": [], "pk": ["id"]},
    ],
    "sequences": {},
    "views": [{"name": "v_run", "def": " SELECT run.id FROM run;"}],
}


class Ddl(unittest.TestCase):
    def test_ddl_shape(self):
        sql = dd.build_ddl(CATALOG)
        self.assertIn("CREATE SEQUENCE IF NOT EXISTS result_id_seq;", sql)
        self.assertIn('"undone" integer GENERATED ALWAYS AS ((total - done)) STORED', sql)
        self.assertIn('"id" integer DEFAULT nextval(\'result_id_seq\'::regclass) NOT NULL', sql)
        self.assertIn("ALTER SEQUENCE result_id_seq OWNED BY \"result\".\"id\";", sql)
        self.assertIn("CREATE INDEX idx_result_run ON public.result", sql)
        self.assertIn('CREATE VIEW "v_run" AS', sql)

    def test_foreign_keys_come_after_every_table_and_are_not_inside_the_table(self):
        sql = dd.build_ddl(CATALOG)
        self.assertLess(sql.index('CREATE TABLE "run"'), sql.index("ADD CONSTRAINT"))
        self.assertLess(sql.index('CREATE TABLE "result"'), sql.index("ADD CONSTRAINT"))
        table_block = sql[sql.index('CREATE TABLE "result"'): sql.index(");", sql.index('CREATE TABLE "result"'))]
        self.assertNotIn("FOREIGN KEY", table_block)
        self.assertIn('CONSTRAINT "result_pkey" PRIMARY KEY (id)', table_block)


class FakeCursor:
    def __init__(self, counts, after):
        self.sql, self.copied, self._counts, self._after, self._last = [], [], counts, after, None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=None):
        self.sql.append((sql, args))
        self._last = sql

    def fetchone(self):
        if "information_schema.tables" in self._last:
            return (2,)
        name = self._last.split('"')[1] if '"' in self._last else None
        return ((self._after if self.copied else self._counts).get(name, 0),)

    def copy_expert(self, sql, f):
        self.copied.append(sql)
        f.read()


class FakeConn:
    def __init__(self, cur):
        self.cur, self.committed, self.rolled = cur, False, False

    def cursor(self):
        return self.cur

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled = True

    def close(self):
        pass


class Restore(unittest.TestCase):
    def test_plan_lists_parents_first_with_the_dumped_columns(self):
        with tempfile.TemporaryDirectory() as d:
            man = _make_dump(d)
            steps = dd.plan_restore(man)
            self.assertEqual([s[0] for s in steps], ["run", "result"])
            self.assertEqual(steps[1][1], 'COPY "result" ("id", "run_id") FROM STDIN WITH CSV HEADER')

    def test_dry_run_never_connects(self):
        with tempfile.TemporaryDirectory() as d:
            _make_dump(d)
            with mock.patch.object(dd, "_connect", side_effect=AssertionError("dry-run must not connect")):
                self.assertEqual(dd.main(["restore", d, "--dry-run"]), 0)

    def test_restore_loads_in_order_and_sets_sequences(self):
        with tempfile.TemporaryDirectory() as d:
            _make_dump(d)
            cur = FakeCursor({"run": 0, "result": 0}, {"run": 2, "result": 1})
            conn = FakeConn(cur)
            with mock.patch.object(dd, "_connect", return_value=conn):
                self.assertEqual(dd.main(["restore", d, "--truncate"]), 0)
            self.assertEqual([c.split('"')[1] for c in cur.copied], ["run", "result"])
            self.assertTrue(conn.committed)
            self.assertIn(("SELECT setval(%s, %s, true)", ("run_id_seq", 2)), cur.sql)
            self.assertNotIn("result_id_seq", [a[0] for s, a in cur.sql if a and s.startswith("SELECT setval")])

    def test_row_count_mismatch_after_load_rolls_back(self):
        with tempfile.TemporaryDirectory() as d:
            _make_dump(d)
            cur = FakeCursor({}, {"run": 2, "result": 0})
            conn = FakeConn(cur)
            with mock.patch.object(dd, "_connect", return_value=conn), self.assertRaises(SystemExit):
                dd.main(["restore", d, "--truncate"])
            self.assertTrue(conn.rolled)
            self.assertFalse(conn.committed)

    def test_restore_refuses_a_dump_that_does_not_verify(self):
        with tempfile.TemporaryDirectory() as d:
            _make_dump(d, tampered=True)
            with self.assertRaises(SystemExit):
                dd.main(["restore", d, "--dry-run"])


if __name__ == "__main__":
    unittest.main()
