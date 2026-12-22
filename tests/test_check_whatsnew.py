"""A release stops if What's new has no notes for its version
(packaging/check_whatsnew.py, run by the windows-exe workflow)."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "check_whatsnew", Path(__file__).resolve().parent.parent / "packaging" / "check_whatsnew.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

NOTES = {"2.0.0": [("New", "Something", "")], "1.9.0": [("Fixed", "Something else", "")]}


def test_a_version_with_notes_can_be_released():
    assert check.problems("v2.0.0", NOTES, "2.0.0") == []


def test_a_version_without_notes_cannot():
    assert any("no What's new notes" in p for p in check.problems("v2.0.1", NOTES, "2.0.1"))
    assert any("no What's new notes" in p for p in check.problems("v2.0.1", {**NOTES, "2.0.1": []}, "2.0.1"))


def test_the_app_version_must_match_the_release():
    assert any("__version__" in p for p in check.problems("v2.0.0", NOTES, "1.9.0"))


def test_this_copy_has_notes_for_its_own_version():
    assert check.problems(f"v{check.__version__}") == []
