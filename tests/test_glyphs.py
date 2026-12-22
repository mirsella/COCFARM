"""COCFARM's own icons: each draws, black in the light theme and white in
the dark one, wherever a Fluent icon would."""

import pytest


@pytest.fixture(scope="module")
def app():
    from farmbot.gui import create_app

    return create_app()


@pytest.mark.parametrize("theme_name, ink", [("LIGHT", 0), ("DARK", 255)])
def test_every_glyph_draws_in_its_themes_colour(app, theme_name, ink):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage, QPainter
    from qfluentwidgets import Theme

    from farmbot.glyphs import Glyph

    for glyph in Glyph:
        image = QImage(32, 32, QImage.Format_ARGB32_Premultiplied)
        image.fill(QColor(0, 0, 0, 0))
        painter = QPainter(image)
        glyph.render(painter, QRect(0, 0, 32, 32), getattr(Theme, theme_name))
        painter.end()
        drawn = [image.pixelColor(x, y) for x in range(32) for y in range(32)]
        solid = [c for c in drawn if c.alpha() > 200]
        assert len(solid) > 20, f"{glyph.name} drew next to nothing"
        # (the lines' soft edges blend in a little of what's under them)
        assert all(abs(v - ink) < 48 for c in solid for v in (c.red(), c.green(), c.blue())), glyph.name


def test_a_glyph_is_an_icon_like_fluents(app):
    from farmbot.glyphs import Glyph

    icon = Glyph.HAMMER.icon(color="#ff0000")
    assert not icon.isNull() and not icon.pixmap(16, 16).isNull()
