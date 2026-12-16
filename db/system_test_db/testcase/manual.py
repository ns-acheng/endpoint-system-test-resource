"""Hand edits of the /testcase page data: add, change or hide one case on one OS, kept in the results DB.

The page data is a snapshot (trace_main.py writes one every midnight) built from the spec workbook, the feature plans and the
tests on main. A hand edit is a row of testcase_manual: the fields to set on the (case id, OS) block, or hidden = true to take
that block off the page. report_server.py applies the rows on top of the newest snapshot every time it serves the data, so an
edit shows at once and survives the next snapshot. Every change is also written to testcase_manual_log (who, what, when).

Nothing here needs openpyxl or git: it runs on the report server VM as it is.
"""

import datetime
import json
import re

import build_data

OSES = build_data.OS_KEYS  # ("win", "mac", "linux")
FIELDS = tuple(build_data.COLUMNS)  # the spec columns a caller may set
RELEASE_FIELDS = ("released", "created_in")  # two more keys a caller may set: the release the OS block was automated in, the release the case was created in
RELEASE_RE = re.compile(r"^R\d{3}$")
MAX_VALUE = 8000
MAX_REASON = 500
WHO_RE = re.compile(r"^[A-Za-z0-9_.@ -]{1,40}$")

DDL = """
CREATE TABLE IF NOT EXISTS testcase_manual (
    case_id    TEXT NOT NULL,
    os         TEXT NOT NULL,
    fields     JSONB NOT NULL DEFAULT '{}',
    hidden     BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (case_id, os)
);
ALTER TABLE testcase_manual ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE testcase_manual ADD COLUMN IF NOT EXISTS invalid_reason TEXT NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS testcase_manual_log (
    id      SERIAL PRIMARY KEY,
    at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    who     TEXT NOT NULL,
    action  TEXT NOT NULL,
    case_id TEXT NOT NULL,
    os      TEXT NOT NULL,
    fields  JSONB
);
"""


class ManualError(ValueError):
    """A request the API refuses (bad id, OS, field or editor name); the text goes back to the caller."""


def check_key(case_id, os_key):
    case_id = (case_id or "").strip().upper()
    if not build_data.ID_RE.match(case_id):
        raise ManualError(f"case id {case_id!r} is not <FAMILY>-<NUMBER>")
    if os_key not in OSES:
        raise ManualError(f"os must be one of {', '.join(OSES)}, got {os_key!r}")
    return case_id, os_key


def check_who(who):
    who = (who or "").strip()
    if not WHO_RE.match(who):
        raise ManualError("send your name in the X-Editor header (letters, digits, space . _ @ -, up to 40)")
    return who


def clean(fields):
    if not isinstance(fields, dict) or not fields:
        raise ManualError("the body must be a JSON object with at least one column")
    out = {}
    for key, value in fields.items():
        if key not in FIELDS and key not in RELEASE_FIELDS:
            raise ManualError(f"unknown column {key!r}; allowed: {', '.join(FIELDS + RELEASE_FIELDS)}")
        if not isinstance(value, str):
            raise ManualError(f"column {key!r} must be a string")
        if len(value) > MAX_VALUE:
            raise ManualError(f"column {key!r} is longer than {MAX_VALUE} characters")
        out[key] = value.strip()
        if key in RELEASE_FIELDS and not RELEASE_RE.match(out[key]):
            raise ManualError(f"{key!r} must be a release label such as R141, got {value!r}")
    return out


def _log(cur, who, action, case_id, os_key, fields):
    cur.execute(
        "insert into testcase_manual_log (who, action, case_id, os, fields) values (%s, %s, %s, %s, %s::jsonb)",
        (who, action, case_id, os_key, json.dumps(fields, ensure_ascii=False) if fields is not None else None),
    )


def upsert(conn, case_id, os_key, fields, who):
    """Add the block or change the given columns of it (the other columns stay). Returns the stored fields."""
    case_id, os_key = check_key(case_id, os_key)
    fields, who = clean(fields), check_who(who)
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute(
        "insert into testcase_manual (case_id, os, fields, hidden, updated_by) values (%s, %s, %s::jsonb, false, %s) "
        "on conflict (case_id, os) do update set fields = testcase_manual.fields || excluded.fields, hidden = false, "
        "updated_at = now(), updated_by = excluded.updated_by returning fields",
        (case_id, os_key, json.dumps(fields, ensure_ascii=False), who),
    )
    stored = cur.fetchone()[0]
    _log(cur, who, "upsert", case_id, os_key, fields)
    conn.commit()
    return stored


def hide(conn, case_id, os_key, who):
    """Take the block off the page (a row of the workbook or a plan stays where it is)."""
    case_id, os_key = check_key(case_id, os_key)
    who = check_who(who)
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute(
        "insert into testcase_manual (case_id, os, fields, hidden, updated_by) values (%s, %s, '{}'::jsonb, true, %s) "
        "on conflict (case_id, os) do update set hidden = true, updated_at = now(), updated_by = excluded.updated_by",
        (case_id, os_key, who),
    )
    _log(cur, who, "hide", case_id, os_key, None)
    conn.commit()


