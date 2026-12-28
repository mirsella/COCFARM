"""The board and a challenge's window: opened, closed, scrolled, its tiles found."""

from __future__ import annotations

import cv2
import numpy as np

from farmbot.clangamesparts.memory import Tile
from farmbot.clangamesparts.timings import (BOARD_CLOSE_WAIT, BOARD_POLL, CLOSE_SETTLE, LOOK_POLL, OPEN_WAIT,
                                            POPUP_WAIT, SCROLL_WAIT, TILES_POP_IN, TRASH_OKAY_TIMEOUT, TRASHED_WAIT,
                                            UNFOLD_WAIT)
from farmbot.game import Game, T
from farmbot.geometry import Rect

SCROLL_FROM_MEDAL = (-55, -60)  # where the scroll starts off the lowest row's medal: on its tile's picture
SCROLL_BY = 380  # px up: past the board's end (it stops there), about two rows
SCROLL_BACK_INSIDE = 80  # px: the way back starts this far below where the way down ended

# A tile, from the medal after its points: where its picture is (to tap it,
# and to tell a unit's challenge from it) and where its points are.
TILE_FROM_MEDAL = (-55, -97)
# A Builder Base challenge's card has a dark teal frame (with stars), a home one a light blue one: the frame's
# sides, this far from the card's middle (px), told by their colour (HSV saturation and brightness).
FRAME_SIDE = (67, 74)
FRAME_TALL = 40  # px above and below the middle
BUILDER_FRAME = (190, 170)  # a builder card's frame: saturation at least this, brightness under this
ART_HALF = 72  # px: half the picture's box
POINTS_FROM_MEDAL = (-100, -17, 86, 34)  # x, y, w, h off the medal's middle
GREEN = 80  # least mean saturation of a Start that can be pressed (a greyed one is near 0)


def ready(game: Game) -> bool:
    """Whether every picture the Clan Games need is taught."""
    return all(game.has(n) for n in (T.CG_TITLE, T.CG_MEDAL, T.CG_START, T.CG_TRASH, T.CG_CLOSE))


def open_board(game: Game) -> bool:
    """Open the Clan Games board from the village: the event button (the
    event buttons unfolded first if they're folded), or the caravan's
    "Choose". True once it shows."""
    game.refresh()
    if game.find(T.CG_TITLE) is not None:
        return True
    button = game.find(T.CG_ICON) if game.has(T.CG_ICON) else None
    if button is None and game.has(T.CG_UNFOLD) and game.click(T.CG_UNFOLD):
        game.wait(UNFOLD_WAIT)
        game.refresh()
        button = game.find(T.CG_ICON)
    if button is None and game.has(T.CG_CHOOSE):
        button = game.find(T.CG_CHOOSE)
    if button is None:
        return False
    game.tap_match(button)
    game.screen = None
    if game.wait_for(T.CG_TITLE, timeout=OPEN_WAIT, interval=BOARD_POLL) is None:
        return False
    _scroll["page"] = 0  # it opens at its top
    game.wait(TILES_POP_IN)
    game.refresh()
    return True


def close_board(game: Game) -> None:
    """Closes the Clan Games board (a few tries)."""
    from farmbot import screens

    for _ in range(3):
        game.refresh()
        if game.find(T.CG_TITLE) is None and game.find(T.CG_TRASH_TITLE) is None:
            return
        if not game.click(T.CG_CLOSE):
            break
        game.wait(BOARD_CLOSE_WAIT)
    screens.settle(game)


def _title(game: Game):
    return game.find(T.CG_TITLE)


# The stopwatch's hand turns, and the going challenge's picture can reach over
# it (Gold Grab's sack): it scores 0.72 and up, a board without one 0.56 at most.
GOING_SURE = 0.68


def _clock(game: Game):
    """The stopwatch on the going challenge's tile, if one is going."""
    return game.find(T.CG_GOING, threshold=GOING_SURE) if game.has(T.CG_GOING) else None


def _red(image: np.ndarray) -> np.ndarray:
    return cv2.inRange(image, (0, 0, 155), (112, 112, 255))


