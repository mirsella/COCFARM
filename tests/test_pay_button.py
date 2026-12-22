"""The builder base's upgrade window: its price button, not a stat bar."""

import cv2
import numpy as np

from farmbot.tasks import build_list as b


class _Game:
    def __init__(self, screen):
        self.screen = screen


def _hsv_fill(img, x, y, w, h, hsv):
    colour = cv2.cvtColor(np.uint8([[hsv]]), cv2.COLOR_HSV2BGR)[0, 0]
    img[y:y + h, x:x + w] = colour


def test_a_full_green_stat_bar_bigger_than_the_button_isnt_taken_for_it():
    screen = np.full((920, 1177, 3), 230, np.uint8)
    _hsv_fill(screen, 577, 287, 472, 28, (42, 200, 220))  # a stat bar filled green: 13,216 px
    _hsv_fill(screen, 472, 700, 242, 86, (42, 200, 220))  # the price button...
    screen[710:775, 480:595] = 255  # ...its white digits: ~12,000 px of green left, less than the bar
    _hsv_fill(screen, 620, 720, 40, 40, (25, 220, 230))  # ...and a gold coin
    _hsv_fill(screen, 577, 230, 472, 28, (42, 200, 220))
    _hsv_fill(screen, 577, 340, 472, 28, (42, 200, 220))
    got = b.pay_button(_Game(screen), "gold")
    assert got is not None and abs(got[1] - 743) <= 10
    assert b.pay_button(_Game(screen), "elixir") is None


def test_bars_alone_are_no_button():
    screen = np.full((920, 1177, 3), 230, np.uint8)
    _hsv_fill(screen, 577, 287, 472, 28, (42, 200, 220))
    _hsv_fill(screen, 700, 290, 30, 20, (25, 220, 230))  # yellow in a bar: still not a button
    assert b.pay_button(_Game(screen), "gold") is None


def test_rows_are_read_once_the_list_stops_gliding():
    """A slow swipe coasts on: rows read mid-glide get tapped where another
    row (a wall) has slid in. settle_list looks until two looks agree."""
    rng = np.random.default_rng(0)
    page = rng.integers(0, 255, (2000, 1177, 3), dtype=np.uint8)
    offsets = iter([0, 40, 70, 85, 85, 85])  # still gliding, then stopped

    class Glide:
        screen = None
        waited = 0.0

        def wait(self, s, exact=False):
            self.waited += s

        def refresh(self):
            off = next(offsets)
            self.screen = page[off:off + 920].copy()
            self.offset = off
            return self.screen

    g = Glide()
    b.settle_list(g)
    assert g.offset == 85 and b.list_still(page[85:85 + 920], g.screen)


def _named_row(screen, y, text):
    """A list row's name in white over the price at ``y`` (icon 23 tall)."""
    cv2.putText(screen, text, (1177 - 20 * 23 + 4, y - 18), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)


def test_rows_of_one_price_are_told_apart_by_their_names():
    """A row that wouldn't upgrade is passed over by what it is, not just
    its price: another building of that price is still tried."""
    screen = np.full((920, 1177, 3), (40, 60, 90), np.uint8)
    _named_row(screen, 300, "Elixir Collector")
    _named_row(screen, 400, "Double Cannon")
    _named_row(screen, 503, "Elixir Collector")  # the first, scrolled a little
    first = b.Row("gold", 300_000, 1151, 300, 23, b.row_look(screen, 300, 23))
    other = b.Row("gold", 300_000, 1151, 400, 23, b.row_look(screen, 400, 23))
    again = b.Row("gold", 300_000, 1151, 503, 23, b.row_look(screen, 503, 23))
    skip = {b.skip_key(first)}
    assert b.passed_over(again, skip) and not b.passed_over(other, skip)
    assert not b.passed_over(b.Row("gold", 200_000, 1151, 300, 23, first.look), skip)
    assert b.passed_over(b.Row("gold", 300_000, 1151, 300, 23), skip)  # name not known: as good as
    assert first == b.Row("gold", 300_000, 1151, 300, 23)  # the look isn't part of a row's identity in a dict


