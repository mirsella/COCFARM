"""The Clan Games' waits and timeouts, in seconds."""

from __future__ import annotations

TRASH_WAIT = 10 * 60 + 30  # s: no challenge can start for 10 minutes after one is trashed
LOOK_EVERY = 60 * 60  # s between looks at the board while a challenge goes (the caravan's "Choose" says sooner)
LOOK_AGAIN = 30 * 60  # s: the board couldn't be read, or nothing on it could be done
OPEN_WAIT = 5.0  # s for the board to open
POPUP_WAIT = 3.0  # s for a challenge's window (Start or Trash) to show
SCROLL_WAIT = 1.2  # s for the board to stop scrolling
CLOSE_SETTLE = 0.6  # s after a challenge's window closes before the board takes taps again

# Timings, in seconds (more beside what they're for, above).
UNFOLD_WAIT = 0.8  # after unfolding the event buttons
BOARD_POLL = 0.4  # between looks while the board opens
TILES_POP_IN = 0.6  # the board's tiles pop in
BOARD_CLOSE_WAIT = 0.8  # after closing the board
LOOK_POLL = 0.3  # between quick looks (a note, a window, a tile's popup)
TRASH_OKAY_TIMEOUT = 2  # for Trash's Okay
TRASHED_WAIT = 0.8  # after trashing a challenge
REWARD_TAP_WAIT = 1.0  # after tapping the rewards tab or a reward
UNSURE_WAIT = 2 * 60  # s to another look at a board that shows neither one going nor any to start
