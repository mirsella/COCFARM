"""The window's start on a new player's PC: a small screen at a big Windows
scale, and a folder COCFARM can't write in."""

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
pytest.importorskip("qfluentwidgets")

from farmbot import recovery, splash  # noqa: E402


@pytest.mark.parametrize("percent", [100, 125, 150, 175, 200])
def test_the_window_fits_a_1366_x_768_screen_at_any_windows_scale(percent):
    scale = percent / 100
    width, height = 1366, 768 - round(48 * scale)  # (the taskbar grows with the scale)
    drawn = scale * splash.fit_scale(width, height, round(96 * scale))
    assert width / drawn >= splash.SMALLEST[0] and height / drawn >= splash.SMALLEST[1]
    assert drawn >= 1  # never smaller than Windows' own 100%


def test_a_screen_with_room_is_left_alone():
    assert splash.fit_scale(1920, 1032, 96) == 1
    assert splash.fit_scale(1920, 1008, 144) == 1  # 1280 x 672
    assert splash.fit_scale(3840, 2016, 288) == 1
    assert splash.fit_scale(1024, 560, 96) == 1  # too small at 100% too: not drawn smaller than that


def test_the_programs_cocfarm_opens_keep_their_own_size(monkeypatch):
    """The emulators are Qt programs too: they'd be drawn smaller as well."""
    made = []
    monkeypatch.delenv("QT_SCALE_FACTOR", raising=False)
    monkeypatch.setattr(splash, "_work_area", lambda: (1366, 696, 144))

    class App:
        @staticmethod
        def instance():
            return None

        def __init__(self, argv):
            made.append(os.environ.get("QT_SCALE_FACTOR"))

    monkeypatch.setattr(splash, "QApplication", App)
    splash.application()
    assert made == ["0.7200"] and "QT_SCALE_FACTOR" not in os.environ
    monkeypatch.setenv("QT_SCALE_FACTOR", "0.5")  # the player's own: kept
    splash.application()
    assert made[1:] == ["0.5"] and os.environ["QT_SCALE_FACTOR"] == "0.5"


def test_a_window_too_big_for_the_screen_shows_its_title_bar():
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QWidget

    class Screen:
        @staticmethod
        def availableGeometry():  # noqa: N802 (Qt's name)
            return QRect(0, 0, 911, 464)

    app = splash.application()
    window = QWidget()
    window.setMinimumSize(*splash.SMALLEST)
    splash._centre(window, Screen())
    assert (window.geometry().left(), window.geometry().top()) == (0, 0), app


def test_an_address_without_its_port_is_a_mistake():
    """COCFARM connects to an address by its port; without one nothing answered."""
    from farmbot.form import validate

    def wrong(serial, mode="manual"):
        return "device.serial" in validate({"device.mode": mode, "device.serial": serial})[1]

    assert wrong("192.168.1.20") and wrong("127.0.0.1:5555 x")
    assert not any(map(wrong, ("", "127.0.0.1:5555", "emulator-5554", "R58M12ABCDE")))
    assert not wrong("192.168.1.20", "mumu")  # (not used)


# ---------------------------------------------------------------- a folder without write access
@pytest.fixture
def _locked(monkeypatch):
    real = Path.write_bytes

    def write(self, data):
        if self.name.startswith(".cocfarm-write-test"):
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", write)
    monkeypatch.setattr(recovery, "_asked", False)


def test_a_folder_that_cant_be_written_in_is_said_with_what_to_do(_locked, tmp_path):
    asked = []
    assert recovery.locked_folder(tmp_path, ask=lambda *a: asked.append(a))
    text, buttons, detail = asked[0]
    assert "can't save" in text and "move the whole TwinHalls folder" in detail and str(tmp_path) in detail
    assert buttons == ["Close"]  # another version wouldn't help
    assert recovery.settled()  # (nor is it asked again as "COCFARM couldn't start")


def test_cocfarm_doesnt_start_in_a_locked_folder(_locked, tmp_path, monkeypatch):
    from farmbot import cli, gui, gui_wake

    monkeypatch.setattr(splash, "show", lambda: None)
    monkeypatch.setattr(gui_wake, "bring_up_open", lambda folder: False)
    monkeypatch.setattr(recovery, "_ask", lambda *a: None)
    monkeypatch.setattr(gui, "run_gui", lambda *a, **k: pytest.fail("opened"))
    args = cli.build_parser().parse_args(["-c", str(tmp_path / "farmbot.toml"), "gui"])
    assert cli.cmd_gui(args) == 1


def test_a_folder_that_can_be_written_in_starts_and_nothing_is_left_there(tmp_path):
    folder = tmp_path / "Zoë für 农场"
    assert not recovery.locked_folder(folder, ask=lambda *a: pytest.fail("asked"))
    assert list(folder.iterdir()) == []


def test_the_exe_starts_without_its_console_log(monkeypatch, tmp_path):
    """The windowed exe opens farmbot.log before anything shows: failing there, it just vanished."""
    import builtins
    import importlib.util
    import sys

    from farmbot import cli

    spec = importlib.util.spec_from_file_location(
        "farmbot_app", Path(__file__).resolve().parent.parent / "packaging" / "farmbot_app.py")
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    real = builtins.open

    def refuse(file, *args, **kwargs):
        if file == "farmbot.log":
            raise PermissionError(13, "Permission denied", file)
        return real(file, *args, **kwargs)

    monkeypatch.setattr(splash, "show", lambda: None)
    monkeypatch.setattr(cli, "main", lambda argv: 0)
    monkeypatch.setattr(sys, "argv", ["COCFARM.exe"])
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(builtins, "open", refuse)
    code = app.main()
    monkeypatch.undo()
    assert code == 0