def set_invalid(conn, case_id, os_key, reason, who):
    """Mark the block invalid: the case is wrong and will not be done. The block and its id stay (no id conflict, the id is not
    free), the page and the lists show it as life "invalid" and hide it by default. The reason is required (words of the person
    who decided it)."""
    case_id, os_key = check_key(case_id, os_key)
    who = check_who(who)
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason or len(reason) > MAX_REASON:
        raise ManualError(f"send {{\"reason\": \"<why the case is invalid, 1 to {MAX_REASON} characters>\"}}")
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute(
        "insert into testcase_manual (case_id, os, fields, hidden, updated_by, invalid_reason) values (%s, %s, '{}'::jsonb, false, %s, %s) "
        "on conflict (case_id, os) do update set invalid_reason = excluded.invalid_reason, hidden = false, "
        "updated_at = now(), updated_by = excluded.updated_by",
        (case_id, os_key, who, reason),
    )
    _log(cur, who, "invalid", case_id, os_key, {"reason": reason})
    conn.commit()


def clear_invalid(conn, case_id, os_key, who):
    """Take the invalid mark off again; a row that held nothing else is deleted. Returns True when a mark was there."""
    case_id, os_key = check_key(case_id, os_key)
    who = check_who(who)
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute(
        "update testcase_manual set invalid_reason = '', updated_at = now(), updated_by = %s "
        "where case_id = %s and os = %s and invalid_reason <> ''",
        (who, case_id, os_key),
    )
    was = cur.rowcount > 0
    cur.execute(
        "delete from testcase_manual where case_id = %s and os = %s and fields = '{}'::jsonb and not hidden and invalid_reason = ''",
        (case_id, os_key),
    )
    _log(cur, who, "valid", case_id, os_key, None)
    conn.commit()
    return was


def purge(conn, case_id, os_key, who):
    """Delete the hand edit itself: a hidden block comes back, a block that only the API made is gone. Returns rows deleted."""
    case_id, os_key = check_key(case_id, os_key)
    who = check_who(who)
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute("delete from testcase_manual where case_id = %s and os = %s", (case_id, os_key))
    n = cur.rowcount
    _log(cur, who, "purge", case_id, os_key, None)
    conn.commit()
    return n


def rows(conn, case_id=None):
    """[(case_id, os, fields, hidden, updated_at, updated_by, created_at, invalid_reason)] -- an empty list when the table does not exist yet."""
    cur = conn.cursor()
    cur.execute("select to_regclass('testcase_manual') is not null")
    if not cur.fetchone()[0]:
        return []
    cur.execute("select exists (select 1 from information_schema.columns where table_name = 'testcase_manual' and column_name = 'invalid_reason')")
    reason_col = "invalid_reason" if cur.fetchone()[0] else "''"  # a table made before the column existed reads as no mark; a write adds the column
    sql = f"select case_id, os, fields, hidden, updated_at, updated_by, created_at, {reason_col} from testcase_manual"
    if case_id:
        cur.execute(sql + " where case_id = %s order by os", (case_id,))
    else:
        cur.execute(sql + " order by case_id, os")
    return cur.fetchall()


def apply(payload, edits):
    """Put the hand edits on a page payload ({"oses": [...], "cases": [...]}); returns the same payload."""
    cases = payload["cases"]
    by_id = {c["id"]: c for c in cases}
    finals = {int(k): datetime.datetime.fromisoformat(v) for k, v in (payload.get("finals") or {}).items()}
    for edit in edits:
        case_id, os_key, fields, hidden, at, who, created_at = edit[:7]
        reason = edit[7] if len(edit) > 7 else ""
        rec = by_id.get(case_id)
        if hidden:
            if rec and os_key in rec["os"]:
                del rec["os"][os_key]
                if not rec["os"]:
                    cases.remove(rec)
                    del by_id[case_id]
            continue
        if reason and not fields and (rec is None or os_key not in rec["os"]):
            continue  # the mark of a block that is not on the page (yet): nothing to mark, nothing to create
        if rec is None:
            rec = {"id": case_id, "family": case_id.split("-")[0], "os": {}, "title": "", "category": ""}
            if hasattr(created_at, "astimezone") and finals:  # a case the API made is created when it was first added
                when = created_at.astimezone(datetime.timezone.utc)
                rec["created"] = when.isoformat(timespec="seconds")
                rec["created_in"] = build_data.created_in(when, finals)
            cases.append(rec)
            by_id[case_id] = rec
        block = rec["os"].get(os_key)
        if block is None:
            block = {c: "" for c in FIELDS}
            block.update({"Status": "spec-only", "life": "plan", "released": ""})
            rec["os"][os_key] = block
        fields = dict(fields)
        made_in = fields.pop("created_in", "")
        if made_in:  # the release the case was created in, told by the person who knows (case level, not per OS)
            rec["created_in"] = made_in
        block.update(fields)
        if fields.get("released"):
            block["released_note"] = f"release set through the API by {who} on {at:%Y-%m-%d}" if hasattr(at, "strftime") else "release set through the API"
        if "Status" in fields:
            block["life"] = build_data.lifecycle(fields["Status"])
        if reason:  # the case is wrong and will not be done: the id and the text stay, the lists see life "invalid"
            block["life"], block["invalid"], block["invalid_reason"] = "invalid", True, reason
        stamp = f"{at:%Y-%m-%d}" if hasattr(at, "strftime") else str(at)[:10]
        block["manual"] = f"edited through the API by {who} on {stamp}"
        first = next(iter(rec["os"].values()))
        rec["title"], rec["category"] = first.get("Test Item", ""), first.get("Category", "")
    payload["oses"] = build_data.oses_of(cases)  # a hand edit may have added the first block of a later OS (linux)
    return payload
