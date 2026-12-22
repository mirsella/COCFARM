"""The picture catalogue and the GUI's Pictures page."""

import os

import cv2
import numpy as np
import pytest

from farmbot import catalog
from farmbot.game import T
from farmbot.geometry import Rect
from farmbot.vision import TemplateLibrary

from conftest import fixture

TEMPLATES = os.path.join(os.path.dirname(__file__), "..", "templates")


def test_every_template_name_is_catalogued():
    names = {v for k, v in vars(T).items() if k.isupper() and k != "LOOT_FONT"}
    assert names <= set(catalog.BY_NAME)


def test_shipped_pictures_and_what_is_still_needed():
    library = TemplateLibrary(TEMPLATES)
    assert catalog.missing(library, required_only=True) == []  # the bot can farm as shipped
    assert catalog.slow_exit(library) == (not library.has(T.RETURN_HOME) or not library.has(T.SURRENDER_OK))


def test_lookalike_score_flags_repeated_buttons():
    screen = fixture("battle_menu.webp")
    # The two "Find a Match" buttons look alike; a crop of one finds the other.
    one = TemplateLibrary(TEMPLATES).get(T.FIND_MATCH)[0][1]
    assert catalog.lookalike_score(screen, one) > 0.85
    # "Next" appears once on the scouting screen.
    scout = fixture("scout.webp")
    nxt = TemplateLibrary(TEMPLATES).get(T.NEXT)[0][1]
    assert catalog.lookalike_score(scout, nxt) < 0.7


def test_save_crop_adds_named_variants(tmp_path):
    crop = np.full((20, 30, 3), 128, np.uint8)
    single = catalog.save_crop(tmp_path, catalog.BY_NAME[T.SURRENDER_OK], crop)
    variant = catalog.save_crop(tmp_path, catalog.BY_NAME[T.BATTLE], crop, "dark")
    assert single == tmp_path / "buttons/okay.png"
    assert variant == tmp_path / "buttons/battle/dark.png"
    library = TemplateLibrary(tmp_path)
    assert library.has(T.SURRENDER_OK) and library.has(T.BATTLE)


def test_library_reloads_a_replaced_picture(tmp_path):
    path = tmp_path / "buttons/x.png"
    path.parent.mkdir()
    cv2.imwrite(str(path), np.zeros((5, 5, 3), np.uint8))
    library = TemplateLibrary(tmp_path)
    assert library.get("buttons/x")[0][1].max() == 0
    cv2.imwrite(str(path), np.full((5, 5, 3), 255, np.uint8))
    os.utime(path, (1, 1))  # a different time stamp, whatever the clock resolution
    assert library.get("buttons/x")[0][1].min() == 255


def test_pictures_page_saves_a_crop(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("qfluentwidgets")
    from farmbot.config import Config, save_config
    from farmbot.gui import FarmbotWindow, create_app

    app = create_app()
    cfg = Config()
    cfg.bot.templates = str(tmp_path / "templates")
    save_config(cfg, tmp_path / "farmbot.toml")
    window = FarmbotWindow(str(tmp_path / "farmbot.toml"))
    try:
        window.show_page("Advanced", "pictures")
        # Nothing is in place, so the first required picture is selected.
        assert window.selected_picture().name == T.BATTLE
        window.canvas.resize(1000, 460)
        window._show_screen(fixture("home.webp"))
        assert not window.save_picture_button.isEnabled()
        window.variant_name.setText("battle")  # Battle is a folder of variants: each needs a name
        window.canvas.select(Rect(60, 780, 150, 60))
        app.processEvents()
        assert window.save_picture_button.isEnabled()
        assert "Box 150×60" in window.crop_info.text()
        window._save_picture()
        assert (tmp_path / "templates/buttons/battle/battle.png").exists()
        assert window.picture_list.item(0).text().startswith("✓")
        window._show_screen("no device")
        assert "no device" in window.crop_info.text()
    finally:
        window.close()