def _sorted_list(monkeypatch, prices, page_rows=4, real=10**12):
    """A Cost Max list of gold ``prices``, ``page_rows`` on show; a swipe
    moves it ``page_rows - 1`` rows (LIST_PAGE is under the list's height)."""
    state = {"top": 0, "swipes": 0, "back": 0, "settles": 0}
    step = page_rows - 1

    class G:
        size = (1177, 920)
        screen = None

        def refresh(self):
            self.screen = state["top"]
            return self.screen

        def wait(self, s, exact=False):
            pass

        def swipe(self, x1, y1, x2, y2, duration_ms=0):
            state["swipes"] += 1
            if y2 < y1:
                state["top"] = min(state["top"] + step, max(len(prices) - page_rows, 0))
            else:
                state["back"] += 1
                state["top"] = max(state["top"] - step, 0)

    def on_show(game, kinds, lst):
        top = state["top"]
        return [b.Row("gold", p, 1151, 200 + 80 * i, 23) for i, p in enumerate(prices[top:top + page_rows])]

    def priced(game, kinds, lst):  # a price over ``real`` is red: not read
        return [(r, r if r.price <= real else None) for r in on_show(game, kinds, lst)]

    monkeypatch.setattr(b, "rows", lambda g, k, l=None: [r for _, r in priced(g, k, l) if r is not None])
    monkeypatch.setattr(b, "priced", priced)
    monkeypatch.setattr(b, "price_affordable", lambda screen, m: m.price <= real)
    monkeypatch.setattr(b, "list_ends_here", lambda g: state["top"] + page_rows >= len(prices))
    monkeypatch.setattr(b, "settle_list", lambda g: state.__setitem__("settles", state["settles"] + 1) or g.refresh())
    monkeypatch.setattr(b, "list_still", lambda before, after: before == after)
    return G(), state


def test_pages_far_dearer_than_the_budget_are_swiped_past(monkeypatch):
    prices = [9_000_000 - 100_000 * i for i in range(40)] + [50_000, 40_000, 30_000]
    game, state = _sorted_list(monkeypatch, prices)
    got = b.first_affordable(game, {"gold": 60_000})
    assert got.price == 50_000
    assert state["settles"] <= 8  # waits for the list to stop, and reads of it (a page at a time: 14)


def test_a_swipe_too_far_is_undone_so_the_dearest_affordable_row_is_taken(monkeypatch):
    # The budget covers the row right after the first page: two swipes in a
    # row pass it, so the list is backed up.
    prices = [2000, 1900, 1800, 1700, 250, 240, 230, 220, 210, 200, 190, 180, 170, 160]
    game, state = _sorted_list(monkeypatch, prices)
    got = b.first_affordable(game, {"gold": 250})
    assert got.price == 250 and state["back"] >= 1


def test_mixed_resources_are_never_swiped_past(monkeypatch):
    prices = [9_000_000 - 100_000 * i for i in range(20)] + [50_000]
    game, state = _sorted_list(monkeypatch, prices)
    b.first_affordable(game, {"gold": 60_000, "elixir": 60_000})
    assert state["back"] == 0


def _min_list(monkeypatch, prices, real, page_rows=4):
    """A Cost Min list of gold ``prices`` (cheapest first); a price over
    ``real`` (what there is) is drawn red: its row isn't read."""
    state = {"top": 0, "swipes": 0}
    step = page_rows - 1

    class G:
        size = (1177, 920)
        screen = None

        def refresh(self):
            self.screen = state["top"]
            return self.screen

        def wait(self, s, exact=False):
            pass

        def swipe(self, x1, y1, x2, y2, duration_ms=0):
            state["swipes"] += 1
            if y2 < y1:
                state["top"] = min(state["top"] + step, max(len(prices) - page_rows, 0))
            else:
                state["top"] = max(state["top"] - step, 0)

    class Icon:
        def __init__(self, y, price):
            self.y, self.price = y, price

    def priced(game, kinds, lst):
        top = state["top"]
        return [(Icon(200 + 80 * i, p), b.Row("gold", p, 1151, 200 + 80 * i, 23) if p <= real else None)
                for i, p in enumerate(prices[top:top + page_rows])]

    monkeypatch.setattr(b, "priced", priced)
    monkeypatch.setattr(b, "price_affordable", lambda screen, m: m.price <= real)
    monkeypatch.setattr(b, "list_ends_here", lambda g: state["top"] + page_rows >= len(prices))
    monkeypatch.setattr(b, "settle_list", lambda g: g.refresh())
    monkeypatch.setattr(b, "list_still", lambda before, after: before == after)
    return G(), state


