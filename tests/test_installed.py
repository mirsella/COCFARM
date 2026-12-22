"""COCFARM in the Start menu and Installed apps, and uninstalling it."""

import threading
from pathlib import Path

from farmbot import installed


def _ensure(exe, tmp_path, ok=True, version="1.0.0"):
    calls = []

    def shortcut(exe, link):
        calls.append(("shortcut", exe, link))
        return ok

    def listing(exe):
        calls.append(("listing", exe))
        return True

    added = installed.ensure(exe, tmp_path / "Programs", tmp_path / "update.json",
                             shortcut=shortcut, listing=listing, version=version)
    for t in threading.enumerate():
        if t.name == "installed":
            t.join(5)
    return added, calls


def test_a_shortcut_and_an_installed_apps_entry_for_the_exe(tmp_path):
    exe = tmp_path / "COCFARM" / "COCFARM.exe"
    added, calls = _ensure(exe, tmp_path)
    assert added
    assert calls == [("shortcut", exe.resolve(), tmp_path / "Programs" / "COCFARM.lnk"), ("listing", exe.resolve())]


def test_done_only_once(tmp_path):
    exe = tmp_path / "COCFARM" / "COCFARM.exe"
    _ensure(exe, tmp_path)
    assert _ensure(exe, tmp_path) == (False, [])


def test_done_again_when_the_folder_moved_or_cocfarm_updated(tmp_path):
    _ensure(tmp_path / "COCFARM" / "COCFARM.exe", tmp_path)
    assert _ensure(tmp_path / "Moved" / "COCFARM.exe", tmp_path)[0]
    assert _ensure(tmp_path / "Moved" / "COCFARM.exe", tmp_path, version="1.0.1")[0]  # Installed apps shows the version


def test_tried_again_next_time_if_it_failed(tmp_path):
    exe = tmp_path / "COCFARM" / "COCFARM.exe"
    _ensure(exe, tmp_path, ok=False)
    assert _ensure(exe, tmp_path)[0]


def test_the_entry_uninstalls_through_the_exe():
    exe = Path(r"C:\Games\COCFARM\COCFARM.exe")
    entry = installed.entry(exe, "1.2.3")
    assert entry["DisplayName"] == "COCFARM" and entry["DisplayVersion"] == "1.2.3"
    assert entry["UninstallString"] == f'"{exe}" uninstall'
    assert entry["InstallLocation"] == r"C:\Games\COCFARM"


def test_uninstall_removes_only_a_cocfarm_folder(tmp_path, monkeypatch):
    app = tmp_path / "COCFARM"
    app.mkdir()
    (app / "COCFARM.exe").write_bytes(b"")
    monkeypatch.setattr(installed.tempfile, "gettempdir", lambda: str(tmp_path))
    launched = []
    assert installed.uninstall(app / "COCFARM.exe", launch=launched.append) == 0
    command = launched[0]
    assert command[command.index("-App") + 1] == str(app.resolve())
    assert (tmp_path / "cocfarm-uninstall.ps1").is_file()  # outside the folder it deletes

    assert not installed.safe_to_remove(Path.home())  # COCFARM.exe put straight in a folder of yours
    assert not installed.safe_to_remove(tmp_path)  # no COCFARM.exe
    assert installed.uninstall(Path.home() / "COCFARM.exe", launch=launched.append) == 1


def test_from_source_nothing():
    assert installed.ensure() is False  # tests run from source, not the built exe
    assert installed.uninstall() == 1
