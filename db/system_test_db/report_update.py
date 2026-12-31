#!/usr/bin/env python
"""report_update.py -- the one way to change what the report page says about a run: a ticket link and the verdict cell.

    python report_update.py set  --lane MAC2 --build 361 362 363 --ticket ENG-1455025
    python report_update.py set  --lane LOCAL1 --build 184 --words "duplicated"
    python report_update.py live --release 145
    python report_update.py tickets --release 144-ehf-final

The rule behind it, as typed in the chat on 2026-11-27: "to add verdict for the kt number or owner;s word, no angent's word allowed".

set   links the runs to the ticket (db.py issue set) and writes the verdict cell of every crash row of those builds into
      crash_verdicts.json ("<lane>:<build>"). The cell is a TICKET NUMBER, or the exact words of the person who asked, given
      with --words and copied unchanged. Nothing else is accepted: no description, no function name, no count, no judgement
      of an agent. The tool refuses a --ticket that is not a ticket number and a text that spans lines. It does not commit,
      push or deploy.
live  reads the live report page (after the 30 s page cache) and prints the verdict cell of every row of the crash table:
      a change is done when that cell is read here, not when the file is pushed.
"""

import argparse
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
VERDICTS = os.path.join(HERE, "crash_verdicts.json")
DB = os.path.join(HERE, "db.py")
TICKET_RE = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")
LIVE = os.environ.get("REPORT_URL", "http://10.136.218.74:8080")


def cell_value(ticket, words):
    """The text of the verdict cell: a ticket number, or the requester's words verbatim. Raises ValueError for anything else."""
    tickets = [ticket] if isinstance(ticket, str) else list(ticket or [])
    if bool(tickets) == bool(words):
        raise ValueError("give exactly one of --ticket (one or more ticket numbers) or --words (the exact words that were typed to you)")
    if tickets:
        for t in tickets:
            if not TICKET_RE.match(t):
                raise ValueError(f"'{t}' is not a ticket number like ENG-1455025; a verdict cell holds ticket numbers or typed words only")
        return ", ".join(tickets)
    text = words.strip()
    if len(text) < 3 or "\n" in text:
        raise ValueError("--words must be one line of the exact typed words, 3 characters or more")
    return text