def test_cost_min_finds_the_dearest_row_the_budget_covers(monkeypatch):
    prices = [1_000, 2_000, 5_000, 8_000, 10_000, 40_000, 90_000] + [500_000 + i for i in range(30)]
    game, state = _min_list(monkeypatch, prices, real=100_000)
    assert b.dearest_affordable(game, "gold", 100_000).price == 90_000
    assert state["swipes"] <= 3  # (sorted Cost Max: 10 pages of red rows first)


def test_cost_min_stops_at_the_budget_not_just_at_red(monkeypatch):
    prices = [1_000, 2_000, 5_000, 8_000, 10_000, 40_000, 90_000, 200_000]
    game, _ = _min_list(monkeypatch, prices, real=1_000_000)
    assert b.dearest_affordable(game, "gold", 50_000).price == 40_000


def test_cost_min_passes_over_a_row_that_wouldnt_upgrade(monkeypatch):
    prices = [1_000, 2_000, 5_000, 8_000, 10_000, 40_000, 90_000, 900_000]
    game, _ = _min_list(monkeypatch, prices, real=100_000)
    skip = {("gold", 90_000, ())}
    assert b.dearest_affordable(game, "gold", 100_000, skip=skip).price == 40_000


def test_cost_min_backs_up_when_left_past_what_is_left(monkeypatch):
    prices = [1_000, 2_000, 5_000, 8_000, 10_000, 40_000, 90_000, 900_000, 950_000, 990_000]
    game, state = _min_list(monkeypatch, prices, real=100_000)
    state["top"] = 6  # left down here by the last upgrade
    assert b.dearest_affordable(game, "gold", 20_000).price == 10_000


def test_none_when_even_the_cheapest_is_too_dear(monkeypatch):
    game, _ = _min_list(monkeypatch, [50_000, 60_000], real=10_000)
    assert b.dearest_affordable(game, "gold", 10_000) is None


def test_cost_min_looks_above_when_the_rows_below_were_passed_over(monkeypatch):
    # Left part way down by the row tried before: what's on show and down to
    # the boundary were all passed over; the dearest cheaper row is above.
    prices = [1_000, 20_000, 30_000, 40_000, 80_000, 100_000, 120_000, 150_000, 200_000]
    game, state = _min_list(monkeypatch, prices, real=1_000_000)
    state["top"] = 3
    skip = {("gold", p, ()) for p in (40_000, 80_000, 100_000)}
    assert b.dearest_affordable(game, "gold", 100_000, skip=skip).price == 30_000


def test_cost_min_none_when_every_affordable_row_was_passed_over(monkeypatch):
    prices = [40_000, 80_000, 100_000, 120_000, 150_000]
    game, state = _min_list(monkeypatch, prices, real=1_000_000)
    state["top"] = 1
    skip = {("gold", p, ()) for p in (40_000, 80_000, 100_000)}
    assert b.dearest_affordable(game, "gold", 100_000, skip=skip) is None


def test_a_red_row_on_top_stops_the_backing_up(monkeypatch):
    # Less really there than the budget's whole: the rows above are red, not
    # read. Backing up stops at them, not at the list's top (where a swipe
    # that can't move the list is taken for a tap on a row).
    prices = [9_000_000 - 100_000 * i for i in range(12)] + [150_000, 120_000, 100_000, 90_000, 80_000]
    game, state = _sorted_list(monkeypatch, prices, real=130_000)
    got = b.first_affordable(game, {"gold": 100_000})
    assert got.price == 100_000
    assert state["back"] <= 1


def test_a_row_under_the_lists_title_is_brought_down_before_it_is_tapped(monkeypatch):
    state = {"down": False}

    class G:
        size = (1177, 920)

        def swipe(self, x1, y1, x2, y2, duration_ms=0):
            state["down"] = y2 > y1

    monkeypatch.setattr(b, "settle_list", lambda g: None)
    monkeypatch.setattr(b, "rows", lambda g, k, l=None: [b.Row("gold", 40_000, 1151, 82 + (200 if state["down"] else 0), 23)])
    row = b.Row("gold", 40_000, 1151, 82, 23)
    got = b._clear_of_top(G(), row, "gold", b.BUILDER, 930, 700)
    assert state["down"] and got.y == 282
    low = b.Row("gold", 40_000, 1151, 300, 23)
    assert b._clear_of_top(G(), low, "gold", b.BUILDER, 930, 700) is low
