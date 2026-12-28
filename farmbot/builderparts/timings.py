"""The builder base's waits and timeouts, in seconds."""

from __future__ import annotations

# Timings, in seconds.
DRAG_SETTLE = 1  # after dragging the map, for the view to come to rest
SHORT_DRAG_SETTLE = 0.8  # after a short drag
GLIDE_SETTLE = 0.5  # a view still gliding from a drag: looked at again
POLL = 0.5  # between looks while waiting for a screen
WINDOW_TIMEOUT = 4  # for a window (the cart's, the Clock Tower's, the Build list) to open
WINDOW_CLOSE_WAIT = 0.6  # after closing a window over the builder base
COLLECT_TAP_WAIT = 1.0  # after tapping a bubble
CART_FLY_WAIT = 3.0  # the elixir flies to the storage over the window's X
CART_CLOSE_WAIT = 1.0  # after closing the cart's window
BOOST_CONFIRM_WAIT = 2.0  # after confirming the Clock Tower's free boost
COUNTERS_SETTLE = 1.5  # the resource counters run down to what's left
BUILD_LIST_WAIT = 1.2  # the Build list scrolls into place
BUTTONS_FADE_IN = 0.6  # a selected wall's buttons fade in
PICKER_TIMEOUT = 3  # for the hero picker to open
HERO_TAP_WAIT = 0.8  # after tapping in the hero picker
SAIL_TIMEOUT = 20  # for the boat ride to the builder base
FIND_NOW_TIMEOUT = 6  # for Find Now to show
SEARCH_POLL = 1.0  # between looks while the opponent is searched for
BATTLE_BUTTON_TIMEOUT = 10  # for Battle to show again after a cancelled search
PLACE_WAIT = 0.6  # after dropping the first unit (part of the troop delay)
STAGE_POLL = 0.5  # after a batch of troops, before the bar is read again
SURRENDER_WAIT = 0.6  # after End Battle, for Surrender's question
SURRENDER_TIMEOUT = 3  # for Surrender's Okay
RESULT_TIMEOUT = 15  # for the result screen (or the village after it)
SETTLE_POLL = 0.4  # between looks while the village loads after a battle
BATTLE_POLL = 0.5  # between looks while a battle plays
RESULT_GRACE = 90  # seconds past the battle's own time for its result to show
RESULT_POLL = 2  # between looks for the result