def write_verdicts(path, lane, builds, value):
    """Set '<lane>:<build>' for every build; keeps the other entries and their order. Returns the keys written."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    keys = [f"{lane}:{b}" for b in builds]
    for k in keys:
        data[k] = value
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    return keys


def issue_list(build):
    """Text of `db.py issue list --build N`: the gate rows of the build, then the tickets that match no gate row."""
    r = subprocess.run([sys.executable, DB, "issue", "list", "--build", str(build)], capture_output=True, text=True)
    return r.stdout + r.stderr


def has_gate_row(build):
    """True when the build holds at least one gate (crash / health gate) row. Only such a row can carry a build-wide link."""
    m = re.search(r"^(\d+) gate row\(s\)", issue_list(build), re.M)
    return bool(m and int(m.group(1)) > 0)


def link_visible(ticket, build, test):
    """True when the list shows a row with this ticket, this build and (when given) this test: the read-back of a link."""
    for ln in issue_list(build).splitlines():
        if ticket in ln and re.search(rf"\b{build}\b", ln) and (not test or test in ln):
            return True
    return False


def crash_rows(page):
    """[(lane, build, verdict cell)] of the 'Crash / BSOD dumps' table of a report page."""
    i = page.find("Crash / BSOD dumps")
    seg = page[i:] if i >= 0 else ""
    tb = seg[: seg.find("</table>")]
    out = []
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", tb, re.S):
        c = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S)]
        if len(c) >= 7 and c[0].lower() != "gate":
            out.append((c[2], c[3], c[-1]))
    return out


def ticket_rows(page):
    """[(ticket, version, category, summary, test, lane, build, iter)] of the 'Tickets' table of a report page.

    The crash table's verdict cell (``crash_rows``) is a different cell of a different table; an EHF cut's Tickets table comes
    from the release's entry in ehf_final_config.json, so reading it back here is how a change to that file is proved live.
    """
    i = page.find("<h2>Tickets</h2>")
    seg = page[i:] if i >= 0 else ""
    tb = seg[: seg.find("</table>")]
    out = []
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", tb, re.S):
        c = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S)]
        if c and c[0].lower() != "ticket":
            out.append(tuple(c))
    return out


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set", help="link the runs to a ticket and write the verdict cell")
    s.add_argument("--lane", required=True, help="the lane as the crash table shows it: MAC2, LOCAL1, LOCAL2, REG ...")
    s.add_argument("--build", required=True, nargs="+", type=int)
    s.add_argument("--ticket", nargs="+", help="one or more ticket numbers, for example ENG-1455025; several go into the cell as a comma list")
    s.add_argument("--words", help="the exact typed words for the cell (only when no ticket number was given)")
    s.add_argument("--test", help="the one test that shows the symptom (its name as the build ran it); needed when the build has no gate row")
    s.add_argument("--no-link", action="store_true", help="write the cell only, do not touch the database link")
    s.add_argument("--link-only", action="store_true", help="link the runs to the ticket only; the verdict cell is not written (a second ticket on a run)")
    lv = sub.add_parser("live", help="read the verdict cells of the live page")
    lv.add_argument("--release", required=True, help="bare release number, for example 145")
    lv.add_argument("--wait", type=int, default=31, help="seconds to wait first for the 30 s page cache (default 31)")
    tk = sub.add_parser("tickets", help="read the Tickets table of the live page (an -ehf-final cut's fixed ticket list)")
    tk.add_argument("--release", required=True, help="the page's release label, for example 144-ehf-final")
    tk.add_argument("--wait", type=int, default=31, help="seconds to wait first for the 30 s page cache (default 31)")
    a = ap.parse_args(argv)
    if a.cmd == "set":
        try:
            value = cell_value(a.ticket, a.words)
        except ValueError as e:
            print("REFUSED:", e)
            return 2
        if a.ticket and not a.no_link:
            # 2026-12-31: a Functional ticket was linked to a whole build that has no gate row and its number went into the crash
            # table's cell: the link pointed at no test and the page row was never read back. A build-wide link needs a gate row;
            # otherwise the test that shows the symptom is named, and every link is read back as (ticket, build, test).
            if not a.test:
                for b in a.build:
                    if not has_gate_row(b):
                        print(f"REFUSED: build {b} has no gate row, so a build-wide link points at no test. Give --test <the test that shows the symptom>.")
                        return 2
            for t in a.ticket:
                for b in a.build:
                    cmd = [sys.executable, DB, "issue", "set", t, "--build", str(b), "--job", a.lane] + (["--test", a.test] if a.test else [])
                    r = subprocess.run(cmd, capture_output=True, text=True)
                    print(f"link {a.lane}:{b} -> {t}{' / ' + a.test if a.test else ''}: exit {r.returncode}")
                    if r.returncode != 0:
                        print((r.stdout + r.stderr).strip()[-300:])
                        return 1
                    if not link_visible(t, b, a.test):
                        print(f"READBACK FAILED: the list shows no row with {t}, build {b}{' and ' + a.test if a.test else ''}; the link is not proven")
                        return 1
                    print(f"READBACK ok: {t} / build {b}{' / ' + a.test if a.test else ''} is in the list")
        if a.link_only or a.test:  # a test-level link is not a crash-table verdict
            if not a.ticket or a.no_link:
                print("REFUSED: --link-only needs --ticket and cannot be combined with --no-link")
                return 2
            print("verdict cell not written (--link-only); the link shows in the Tickets table and the gate rows of the run")
            return 0
        print("cells written:", ", ".join(f"{k} = {value!r}" for k in write_verdicts(VERDICTS, a.lane, a.build, value)))
        print("next: commit and push crash_verdicts.json, run update_report_vm.py, then report_update.py live")
        return 0
    time.sleep(max(a.wait, 0))
    page = urllib.request.urlopen(f"{LIVE}/report/{a.release}", timeout=120).read().decode("utf-8", "replace")
    if a.cmd == "tickets":
        rows = ticket_rows(page)
        for row in rows:
            print(" | ".join(row))
        print(f"{len(rows)} ticket row(s) read from {LIVE}/report/{a.release}")
        return 0 if rows else 1
    rows = crash_rows(page)
    for lane, build, cell in rows:
        print(f"{lane} {build} | verdict cell: {cell!r}")
    print(f"{len(rows)} row(s) read from {LIVE}/report/{a.release}")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
