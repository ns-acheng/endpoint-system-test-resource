#!/usr/bin/env python
"""cron_install.py -- the one place where scheduled jobs of the results DB are installed: the DB server, never a workstation.

    python cron_install.py check                       read only: the crontab on the VM, the file `crontab` of this repo, the diff
    python cron_install.py install --plan FILE --owner-go "WORDS"
                                                       replace the VM crontab with the file; the old one is saved on the VM first

The jobs are the lines of `crontab` next to this file. install refuses without a plan file (Steps, Changes, Before, UNDO) and the
words the owner typed for this change. It saves the old crontab as ~/crontab.bak.<time> on the VM, writes the new one with
`crontab -`, and reads it back. UNDO: `crontab ~/crontab.bak.<time>` on the VM. Credentials come from REPORT_VM_USER / REPORT_VM_PASS
like update_report_vm.py.
"""

import argparse
import difflib
import io
import os
import sys
import time

import paramiko

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HOST = os.environ.get("REPORT_VM_HOST", "10.136.218.74")
USER = os.environ.get("REPORT_VM_USER", "nsadmin")
PW = os.environ.get("REPORT_VM_PASS") or USER
HOSTNAME = "u2404-kenmin"
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crontab")
PLAN_WORDS = ("Steps", "Changes", "Before", "UNDO")
GRS_URL = "https://github.com/netskope-qe/nsclient_golden_regression_suite.git"


def load_file():
    with open(FILE, encoding="utf-8") as f:
        return f.read().rstrip("\n") + "\n"


def connect():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username=USER, password=PW, timeout=20)
    return c


def run(c, cmd, stdin=None, timeout=60):
    i, o, e = c.exec_command(cmd, timeout=timeout)
    if stdin is not None:
        i.write(stdin)
        i.channel.shutdown_write()
    out = o.read().decode("utf-8", "replace") + e.read().decode("utf-8", "replace")
    return o.channel.recv_exit_status(), out


def vm_crontab(c):
    code, out = run(c, "crontab -l 2>&1")
    return "" if "no crontab" in out else out.rstrip("\n") + "\n" if out.strip() else ""


def diff(old, new):
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), "vm crontab", "repo crontab")) or "(same)\n"


def check_host(c):
    code, out = run(c, "hostname")
    if out.strip() != HOSTNAME:
        raise SystemExit(f"refusing: host name is {out.strip()!r}, expected {HOSTNAME!r}")


def plan_ok(path):
    if not path or not os.path.isfile(path):
        return "the plan file does not exist"
    text = open(path, encoding="utf-8").read()
    missing = [w for w in PLAN_WORDS if w not in text]
    return f"the plan lacks: {', '.join(missing)}" if missing else ""


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("check", "install", "grs-read"))
    ap.add_argument("--plan")
    ap.add_argument("--owner-go", default="")
    a = ap.parse_args(argv)
    new = load_file()
    c = connect()
    try:
        check_host(c)
        if a.cmd == "grs-read":
            # read only: can the VM read the private GRS repo yet? exit 0 = yes (the page rebuild line can be turned on)
            code, out = run(c, f"GIT_TERMINAL_PROMPT=0 timeout 30 git ls-remote {GRS_URL} HEAD 2>&1 | head -3; echo EXIT=${{PIPESTATUS[0]}}")
            print(out.strip())
            return 0 if "EXIT=0" in out else 1
        old = vm_crontab(c)
        if a.cmd == "check":
            # cron runs in the VM's own time zone, so show it: a schedule written in GMT+8 is converted from this.
            print("== VM clock ==\n" + run(c, "date '+%F %T %Z %z'; timedatectl 2>/dev/null | grep -i 'time zone'")[1])
            print("== crontab on the VM ==\n" + (old or "(empty)\n"))
            print("== diff (vm -> repo) ==\n" + diff(old, new))
            return 0
        problem = plan_ok(a.plan)
        if problem:
            print("refused: " + problem)
            return 2
        if len(a.owner_go.strip()) < 4:
            print("refused: --owner-go needs the words the owner typed for this change")
            return 2
        if old == new:
            print("nothing to do: the VM crontab already equals the file")
            return 0
        bak = f"/home/{USER}/crontab.bak.{time.strftime('%Y%m%d%H%M%S')}"
        code, out = run(c, f"crontab -l > {bak} 2>/dev/null; ls -l {bak}")
        print("saved: " + out.strip())
        code, out = run(c, "crontab -", stdin=new)
        if code != 0:
            print("install failed: " + out)
            return 1
        back = vm_crontab(c)
        print("installed" if back == new else "READ-BACK DIFFERS:\n" + diff(back, new))
        print(f"UNDO: crontab {bak}   (on the VM)")
        return 0 if back == new else 1
    finally:
        c.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
