"""stored_test_name: a Windows result is stored under test_x_win, so a replay never brings the legacy name back."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ingest  # noqa: E402


def test_windows_legacy_name_gets_the_win_suffix():
    assert ingest.stored_test_name("test_stress_26_config_reload_race", "windows") == "test_stress_26_config_reload_race_win"


def test_suffixed_names_and_mac_are_untouched():
    assert ingest.stored_test_name("test_stress_26_x_win", "windows") == "test_stress_26_x_win"
    assert ingest.stored_test_name("test_stress_26_x_mac", "mac") == "test_stress_26_x_mac"
    assert ingest.stored_test_name("test_steer_01_x", "mac") == "test_steer_01_x"


def test_a_name_is_kept_when_the_run_already_holds_its_win_twin():
    both = {"test_a_01_x", "test_a_01_x_win"}
    assert ingest.stored_test_name("test_a_01_x", "windows", both) == "test_a_01_x"


def test_names_that_are_not_tests_are_not_renamed():
    assert ingest.stored_test_name("setup_check", "windows") == "setup_check"
