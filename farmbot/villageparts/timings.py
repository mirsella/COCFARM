"""The village chores' waits and timeouts, in seconds."""

from __future__ import annotations

# Waits, in seconds (timeouts: how long a button may take to show).
CHEST_POLL = 0.5  # between looks for a chest or the village back
CHEST_CONTINUE_WAIT = 1.5  # for Continue once a chest's taps are done
CHEST_SKIP_SETTLE = 1.5  # after Skip on a chest that didn't open with taps
CHEST_SKIP_CONTINUE = 10  # for Continue after that Skip
REWARD_POLL = 0.3  # between looks for the next reward
REWARD_PICK_SETTLE = 2.0  # s a reward popup may take to close after its card's tap
REWARD_LOOK = 0.3  # s between looks for it gone
REWARD_TAPS = 2  # taps on the card before leaving the popup for the next look
OBSTRUCTED_SETTLE = 1.0  # after the obstructed-layout window's Attack
RATE_DIALOG_SETTLE = 1  # after Never on Google Play's rating dialog
AD_CLOSE_SETTLE = 1.5  # after an ad's X
POPUP_SETTLE = 1.5  # after each popup button pressed
STAR_CHEST_POLL = 0.5  # between looks for the Star Bonus's chest
RELOAD_WAIT = 60  # s after Reload / Try Again for the game to come back (the village or a popup)
RELOAD_AFTER = 2.0  # s more once it's back: "Welcome Back Chief!" can come a moment after the village
SURRENDER_OK_TIMEOUT = 4
RETURN_HOME_TIMEOUT = 10
RETURN_HOME_SETTLE = 3  # after Return Home, for the village to load
COLLECT_SETTLE = 0.8  # after a tap on a collector's bubble
WALL_VIEW_POLL = 0.4  # between looks at the walls (and ~0.2 s for the screenshot)
COUNTERS_SETTLE = 1.5  # the resource counters run down to what's left
WALL_LIST_OPEN = 4  # for the Build list to open, to find walls
WALL_LIST_SETTLE = 1.2  # the Build list open, before reading it
WALL_BUTTONS_FADE = 0.6  # the buttons fade in
WALL_WINDOW_SETTLE = 1.5  # after the wall upgrade window opens
ANY_POLL = 0.5  # between looks, waiting for any of several buttons
WALL_BUTTON_TIMEOUT = 4  # for the Upgrade button under a tapped wall
UPGRADE_MORE_TIMEOUT = 3
ADD_WALL_TIMEOUT = 4  # for the Add Wall buttons after Upgrade More
ADD_WALL_SETTLE = 0.4  # the Add Wall buttons shown, before the first tap
ADD_WALL_TAP_GAP = 0.4  # after each +1 or +10
CONFIRM_POLL = 0.5  # between looks for the walls' confirm button
CLOSE_SETTLE = 0.8  # after each Close, before looking for another window
GRAVESTONE_FADE = 3  # gravestones fade out
CART_COLLECT_TIMEOUT = 3  # for the loot cart's Collect
CART_SETTLE = 1.5  # after collecting the loot cart
CASTLE_LOOK_GAP = 1  # between looks for the Clan Castle (a troop walking past can cover it)
TREASURY_TIMEOUT = 2  # for the Treasury button after a tap near the castle
TREASURY_OPEN = 4  # for the Treasury window
TREASURY_CONFIRM_TIMEOUT = 3  # for "Collect Resources?"
TREASURY_SETTLE = 1.5  # after its Okay