def _expired_tile(screen: np.ndarray) -> Tile | None:
    """The red frame around a failed challenge and the red X over its picture.
    The picture is square; the progress bar adds about a third to its height."""
    red = _red(screen)
    _, _, stats, _ = cv2.connectedComponentsWithStats(red)
    for x, y, w, h, area in stats[1:]:
        if not (100 <= w <= 190 and 1.2 * w < h < 1.4 * w and 0.18 < area / (w * h) < 0.44):
            continue
        # Look for both sides of the frame and both strokes of the X.
        picture = cv2.resize(red[y:y + w, x:x + w], (16, 16), interpolation=cv2.INTER_AREA)
        if min(picture[2:-2, 0].mean(), picture[2:-2, -1].mean()) < 128:
            continue
        cross = picture[6:10, 6:10]
        if min(cross.diagonal().mean(), cross[:, ::-1].diagonal().mean()) < 100:
            continue
        middle = int(x + w // 2), int(y + w // 2)
        size = int(w) / (2 * FRAME_SIDE[1])
        return Tile(middle, None, _picture(screen, middle, size), size=size)
    return None


# Where the board is scrolled to, and the swipe that scrolled it (from the
# medals: they're only found on a board that opened at its top).
_scroll: dict = {"page": 0, "swipe": None}


def _show_page(game: Game, page: int) -> None:
    """Scroll the board to ``page`` (0 its top, 1 its end)."""
    swipe = _scroll["swipe"]
    if page == _scroll["page"] or swipe is None:
        return
    x, y1, y2 = swipe
    if page:
        game.swipe(x, y1, x, y2, 500)
    else:  # down, from inside the tiles (y2 is above them)
        game.swipe(x, y2 + SCROLL_BACK_INSIDE, x, y1 + SCROLL_BACK_INSIDE, 500)
    game.wait(SCROLL_WAIT, exact=True)
    game.screen = None
    game.refresh()
    _scroll["page"] = page


def _drawn(game: Game, match) -> float:
    """How big the board's tiles are drawn, against the pictures' (a phone's
    are smaller than its windows): from a picture on them, as found."""
    pictures = dict(game.vision.library.get(match.name.split("@")[0]))
    image = pictures.get(match.name)
    if image is None:
        return 1.0
    size = (match.w / image.shape[1] + match.h / image.shape[0]) / 2
    return size if abs(size - 1.0) > 0.04 else 1.0  # (a pixel or two is the rounding)


def _off(at: tuple[int, int], by: tuple[int, int], size: float) -> tuple[int, int]:
    return at[0] + round(by[0] * size), at[1] + round(by[1] * size)


def _picture(screen: np.ndarray, middle: tuple[int, int], size: float) -> np.ndarray:
    """A tile's picture, at the size the pictures were taken at."""
    cx, cy = middle
    half = round(ART_HALF * size)
    art = screen[max(0, cy - half):cy + half, max(0, cx - half):cx + half]
    if size == 1.0 or not art.size:
        return art.copy()
    return cv2.resize(art, None, fx=1 / size, fy=1 / size, interpolation=cv2.INTER_LINEAR)


def read_tiles(game: Game, page: int = 0) -> list[Tile]:
    """The challenges in view that can be started (in colour: with one
    going, or just after one was trashed, they're grey), with their points."""
    screen = game.screen if game.screen is not None else game.refresh()
    font = game.vision.font(T.LOOT_FONT)
    tiles = []
    for medal in sorted(game.find_all(T.CG_MEDAL), key=lambda m: (round(m.y / 40), m.x)):
        x, y = medal.point
        bx, by, bw, bh = POINTS_FROM_MEDAL
        points = font.read_number(screen, Rect(x + bx, y + by, bw, bh))
        size = _drawn(game, medal)
        middle = _off(medal.point, TILE_FROM_MEDAL, size)
        tiles.append(Tile(middle, points, _picture(screen, middle, size), page=page,
                          builder=is_builder_card(screen, middle, size), size=size))
    return tiles


def is_builder_card(screen: np.ndarray, middle: tuple[int, int], size: float = 1.0) -> bool:
    """The card around ``middle`` is a Builder Base challenge's: its frame's
    sides are dark teal (a home card's are light blue; a grey card, on a
    board with one going, is neither)."""
    cx, cy = middle
    near, far = (round(side * size) for side in FRAME_SIDE)
    top, bottom = max(0, cy - FRAME_TALL), cy + FRAME_TALL
    sides = [screen[top:bottom, max(0, cx - far):max(0, cx - near)], screen[top:bottom, cx + near:cx + far]]
    sides = [side for side in sides if side.size]
    if not sides:
        return False
    hsv = cv2.cvtColor(np.vstack([side.reshape(-1, 1, 3) for side in sides]), cv2.COLOR_BGR2HSV).reshape(-1, 3)
    saturation, brightness = float(hsv[:, 1].mean()), float(hsv[:, 2].mean())
    return saturation >= BUILDER_FRAME[0] and brightness < BUILDER_FRAME[1]


BUTTON_SURE = 0.72


EMPTY_FROM_CLOSE = (-61, 70)  # off the board's X: beside the tabs, over the tiles, where no window reaches


TAB_SURE = 0.7  # the Challenges tab (0.8 on a phone, whose letters are drawn a little differently)


def _popup_button(game: Game):
    for name in (T.CG_START, T.CG_TRASH):
        found = game.find(name, threshold=BUTTON_SURE)
        if found is not None:
            return found
    return None


def _close_popup(game: Game) -> None:
    """Close the challenge's window, if one is open: a tap on the board's
    empty corner, then on the Challenges tab (already open; a phone's game
    doesn't close it there)."""
    game.refresh()
    if _popup_button(game) is None:
        return
    close = game.find(T.CG_CLOSE)
    empty = _off(close.point, EMPTY_FROM_CLOSE, 1.0) if close is not None else None
    tab = game.find(T.CG_CHALLENGES_TAB, threshold=TAB_SURE) if game.has(T.CG_CHALLENGES_TAB) else None
    for at in (empty, tab.point if tab is not None else None):
        if at is None:
            continue
        game.tap(*at)
        for _ in range(6):
            game.wait(LOOK_POLL, exact=True)
            game.refresh()
            if _popup_button(game) is None:
                game.wait(CLOSE_SETTLE, exact=True)  # a tap while it fades is lost
                return


def _green(screen: np.ndarray, match) -> bool:
    part = screen[max(0, match.y - match.h // 2):match.y + match.h // 2, max(0, match.x - match.w // 2):match.x + match.w // 2]
    return part.size > 0 and float(cv2.cvtColor(part, cv2.COLOR_BGR2HSV)[..., 1].mean()) >= GREEN


def trash(game: Game) -> bool:
    """Trash the challenge whose window is open: Trash, then Okay."""
    if not game.click(T.CG_TRASH):
        return False
    if game.wait_for(T.CG_TRASH_TITLE, timeout=POPUP_WAIT, interval=LOOK_POLL) is None:
        return False
    if not game.click_when_visible(T.OKAY, timeout=TRASH_OKAY_TIMEOUT):
        return False
    game.wait(TRASHED_WAIT)
    game.refresh()
    return game.find(T.CG_TRASH_TITLE) is None
