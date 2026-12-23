"""db_dump.py -- dump EVERY table of the results DB into a folder that can be restored with no other file.

Why this exists (2026-12-21): the VM that holds every agent clone is going away together with the OpenStack stack, and the results
DB lives in that stack. `db.py backup` only copies the tables named in its _TABLES list (config_journal and ingester_heartbeat are
not in it) and needs the repo schema to restore. This tool asks the DB itself which tables exist, so a table added tomorrow is in
tomorrow's dump without an edit here, and it writes the DDL it read from the catalog next to the data.

    python db_dump.py list                          every table, row count, and whether the rows can be rebuilt from artifacts
    python db_dump.py dump [--out DIR] [--archive]  one consistent snapshot (a single REPEATABLE READ read-only transaction)
    python db_dump.py verify DIR [--against-db]     sha256 of every file, record count of every csv, optional live count compare
    python db_dump.py restore DIR [--apply-schema] [--truncate] [--dry-run]

Folder layout (format db_dump/1):
    manifest.json          server version, tool version, per table: columns, types, rows, sha256, foreign keys, sequences, views
    schema_live.sql        CREATE SEQUENCE / TABLE / INDEX / ALTER ... FOREIGN KEY / VIEW read from pg_catalog (not from the repo)
    <table>.csv.gz         COPY ... CSV HEADER, generated columns left out (the DB recomputes them), gzip with mtime 0
Not in a dump: roles and their passwords, pg_hba.conf, postgresql.conf, other databases of the server. They belong to the host.

Read-only on the DB for `list`, `dump`, `verify`. `restore` writes, and refuses a table that already has rows unless --truncate.
"""

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
from collections import defaultdict

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

TOOL_VERSION = "1"
FORMAT = "db_dump/1"

# Tables whose rows cannot be replayed from Jenkins artifacts or the cold store (schema.sql comments, 2026-12-21). Everything else
# listed here is only a hint for the reader; the dump itself never filters by it.
NOT_DERIVABLE = {
    "product_issue": "hand-entered triage, no artifact source",
    "gate_ticket": "hand-entered ticket per gate row, no artifact source",
    "config_journal": "only record of a tenant config before a push",
    "testcase_manual": "hand edits of the /testcase page made through the API, no other copy",
    "testcase_manual_log": "who changed which case on the /testcase page and when, no other copy",
}
NOT_INCLUDED = ["roles and passwords", "pg_hba.conf", "postgresql.conf", "other databases of the server"]


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


# ───────────────────────── pure helpers (unit tested without a DB) ─────────────────────────


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def count_csv_records(path):
    """Data records of a csv.gz (header excluded). Parsed with the csv module, so a quoted newline is not a second record."""
    csv.field_size_limit(2**31 - 1)  # sys.maxsize overflows the 32-bit C long of Windows
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        n = sum(1 for _ in csv.reader(f))
    return max(n - 1, 0)


def toposort(tables, edges):
    """Parents first. `edges` maps a table to the set of tables it references; a self reference is ignored; a cycle raises."""
    todo = {t: {p for p in edges.get(t, ()) if p != t and p in tables} for t in tables}
    out = []
    while todo:
        ready = sorted(t for t, deps in todo.items() if not deps)
        if not ready:
            raise ValueError("foreign key cycle among: " + ", ".join(sorted(todo)))
        for t in ready:
            out.append(t)
            del todo[t]
        for deps in todo.values():
            deps.difference_update(ready)
    return out


_NEXTVAL = re.compile(r"nextval\('(?P<seq>[^']+)'::regclass\)")


def _qi(name):
    return '"' + name.replace('"', '""') + '"'


