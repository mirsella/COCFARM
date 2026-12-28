"""The built .exe's own check (packaging/farmbot_app.py --self-test) makes every tab, not only each page's first."""

import importlib.util
import shutil
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

ROOT = Path(__file__).parent.parent


@pytest.fixture
def exe(tmp_path, monkeypatch):
    """The exe's entry point, in a folder of its own with what ships beside it."""
    spec = importlib.util.spec_from_file_location("farmbot_app", ROOT / "packaging" / "farmbot_app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    shutil.copytree(ROOT / "templates", tmp_path / "templates")
    monkeypatch.chdir(tmp_path)
    return module


def test_the_whole_window_is_made(exe, capsys):
    assert exe.self_test() == 0
    assert "self-test ok" in capsys.readouterr().out


def test_a_tab_that_cant_be_made_fails_it(exe, monkeypatch):
    """One no page opens on: only its cover said so, in the player's window."""
    from farmbot.guiparts.pages import TabbedPage

    broken = []

    class Unbuilt(dict):
        """The tabs still to make, the first page's second one broken (made ahead or not: that hangs on the PC's speed)."""

        def __setitem__(self, key, build):
            if len(self) == 1 and not broken:
                broken.append(key)

                def build(body):
                    raise ZeroDivisionError
            super().__setitem__(key, build)

    init = TabbedPage.__init__

    def begun(page, *args, **kwargs):
        init(page, *args, **kwargs)
        page.unbuilt = Unbuilt(page.unbuilt)

    monkeypatch.setattr(TabbedPage, "__init__", begun)
    with pytest.raises((AssertionError, ZeroDivisionError)):
        exe.self_test()
    assert broken
