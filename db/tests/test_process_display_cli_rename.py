"""The Keystone CLI files were renamed shuttle-cli* -> keystone-cli*; the report shows the older name as the new one."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system_test_db"))

import report  # noqa: E402

OLD_TO_NEW = {
    "shuttle-cli": "keystone-cli",
    "shuttle-cli-linux-x64": "keystone-cli-linux-x64",
    "shuttle-cli-x64.exe": "keystone-cli-x64.exe",
    "shuttle-cli-x86.exe": "keystone-cli-x86.exe",
}


def test_every_older_cli_name_is_shown_as_the_new_name():
    for old, new in OLD_TO_NEW.items():
        assert report.show_process_names(f"<td>{old}</td>") == f"<td>{new}</td>"


def test_new_names_and_other_shuttle_processes_are_untouched():
    for name in ("keystone-cli", "keystone-cli-x64.exe", "shuttle.exe", "shuttle-ctl.exe", "shuttle-launcher"):
        assert report.show_process_names(f"<td>{name}</td>") == f"<td>{name}</td>"


def test_existing_display_names_still_apply():
    assert report.show_process_names("MacOS/epais --config-dir") == "epais"