def build_ddl(catalog):
    """schema_live.sql text from a catalog dict (see read_catalog). Foreign keys come last, so table order never matters."""
    out = ["-- schema_live.sql: read from pg_catalog by db_dump.py " + TOOL_VERSION + ", not copied from the repo", ""]
    seqs = []
    for t in catalog["tables"]:
        for c in t["columns"]:
            m = _NEXTVAL.search(c["default"] or "")
            if m and not c["generated"]:
                seqs.append((m.group("seq"), t["name"], c["name"]))
    for seq, _, _ in seqs:
        out.append(f"CREATE SEQUENCE IF NOT EXISTS {seq};")
    if seqs:
        out.append("")
    for t in catalog["tables"]:
        lines = []
        for c in t["columns"]:
            parts = [_qi(c["name"]), c["type"]]
            if c["generated"]:
                parts.append(f"GENERATED ALWAYS AS ({c['default']}) STORED")
            else:
                if c["identity"] in ("a", "d"):
                    parts.append("GENERATED " + ("ALWAYS" if c["identity"] == "a" else "BY DEFAULT") + " AS IDENTITY")
                elif c["default"]:
                    parts.append("DEFAULT " + c["default"])
                if c["notnull"]:
                    parts.append("NOT NULL")
            lines.append("    " + " ".join(parts))
        for con in t["constraints"]:
            if con["type"] != "f":
                lines.append(f"    CONSTRAINT {_qi(con['name'])} {con['def']}")
        out.append(f"CREATE TABLE {_qi(t['name'])} (\n" + ",\n".join(lines) + "\n);")
        out.append("")
    for seq, table, col in seqs:
        out.append(f"ALTER SEQUENCE {seq} OWNED BY {_qi(table)}.{_qi(col)};")
    if seqs:
        out.append("")
    for t in catalog["tables"]:
        for con in t["constraints"]:
            if con["type"] == "f":
                out.append(f"ALTER TABLE {_qi(t['name'])} ADD CONSTRAINT {_qi(con['name'])} {con['def']};")
        for ix in t["indexes"]:
            out.append(ix["def"] + ";")
    out.append("")
    for v in catalog["views"]:
        out.append(f"CREATE VIEW {_qi(v['name'])} AS\n{v['def'].strip()}")
    return "\n".join(out) + "\n"


def verify_dir(path, log=print):
    """Problems found in a dump folder (empty list = sound). Reads only the folder."""
    problems = []
    mpath = os.path.join(path, "manifest.json")
    if not os.path.isfile(mpath):
        return [f"no manifest.json in {path}"]
    with open(mpath, encoding="utf-8") as f:
        m = json.load(f)
    if m.get("format") != FORMAT:
        problems.append(f"format is {m.get('format')!r}, expected {FORMAT!r}")
    ddl = os.path.join(path, "schema_live.sql")
    if not os.path.isfile(ddl):
        problems.append("schema_live.sql is missing")
    for name, info in sorted(m.get("tables", {}).items()):
        fp = os.path.join(path, name + ".csv.gz")
        if not os.path.isfile(fp):
            problems.append(f"{name}: {name}.csv.gz is missing")
            continue
        if sha256_file(fp) != info["sha256"]:
            problems.append(f"{name}: sha256 differs from the manifest")
            continue
        n = count_csv_records(fp)
        if n != info["rows"]:
            problems.append(f"{name}: csv holds {n} records, manifest says {info['rows']}")
        else:
            log(f"[verify] {name:22} {n:>9} rows  sha256 ok")
    extra = {fn[:-7] for fn in os.listdir(path) if fn.endswith(".csv.gz")} - set(m.get("tables", {}))
    for name in sorted(extra):
        problems.append(f"{name}.csv.gz is in the folder but not in the manifest")
    return problems


# ───────────────────────────────── database side ─────────────────────────────────


def _connect():
    import dbconn

    return dbconn.connect()


def read_catalog(cur):
    """Tables, columns, constraints, indexes, sequences and views of schema public, as plain data."""
    cur.execute(
        """SELECT c.oid, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = 'public' AND c.relkind IN ('r','p') ORDER BY c.relname"""
    )
    rels = cur.fetchall()
    tables = []
    for oid, name in rels:
        cur.execute(
            """SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, pg_get_expr(d.adbin, d.adrelid),
                      a.attgenerated, a.attidentity
               FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
               WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum""",
            (oid,),
        )
        cols = [
            {"name": r[0], "type": r[1], "notnull": r[2], "default": r[3], "generated": r[4] == "s", "identity": r[5] or ""}
            for r in cur.fetchall()
        ]
        cur.execute(
            """SELECT conname, contype, pg_get_constraintdef(oid), confrelid::regclass::text
               FROM pg_constraint WHERE conrelid = %s ORDER BY conname""",
            (oid,),
        )
        cons = [{"name": r[0], "type": r[1], "def": r[2], "refs": r[3] if r[1] == "f" else None} for r in cur.fetchall()]
        cur.execute("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename = %s ORDER BY indexname", (name,))
        con_names = {c["name"] for c in cons}
        idx = [{"name": r[0], "def": r[1]} for r in cur.fetchall() if r[0] not in con_names]
        cur.execute(
            """SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
               WHERE i.indrelid = %s AND i.indisprimary ORDER BY array_position(i.indkey::int2[], a.attnum)""",
            (oid,),
        )
        tables.append({"name": name, "columns": cols, "constraints": cons, "indexes": idx, "pk": [r[0] for r in cur.fetchall()]})
    cur.execute("SELECT sequencename, last_value FROM pg_sequences WHERE schemaname = 'public' ORDER BY sequencename")
    sequences = {r[0]: r[1] for r in cur.fetchall()}
    cur.execute("SELECT viewname, definition FROM pg_views WHERE schemaname = 'public' ORDER BY viewname")
    views = [{"name": r[0], "def": r[1]} for r in cur.fetchall()]
    return {"tables": tables, "sequences": sequences, "views": views}


