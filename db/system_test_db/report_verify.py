#!/usr/bin/env python
"""report_verify.py -- read a live report page and prove an EXACT string is on it, waiting until it is online.

    python report_verify.py --path report/144 --expect '<option value="hf">HF only</option>'
    python report_verify.py --path report/144 --expect '<option value="hf">HF only</option>' --absent 'old text' \
        --timeout 240 --interval 20

Write the path WITHOUT the leading slash: Git Bash rewrites an argument that starts with / into a drive path.

Why this exists (2026-12-17): a check of the form `"HF only" in text` said "present" because "EHF only" contains it, and a
change was reported done while the live page lacked it. Every expected string is therefore compared WHOLE-WORD: when the string
starts or ends with a word character, the character just outside the match must not be a word character. Give the full markup
of the thing you changed, not a word of it.

Waits (default 240 s, the page cache is 31 s) and polls until every --expect is found and every --absent is gone. Exit 0 only
then. It prints one line per string with the page URL, so the output is the proof to paste. Host: the results-DB VM only.
"""

import argparse
import re
import sys
import time
import urllib.request

BASE = "http://10.136.218.74:8080"


def find_exact(text: str, needle: str) -> int:
    """Number of whole-word occurrences of needle in text (0 for an empty needle)."""
    if not needle:
        return 0
    pat = ("(?<!\\w)" if re.match(r"\w", needle[0]) else "") + re.escape(needle) + ("(?!\\w)" if re.match(r"\w", needle[-1]) else "")
    return len(re.findall(pat, text))


def normalize_path(path: str):
    """'/report/144' and 'report/144' both give '/report/144'; a path Git Bash turned into a drive path gives None."""
    if re.match(r"^[A-Za-z]:[\\/]", path) or "Program Files" in path:
        return None
    return path if path.startswith("/") else "/" + path


def fetch(url: str, timeout: int = 60):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return type(e).__name__, ""


def verdicts(text: str, expect, absent):
    rows = []
    for s in expect:
        n = find_exact(text, s)
        rows.append((n > 0, f"expect x{n}", s))
    for s in absent:
        n = find_exact(text, s)
        rows.append((n == 0, f"absent x{n}", s))
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--path", required=True, help="page path, e.g. /report/144 or /report/144?version=hf")
    ap.add_argument("--expect", action="append", default=[], help="exact string that must be on the page (repeatable)")
    ap.add_argument("--absent", action="append", default=[], help="exact string that must NOT be on the page (repeatable)")
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--interval", type=int, default=20)
    ap.add_argument("--base", default=BASE)
    a = ap.parse_args(argv)
    if not a.expect and not a.absent:
        print("report_verify: give at least one --expect or --absent")
        return 2
    path = normalize_path(a.path)
    if path is None:
        print(f"report_verify: --path {a.path!r} was rewritten by Git Bash (a leading / becomes a drive path). Write it without the leading slash: --path report/144")
        return 2
    url = a.base + path
    deadline = time.time() + a.timeout
    while True:
        status, text = fetch(url)
        rows = verdicts(text, a.expect, a.absent) if status == 200 else []
        ok = status == 200 and all(r[0] for r in rows)
        print(f"{time.strftime('%H:%M:%S')} {url} -> {status} len {len(text)}")
        for good, how, s in rows:
            print(f"  {'OK  ' if good else 'FAIL'} {how}: {s}")
        if ok:
            print("VERIFY: OK (every string compared whole-word on the live page)")
            return 0
        if time.time() >= deadline:
            print(f"VERIFY: FAIL after {a.timeout} s -- the change is NOT online")
            return 1
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
