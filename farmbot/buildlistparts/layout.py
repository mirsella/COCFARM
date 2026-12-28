"""Where things are in the Build list, in each village, and a row of it."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from farmbot.game import T

# The list hangs on the screen's right edge, so on wider screens it's
# measured from there: x from the right edge, y from the bottom.
LIST_SWIPE_X = 247
LIST_SWIPE_FROM_BOTTOM = 220  # where a swipe starts
LIST_SWIPE_TO_Y = 250  # where a long swipe ends
LIST_STEP = 150  # a short swipe: under two rows
LIST_TOP = 70  # the list's rows start under its title...
LIST_BOTTOM_FROM_BOTTOM = 110  # ...and end above its tabs
LIST_PAGE = 400  # a swipe in a sorted list: under the list's height, so no row is skipped
SLOW_SWIPE_MS = 900
LIST_PANEL_W = 360  # the list's panel, from the screen's right edge
# While the list is open it pushes the resource bar this many "Wall x"
# heights to the left (487 px at 860 x 672).
HUD_SHIFT = 23.2
HUD_SHIFT_PX = 487  # the same, for when no "Wall x" is on show to measure by

# The tabs along the list's bottom, x from the screen's right edge.
TABS = {"buildings": 433, "army": 309, "equipment": 187, "pets": 65}
TAB_FROM_BOTTOM = 58
RESOURCE_FILTER = {"gold": T.FILTER_GOLD, "elixir": T.FILTER_ELIXIR, "dark": T.FILTER_DARK}

COST_ICONS = {"gold": T.COST_GOLD, "elixir": T.COST_ELIXIR, "dark": T.COST_DARK}
ICON_COLUMN = 90  # the cost icons sit this far from the screen's right edge, at most
# A price icon is found from this likeness (the Town Hall row's, under its green tag: 0.85; anything else
# in that column: 0.71 at most)
COST_THRESHOLD = 0.78
# A row's price, in icon heights left of its icon.
PRICE_LEFT, PRICE_WIDTH = 8.0, 7.4
ROW_TAP_FROM_RIGHT = 280  # where a row is tapped: on its name, clear of the price
ROW_TAP_ABOVE = 0.6  # ...this many icon heights above the price line
WALL_ROW_BAND = (-50, 0)  # a "Wall x" (or "Town Hall") text this far above a price is its row


@dataclass(frozen=True)
class BuildList:
    """What differs between the villages' lists."""

    tabs: dict[str, int]  # x from the screen's right edge
    tab_from_bottom: int
    resource_filter: dict[str, str]  # resource -> filter menu button
    cost_icons: dict[str, str]  # resource -> a row's price icon
    builder_base: bool = False
    # The rows the bot leaves alone, by the words on them: walls (upgraded
    # on their own, see village.py), and the Town Hall when it's left to the
    # player (see ``leaving_town_hall``).
    allow_placement: bool = True
    left_out: tuple[str, ...] = (T.WALL_SUGGESTION,)

    @property
    def resources(self) -> tuple[str, ...]:
        """The resources the list's prices are in."""
        return tuple(self.cost_icons)


HOME = BuildList(TABS, TAB_FROM_BOTTOM, RESOURCE_FILTER, COST_ICONS)


def leaving_town_hall(lst: BuildList) -> BuildList:
    """``lst``, with the Town Hall's row left alone too."""
    return replace(lst, left_out=(*lst.left_out, T.TOWN_HALL_ROW))


# The builder base's tabs are tapped higher: low down, a tap can miss them.
BUILDER = BuildList({"buildings": 371, "army": 124}, 75, {"gold": T.BB_FILTER_GOLD, "elixir": T.BB_FILTER_ELIXIR},
                    {"gold": T.BB_COST_GOLD, "elixir": T.BB_COST_ELIXIR}, builder_base=True)


@dataclass(frozen=True)
class Row:
    kind: str  # "gold", "elixir" or "dark"
    price: int
    x: int  # the cost icon's middle
    y: int
    h: int  # the cost icon's height
    # Its name line as a small black and white picture (see row_look): tells
    # apart rows of one price. Left out of comparing rows (and of hashing).
    look: tuple = field(default=(), compare=False, repr=False)