def _fk_edges(catalog):
    edges = defaultdict(set)
    for t in catalog["tables"]:
        for c in t["constraints"]:
            if c["type"] == "f" and c["refs"]:
                edges[t["name"]].add(c["refs"].split(".")[-1].strip('"'))
    return edges


def _stamp():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def cmd_list(a):
    conn = _connect()
    with conn.cursor() as cur:
        cat = read_catalog(cur)
        print(f"{'table':24}{'rows':>10}  rebuildable from artifacts")
        for t in cat["tables"]:
            cur.execute(f"SELECT count(*) FROM {_qi(t['name'])}")
            why = NOT_DERIVABLE.get(t["name"])
            print(f"{t['name']:24}{cur.fetchone()[0]:>10}  " + (f"NO: {why}" if why else "yes (or operational)"))
        print(f"views: {', '.join(v['name'] for v in cat['views']) or '-'}")
    conn.close()
    return 0


def cmd_dump(a):
    import dbconn

    out = a.out or os.path.join(os.path.expanduser("~"), "grs_tools", "db_dumps", "dump-" + _stamp())
    if os.path.exists(out) and os.listdir(out):
        raise SystemExit(f"[dump] {out} already holds files; give an empty or new folder (a dump never overwrites)")
    os.makedirs(out, exist_ok=True)
    conn = _connect()
    conn.set_session(isolation_level="REPEATABLE READ", readonly=True)  # one snapshot for every table
    manifest = {
        "format": FORMAT,
        "tool_version": TOOL_VERSION,
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "source": {k: v for k, v in dbconn.settings().items() if k != "GRS_DB_PASSWORD"},
        "not_included": NOT_INCLUDED,
        "tables": {},
    }
    with conn.cursor() as cur:
        cur.execute("SHOW server_version")
        manifest["server_version"] = cur.fetchone()[0]
        cat = read_catalog(cur)
        edges = _fk_edges(cat)
        order = toposort({t["name"] for t in cat["tables"]}, edges)
        by_name = {t["name"]: t for t in cat["tables"]}
        total = 0
        for name in order:
            t = by_name[name]
            cols = [c["name"] for c in t["columns"] if not c["generated"]]
            skipped = [c["name"] for c in t["columns"] if c["generated"]]
            sel = ", ".join(_qi(c) for c in cols)
            orderby = f" ORDER BY {', '.join(_qi(c) for c in t['pk'])}" if t["pk"] else ""
            path = os.path.join(out, name + ".csv.gz")
            with open(path, "wb") as raw:
                with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
                    cur.copy_expert(f"COPY (SELECT {sel} FROM {_qi(name)}{orderby}) TO STDOUT WITH CSV HEADER", gz)
            cur.execute(f"SELECT count(*) FROM {_qi(name)}")
            rows = cur.fetchone()[0]
            size = os.path.getsize(path)
            total += size
            manifest["tables"][name] = {
                "rows": rows,
                "bytes": size,
                "sha256": sha256_file(path),
                "columns": cols,
                "generated_columns_left_out": skipped,
                "types": {c["name"]: c["type"] for c in t["columns"]},
                "primary_key": t["pk"],
                "references": sorted(edges.get(name, ())),
                "rebuildable_from_artifacts": name not in NOT_DERIVABLE,
                "why_not": NOT_DERIVABLE.get(name),
            }
            print(f"[dump] {name:22} {rows:>9} rows  {size:>10} B")
        manifest["sequences"] = cat["sequences"]
        manifest["views"] = [v["name"] for v in cat["views"]]
        manifest["restore_order"] = order
    conn.rollback()
    conn.close()
    with open(os.path.join(out, "schema_live.sql"), "w", encoding="utf-8", newline="\n") as f:
        f.write(build_ddl(cat))
    with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    problems = verify_dir(out, log=lambda s: None)
    if problems:
        for p in problems:
            print("[dump] PROBLEM:", p)
        raise SystemExit("[dump] the folder that was just written does not verify; do not rely on it")
    print(f"[ok] dump -> {out}  ({len(manifest['tables'])} tables, {total} bytes, read back and verified)")
    if a.archive:
        arc = out.rstrip("/\\") + ".tar.gz"
        with tarfile.open(arc, "w:gz") as tf:
            tf.add(out, arcname=os.path.basename(out.rstrip("/\\")))
        print(f"[ok] archive -> {arc}  sha256={sha256_file(arc)}")
    print("[!] this folder holds the whole DB: copy it OUTSIDE the stack that is going away, then run `verify` on the copy")
    return 0


