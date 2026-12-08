"""trace_main.first_commit: the Windows lookup must not take a _mac function for the Windows case.

STRESS-27: the mac function reached main 2026-09-04 and the Windows one 2026-12-07; the lookup by family and number used to date the
Windows case from the mac commit.
"""

import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "system_test_db", "testcase"))
sys.path.insert(0, os.path.join(HERE, "..", "system_test_db"))
import trace_main  # noqa: E402

TEST_FILE = "golden_regression/tests/SystemTest/test_x_p0.py"


def g(repo, *a):
    r = subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, (a, r.stdout, r.stderr)
    return r.stdout.strip()


def commit(repo, text, msg):
    p = os.path.join(repo, TEST_FILE)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a", newline="\n") as f:
        f.write(text)
    g(repo, "add", "-A")
    g(repo, "commit", "-q", "-m", msg)
    g(repo, "push", "-q", "origin", "HEAD:main")
    return g(repo, "rev-parse", "HEAD")


def make(td):
    bare = os.path.join(td, "remote.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
    repo = os.path.join(td, "grs")
    subprocess.run(["git", "clone", "-q", bare, repo], check=True, capture_output=True)
    g(repo, "config", "user.email", "t@example.com")
    g(repo, "config", "user.name", "T")
    return repo


def test_a_mac_function_added_first_does_not_date_the_windows_case():
    with tempfile.TemporaryDirectory() as td:
        repo = make(td)
        mac = commit(repo, "def test_stress_27_protocol_flood_mac(self):\n    pass\n", "mac port")
        win = commit(repo, "def test_stress_27_protocol_flood_win(self):\n    pass\n", "windows case")
        g(repo, "fetch", "-q", "origin")
        got_win = trace_main.first_commit(repo, "test_stress_27_protocol_flood_win", "win")
        got_mac = trace_main.first_commit(repo, "test_stress_27_protocol_flood_mac", "mac")
        assert got_win[0] == win, "Windows must be dated from its own function, not from the earlier _mac one"
        assert got_mac[0] == mac


def test_a_windows_function_added_first_still_dates_the_windows_case():
    with tempfile.TemporaryDirectory() as td:
        repo = make(td)
        win = commit(repo, "def test_stress_26_reload_race_win(self):\n    pass\n", "windows case")
        commit(repo, "def test_stress_26_reload_race_mac(self):\n    pass\n", "mac port")
        g(repo, "fetch", "-q", "origin")
        assert trace_main.first_commit(repo, "test_stress_26_reload_race_win", "win")[0] == win


def test_a_legacy_name_without_a_suffix_is_a_windows_function():
    with tempfile.TemporaryDirectory() as td:
        repo = make(td)
        legacy = commit(repo, "def test_stress_01_storm(self):\n    pass\n", "the first function, no suffix yet")
        commit(repo, "def test_stress_01_storm_mac(self):\n    pass\n", "mac port")
        g(repo, "fetch", "-q", "origin")
        assert trace_main.first_commit(repo, "test_stress_01_storm_win", "win")[0] == legacy
