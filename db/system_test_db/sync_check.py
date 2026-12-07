"""Do the four pages (/testcase, /testcase-auto-rate, /query, /resource) say the same about cases and families?

    python sync_check.py [http://host:port]      exit 0 = in sync, 1 = problems (one line each)

report_servers_status.py runs it after every deploy, so a page that drifts from the others shows as STATUS: PROBLEM.

What is compared (all of it from the live pages, nothing from the database):
  1. /testcase/data.json carries the summary line, and it equals the line recomputed from the cases in the same file
     (the server path that builds it is case_catalog.summary_text, the only place that counts);
  2. /query and /resource print the same summary line;
  3. the done test names listed on /query and on /resource are the same set, and it is the done_tests list of the payload;
  4. the /testcase page and the auto-rate page have the element that prints the line (they draw it from data.json in the browser).
"""

import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import case_catalog  # noqa: E402

DEFAULT_BASE = "http://10.136.218.74:8080"
_QLIST_RE = re.compile(r'<div class="qlist">(.*?)</div>', re.S)
_NAME_RE = re.compile(r'name="test" value="([^"]+)"')


def _get(base, path):
    return urllib.request.urlopen(base + path, timeout=120).read().decode("utf-8", "replace")


def listed_names(html):
    """The names of the FIRST qlist of a page (the done list); the second one, in a <details>, is the 'other names' list."""
    m = _QLIST_RE.search(html)
    return sorted(_NAME_RE.findall(m.group(1))) if m else []


def check(base=DEFAULT_BASE):
    problems = []
    try:
        payload = json.loads(_get(base, "/testcase/data.json"))
    except Exception as e:  # noqa: BLE001
        return [f"/testcase/data.json unreadable: {type(e).__name__} {e}"]
    want = case_catalog.summary_text(payload)
    if payload.get("summary_text") != want:
        problems.append(f"data.json summary_text {payload.get('summary_text')!r} != recomputed {want!r}")
    pages = {}
    for path in ("/query", "/resource", "/testcase", "/testcase-auto-rate"):
        try:
            pages[path] = _get(base, path)
        except Exception as e:  # noqa: BLE001
            problems.append(f"{path} unreadable: {type(e).__name__} {e}")
    for path in ("/query", "/resource"):
        if path not in pages:
            continue
        got = case_catalog.parse_summary_text(pages[path])
        if got != case_catalog.parse_summary_text(want):
            problems.append(f"{path} prints {got}, data.json says {case_catalog.parse_summary_text(want)}")
    for path in ("/testcase", "/testcase-auto-rate"):
        if path in pages and 'id="catsum"' not in pages[path] and "id='catsum'" not in pages[path]:
            problems.append(f"{path} has no catsum element (it would not print the summary line)")
    done = sorted(case_catalog.done_tests(payload))
    for path in ("/query", "/resource"):
        if path in pages:
            names = listed_names(pages[path])
            if names != done:
                problems.append(
                    f"{path} lists {len(names)} done names, the payload has {len(done)} "
                    f"(missing {sorted(set(done) - set(names))[:3]}, extra {sorted(set(names) - set(done))[:3]})"
                )
    return problems


def main(argv):
    base = argv[0] if argv else DEFAULT_BASE
    problems = check(base)
    for p in problems:
        print("SYNC PROBLEM:", p)
    print("SYNC:", "OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
