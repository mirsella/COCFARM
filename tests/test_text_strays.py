"""Loot numbers with something bright beside them, or a dark pixel in a digit.
Drawn with COCFARM's own digit pictures (templates/fonts/loot) at their places on the screen."""

from pathlib import Path

import numpy as np
import pytest

from farmbot.geometry import Rect
from farmbot.text import Font

FOLDER = Path(__file__).resolve().parent.parent / "templates" / "fonts" / "loot"
REGION = Rect(0, 0, 150, 34)
# A 2 as seen over a bright wall: one dark pixel closed in by its bend.
SPECKED_2 = """
.#########.
.#########.
.#########.
......####.
......#####
......#####
....######.
..#######..
.#######...
######.....
###.#......
######.....
##########.
##########.
.########..
"""


@pytest.fixture(scope="module")
def font():
    return Font.load(FOLDER)


def drawn(font_folder, number: str, swap: dict | None = None):
    """``number`` ("1 416 322") as the game draws it, and where it ends. ``swap``: other pictures for its digits."""
    from farmbot import imagefile

    screen = np.zeros((34, 150, 3), np.uint8)
    x = 7
    for i, char in enumerate(number):
        if char == " ":
            x += 7
            continue
        mask = (swap or {}).get(i)
        if mask is None:
            mask = imagefile.read(str(font_folder / f"{char}.png"))
            mask = mask if mask.ndim == 2 else mask[:, :, 0]
        h, w = mask.shape
        screen[10:10 + h, x:x + w][mask > 127] = (255, 255, 255)
        x += w + 2
    return screen, x


def test_the_number_alone_reads(font):
    assert font.read_number(drawn(FOLDER, "1 416 322")[0], REGION) == 1416322


def test_a_bright_rock_after_the_number_is_not_its_digits(font):
    screen, end = drawn(FOLDER, "1 416 322")
    # (further off than a thousands space)
    for row in range(14):
        screen[10 + row, end + 18 + row // 5:end + 36 - row // 5] = 255
    assert font.read_number(screen, REGION) == 1416322


def test_a_thin_sliver_after_the_number_is_not_a_digit(font):
    screen, end = drawn(FOLDER, "1 669 732")
    screen[12:23, end + 5:end + 7] = 255
    assert font.read_number(screen, REGION) == 1669732


def test_a_sliver_of_the_last_digits_keeps_the_number_unreadable(font):
    # "16 758 976" with all but the 9's edge covered isn't 16 758.
    screen, end = drawn(FOLDER, "16 758")
    screen[12:23, end + 6:end + 8] = 255
    assert font.read_number(screen, REGION) is None


def test_a_digit_lost_after_the_number_still_makes_it_unreadable(font):
    # "1 669 7": what follows is a digit of the number, so the two that are missing matter.
    assert font.read_number(drawn(FOLDER, "1 669 73")[0], REGION) is None
    assert font.read_number(drawn(FOLDER, "241 95")[0], REGION) is None


def test_a_dark_pixel_in_a_2_does_not_make_it_a_0(font):
    mask = np.array([[255 * (c == "#") for c in row] for row in SPECKED_2.split()], np.uint8)
    assert font.classify(mask)[0] == "0"  # (what it was read as: 1 224 163 as 1 024 163)
    assert font.read_number(drawn(FOLDER, "1 224 163", {2: mask})[0], REGION) == 1224163


@pytest.mark.parametrize("number", ["1 040 796", "888 888", "904 468", "2 030 122", "17 583"])
def test_real_holes_still_count(font, number):
    assert font.read_number(drawn(FOLDER, number)[0], REGION) == int(number.replace(" ", ""))