def cmd_verify(a):
    problems = verify_dir(a.dir)
    if a.against_db:
        with open(os.path.join(a.dir, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        conn = _connect()
        with conn.cursor() as cur:
            for name, info in sorted(m["tables"].items()):
                cur.execute(f"SELECT count(*) FROM {_qi(name)}")
                live = cur.fetchone()[0]
                tag = "same" if live == info["rows"] else f"differs (live {live}, dump {info['rows']})"
                print(f"[against-db] {name:22} {tag}")
        conn.close()
    for p in problems:
        print("[verify] PROBLEM:", p)
    print("[verify] OK" if not problems else f"[verify] {len(problems)} problem(s)")
    return 1 if problems else 0


def plan_restore(manifest):
    """Table order for a restore and the COPY statement of each, from the manifest alone."""
    order = manifest.get("restore_order") or toposort(set(manifest["tables"]), {t: set(i["references"]) for t, i in manifest["tables"].items()})
    steps = []
    for name in order:
        info = manifest["tables"][name]
        cols = ", ".join(_qi(c) for c in info["columns"])
        steps.append((name, f"COPY {_qi(name)} ({cols}) FROM STDIN WITH CSV HEADER", info["rows"]))
    return steps


def cmd_restore(a):
    problems = verify_dir(a.dir, log=lambda s: None)
    if problems:
        raise SystemExit("[restore] the dump does not verify: " + "; ".join(problems))
    with open(os.path.join(a.dir, "manifest.json"), encoding="utf-8") as f:
        m = json.load(f)
    steps = plan_restore(m)
    print(f"[restore] dump of {m['created_utc']} from server {m.get('server_version')}: {len(steps)} tables")
    if a.dry_run:
        for name, sql, rows in steps:
            print(f"[dry-run] {rows:>9} rows  {sql[:110]}")
        print("[dry-run] schema_live.sql " + ("would be applied" if a.apply_schema else "not applied (--apply-schema)") + "; nothing was written")
        return 0
    conn = _connect()
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'")
        have = cur.fetchone()[0]
        if a.apply_schema:
            if have:
                conn.close()
                raise SystemExit(f"[restore] --apply-schema needs an empty database, this one has {have} tables")
            with open(os.path.join(a.dir, "schema_live.sql"), encoding="utf-8") as f:
                cur.execute(f.read())
            print("[restore] schema_live.sql applied")
        names = [s[0] for s in steps]
        if a.truncate:
            cur.execute("TRUNCATE " + ", ".join(_qi(n) for n in names) + " CASCADE")
            print(f"[restore] truncated {len(names)} tables")
        else:
            for n in names:
                cur.execute(f"SELECT count(*) FROM {_qi(n)}")
                c = cur.fetchone()[0]
                if c:
                    conn.rollback()
                    conn.close()
                    raise SystemExit(f"[restore] {n} already has {c} rows; use an empty database or --truncate (destructive)")
        for name, sql, rows in steps:
            with gzip.open(os.path.join(a.dir, name + ".csv.gz"), "rb") as f:
                cur.copy_expert(sql, f)
            cur.execute(f"SELECT count(*) FROM {_qi(name)}")
            got = cur.fetchone()[0]
            print(f"[restore] {name:22} {got:>9} rows (dump had {rows})")
            if got != rows:
                conn.rollback()
                conn.close()
                raise SystemExit(f"[restore] {name}: {got} rows after the load, the dump had {rows}; rolled back")
        for seq, last in sorted((m.get("sequences") or {}).items()):
            if last is not None:
                cur.execute("SELECT setval(%s, %s, true)", (seq, last))
    conn.commit()
    conn.close()
    print("[ok] restore complete (sequences set to the dumped last values)")
    return 0


def main(argv=None):
    _utf8()
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="every table with its row count").set_defaults(fn=cmd_list)
    d = sub.add_parser("dump", help="write a full dump (read-only on the DB)")
    d.add_argument("--out", help="new or empty folder (default ~/grs_tools/db_dumps/dump-<UTC stamp>)")
    d.add_argument("--archive", action="store_true", help="also write <out>.tar.gz and print its sha256")
    d.set_defaults(fn=cmd_dump)
    v = sub.add_parser("verify", help="check a dump folder, no DB needed")
    v.add_argument("dir")
    v.add_argument("--against-db", action="store_true", help="also compare row counts with the live DB (read-only)")
    v.set_defaults(fn=cmd_verify)
    r = sub.add_parser("restore", help="load a dump into a DB (writes)")
    r.add_argument("dir")
    r.add_argument("--apply-schema", action="store_true", help="run schema_live.sql first (database must have no tables)")
    r.add_argument("--truncate", action="store_true", help="empty the dumped tables first (destructive)")
    r.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    r.set_defaults(fn=cmd_restore)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
