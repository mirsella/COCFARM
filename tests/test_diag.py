"""farmbot/diag.py: what the log needs to tell what went wrong."""

import faulthandler
import logging
import sys
import threading
import time

import pytest

from farmbot import diag


def _raise_deep():
    def inner():
        raise KeyError("gold")

    inner()


def _caught():
    try:
        _raise_deep()
    except KeyError as exc:
        return exc


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(diag, "_said", {})


def test_where_names_cocfarms_own_lines_innermost_first(monkeypatch):
    exc = _caught()
    # (These tests aren't in the farmbot folder: count them as if they were.)
    monkeypatch.setattr(diag, "Path", _AsFarmbot)
    at = diag.where(exc)
    assert at.startswith("test_diag.py:") and " inner < test_diag.py:" in at and at.endswith("_caught")
    assert diag.failure(exc).startswith("KeyError: 'gold' (at test_diag.py:")


def test_where_is_empty_for_others_code():
    exc = _caught()
    assert diag.where(exc) == "" and diag.failure(exc) == "KeyError: 'gold'"


class _AsFarmbot(type(diag.Path())):
    @property
    def parts(self):
        return ("farmbot", *super().parts)


def test_the_same_failures_traceback_is_logged_once_an_hour(caplog, monkeypatch):
    log = logging.getLogger("farmbot.test")
    clock = [1000.0]
    monkeypatch.setattr(diag.time, "monotonic", lambda: clock[0])
    with caplog.at_level(logging.INFO):
        assert diag.traceback_to_file(log, _caught(), "the round")
        assert not diag.traceback_to_file(log, _caught())
        assert diag.traceback_to_file(log, ValueError("other"))  # (another failure: its own)
        clock[0] += diag.TRACEBACK_EVERY
        assert diag.traceback_to_file(log, _caught())
    records = [r for r in caplog.records if r.message.startswith("Traceback")]
    assert len(records) == 3 and all(r.exc_info and r.file_only for r in records)
    assert records[0].message == "Traceback (the round):"


def test_errors_nothing_caught_go_to_the_log(caplog, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    diag.install(None)
    with caplog.at_level(logging.ERROR):
        thread = threading.Thread(target=_raise_deep, name="farm 2")
        thread.start()
        thread.join()
        exc = _caught()
        sys.excepthook(type(exc), exc, exc.__traceback__)
    said = [r for r in caplog.records if r.levelname == "CRITICAL"]
    assert [r.getMessage() for r in said] == ["Uncaught error in thread farm 2: KeyError: 'gold'",
                                              "Uncaught error: KeyError: 'gold'"]
    assert all(r.exc_info for r in said)


def test_hard_crashes_have_a_file_of_their_own(tmp_path):
    try:
        diag._crash_trace(tmp_path / "logs" / diag.CRASH_FILE)
        assert faulthandler.is_enabled()
    finally:
        faulthandler.disable()
        if diag._crash_file is not None:
            diag._crash_file.close()
            diag._crash_file = None
        if sys.__stderr__ is not None:
            faulthandler.enable(sys.__stderr__)  # (pytest's own, as it was)
    path = tmp_path / "logs" / diag.CRASH_FILE
    assert path.read_text("utf-8").startswith("--- COCFARM ")
    assert diag.crashes(path) == []  # (a start alone: no crash)
    with path.open("a", encoding="utf-8") as f:
        f.write("Windows fatal exception: access violation\n")
    assert diag.crashes(path)[-1] == "Windows fatal exception: access violation"


class _Device:
    serial = "127.0.0.1:5557"

    def __init__(self, answers):
        self.answers = answers

    def shell(self, *args):
        answer = self.answers[args[0] if args[0] != "wm" else " ".join(args[:2])]
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_the_device_says_the_games_version_and_its_display(monkeypatch):
    monkeypatch.setattr(diag, "facts", {})
    device = _Device({"dumpsys": "Packages:\n  Package [com.supercell.clashofclans]\n    versionCode=1\n"
                                 "    versionName=17.1.5\n", "getprop": "9\n",
                      "wm size": "Physical size: 1080x1920\nOverride size: 860x672\n",
                      "wm density": RuntimeError("no answer")})
    found = diag.device_facts(device, "com.supercell.clashofclans")
    assert found == {"game": "17.1.5", "android": "9", "display": "860x672 (its own 1080x1920)"}
    assert diag.facts["127.0.0.1:5557"] == found
    assert diag.describe_facts(found) == "game 17.1.5, Android 9, display 860x672 (its own 1080x1920)"
    assert diag.device_facts(object(), "x") == {}  # (a stand-in device without a shell)


def test_the_window_shows_a_failure_without_its_traceback():
    from farmbot.gui import _OneLineFormatter

    exc = _caught()
    record = logging.LogRecord("farmbot", logging.INFO, __file__, 1, "Traceback (x):", None,
                               (type(exc), exc, exc.__traceback__))
    assert _OneLineFormatter("%(message)s").format(record) == "Traceback (x):"
    assert "KeyError" in logging.Formatter("%(message)s").format(record)  # (the file's still has it)


def test_startup_says_versions():
    assert diag.startup().startswith("COCFARM ") and "Python " in diag.startup()


def test_the_log_carries_on_when_another_window_holds_it_at_midnight(tmp_path, monkeypatch):
    import os

    from farmbot import cli

    path = tmp_path / "farmbot.log"
    handler = cli._DailyLog(str(path), when="midnight", backupCount=3, encoding="utf-8")
    try:
        def held(src, dst):
            raise PermissionError(32, "being used by another process")

        monkeypatch.setattr(os, "rename", held)
        handler.rolloverAt = int(time.time()) - 1  # (midnight's past)
        record = logging.LogRecord("farmbot", logging.INFO, __file__, 1, "after midnight", None, None)
        handler.emit(record)
        handler.emit(record)
    finally:
        handler.close()
    assert path.read_text("utf-8").count("after midnight") == 2 and handler.rolloverAt > time.time()
