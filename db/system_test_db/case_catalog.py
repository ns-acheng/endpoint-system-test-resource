"""The one list of test cases and families every page reads, so the pages cannot drift apart.

Four pages show cases and families: /testcase, /testcase-auto-rate, /query and /resource. Each used to count in its own way (the
spec rows, the cases that are not marked wrong, the test names that have a result, the names that have resource samples), so the
same question ("how many cases, how many families") had four answers. This module is the only place that decides:

  * a CASE is a spec case with at least one block that is not marked wrong ("invalid"); the id is FAMILY-NN (STRESS-26);
  * a FAMILY is the part of the id before the dash;
  * a case is DONE on an OS when its block there is online; the test function that proves it is the block's ``ready_test``;
  * a test name is a name the DB holds results for; it is "on the list" when it is the ready_test of a done block,
    and "other" otherwise (an old name, a step of a one-case-per-file suite, a case that is not done yet).

Everything takes the /testcase payload (``{"cases": [...], ...}``) and nothing else: no database, no page code. The pages add the
per-name facts they own (results, samples) next to these lists; ``summary()`` is the line every page prints, and sync_check.py
compares those lines across the live pages.
"""

import re

# like testcase/trace_main.py: test_stress_26_... -> STRESS-26, plus an optional letter after the number (test_uir_02b_...)
NAME_ID_RE = re.compile(r"^test_([a-z][a-z0-9]*)_(\d+)[a-z]?(?:_|$)")
OSES = ("win", "mac")


def _cases(payload):
    return (payload or {}).get("cases") or []


def is_case(case):
    """A spec row counts as a case unless every block of it is marked wrong (invalid)."""
    blocks = (case.get("os") or {}).values()
    return any(b.get("life") != "invalid" for b in blocks)


def family_of(case_id):
    return str(case_id).split("-", 1)[0].upper()


def cases(payload):
    return [c for c in _cases(payload) if is_case(c)]


def is_test_function_name(name):
    """A ready_test must be a test function name; a file name (test_fc02.py) or a free-text value is a spec data problem."""
    return bool(name) and str(name).startswith("test_") and not str(name).endswith(".py") and " " not in str(name)


def done_blocks(payload):
    """[(case_id, os, ready_test)] for every online block of a real case, in spec order."""
    out = []
    for c in cases(payload):
        for o in OSES:
            b = (c.get("os") or {}).get(o)
            if b and b.get("life") == "online":
                out.append((c["id"], o, b.get("ready_test") or ""))
    return out


def done_tests(payload):
    """{test name: (case id, os)} for every done block whose ready_test is a real test function name."""
    return {rt: (cid, o) for cid, o, rt in done_blocks(payload) if is_test_function_name(rt)}


def odd_ready_tests(payload):
    """[(case id, os, ready_test)] of the done blocks whose ready_test is empty or not a test function name."""
    return [(cid, o, rt) for cid, o, rt in done_blocks(payload) if not is_test_function_name(rt)]


def families(payload, done_only=False):
    """Sorted family names of the real cases (done_only: of the cases that are done on some OS)."""
    if done_only:
        return sorted({family_of(cid) for cid, _o, _rt in done_blocks(payload)})
    return sorted({family_of(c["id"]) for c in cases(payload)})


def family_counts(payload):
    """{family: {"cases": n, "done_win": n, "done_mac": n}} -- the same numbers for every page that prints a family."""
    out = {}
    for c in cases(payload):
        row = out.setdefault(family_of(c["id"]), {"cases": 0, "done_win": 0, "done_mac": 0})
        row["cases"] += 1
        for o in OSES:
            b = (c.get("os") or {}).get(o)
            if b and b.get("life") == "online":
                row["done_" + o] += 1
    return out


def map_name(name, payload):
    """(case id, os, how) for a test name, or None. how is 'ready_test' (it is a done block's test) or 'id' (the name carries a case
    id of a real case; the case may not be done). A name with no case id (a step of a one-case-per-file suite) maps to None."""
    hit = done_tests(payload).get(name)
    if hit:
        return hit[0], hit[1], "ready_test"
    m = NAME_ID_RE.match(name or "")
    if not m:
        return None
    case_id = f"{m.group(1).upper()}-{m.group(2)}"
    if not any(c["id"] == case_id for c in cases(payload)):
        return None
    return case_id, "mac" if str(name).endswith("_mac") else "win", "id"


def summary(payload):
    """The numbers every page prints. All of them come from the payload alone."""
    cs = cases(payload)
    blocks = done_blocks(payload)
    return {
        "rows": len(_cases(payload)),
        "cases": len(cs),
        "families": len(families(payload)),
        "done_win": sum(1 for _c, o, _r in blocks if o == "win"),
        "done_mac": sum(1 for _c, o, _r in blocks if o == "mac"),
        "done_families": len(families(payload, done_only=True)),
        "done_tests": len(done_tests(payload)),
        "odd_ready_tests": len(odd_ready_tests(payload)),
    }


def summary_text(payload):
    """The one line the four pages print under their title; sync_check.py parses it, so its shape is fixed."""
    s = summary(payload)
    return (
        f"Cases {s['cases']} | Families {s['families']} | Done Windows {s['done_win']} | Done macOS {s['done_mac']}"
        f" | Done families {s['done_families']}"
    )


SUMMARY_RE = re.compile(
    r"Cases (\d+) \| Families (\d+) \| Done Windows (\d+) \| Done macOS (\d+) \| Done families (\d+)"
)


def parse_summary_text(text):
    """The numbers of a summary_text line found anywhere in `text` (a page body), or None."""
    m = SUMMARY_RE.search(text or "")
    return tuple(int(x) for x in m.groups()) if m else None
