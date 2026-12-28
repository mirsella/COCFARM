"""Screen measurements for phones. These functions never request an input."""

from __future__ import annotations

from farmbot import result, text
from farmbot.geometry import Rect


def builder_score(screen, button, font, stages, stars, damage):
    """Read the white percentage above Return Home, even during star animation.

    The three animated result stars cannot distinguish 3 from 6. Keep the
    in-battle reading unless a complete stage makes the count unambiguous.
    """
    if button is None or font is None or not button.h:
        return stars, damage
    scale = button.h / 37
    box = Rect(
        button.x - round(105 * scale),
        button.y - round(343 * scale),
        round(210 * scale),
        round(62 * scale),
    )
    if box.x < 0 or box.y < 0 or box.x + box.w > screen.shape[1]:
        return stars, damage
    pieces = sorted(
        (
            (x, mask)
            for x, mask in text.pieces(screen, box)
            if 28 * scale < mask.shape[0] < 55 * scale
        ),
        key=lambda item: item[0],
    )
    if not 2 <= len(pieces) <= 4 or pieces[-1][1].shape[1] < 30 * scale:
        return stars, damage
    digits = ""
    for _, mask in pieces[:-1]:  # the % sign can be mistaken for an 8
        for part in result.split(mask):
            char, score = font.classify(part)
            if not char.isdigit() or score < 0.75:
                return stars, damage
            digits += char
    if not digits or len(digits) > 3:
        return stars, damage
    total = int(digits)
    if not max((stages - 1) * 100, damage or 0) <= total <= stages * 100:
        return stars, damage
    if total == stages * 100:
        return stages * 3, total
    base = (stages - 1) * 3
    if stars is not None and not base + (total % 100 >= 50) <= stars <= base + 2:
        stars = None
    return stars, total


def restore_inset(game, size):
    """Cache only insets measured at the very same resolution and UI scale."""
    value = size.get("inset")
    if (
        game.ui_scale
        and game.ui_scale == size.get("ui_scale")
        and isinstance(value, int)
        and 0 <= value <= 160
    ):
        return value
    return None


def align_bar(width, height, hero_x, step, reference_width, inset=0):
    """A centred, unmeasured bar must fit to the left of the map centre.
    The nominal 1.05x layout is too wide on 4:3 and small tablets."""
    usable = width / 2 - inset
    return min(
        1.05, (usable - step * 0.6) / (reference_width / 2 - hero_x), height / 720
    )
