"""Problems COCFARM's own log names for certain, and what fixes each: told
as they are under "What went wrong?", and given to the AI as fact (a small
model can't know what a line of this log means, and guessed).

Only what the code that writes the line knows: a cause that is only likely
says so. Newest log first in importance: the order below is the order told.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Known:
    said: str  # a regular expression, in a line of the log
    what: str
    fix: str


KNOWN = (
    Known(r"The Play Store isn't signed in",
          "The game needs an update, but Google Play isn't signed in on the emulator.",
          "Open Google Play in the emulator, sign in and update Clash of Clans. Then start the farm again."),
    Known(r"The game's update didn't finish in",
          "The game needs an update, and it didn't finish in time.",
          "Open Google Play in the emulator and let the update finish. Then start the farm again."),
    Known(r"is already playing (?:the account )?.*(?:closing the game here|this emulator opened it too)",
          "Two farms opened the same Clash of Clans account.",
          "Stop one of the two, or sign in to another account in its emulator."),
    Known(r"This device's display isn't the one COCFARM's pictures were made on",
          "The emulator's screen has another size than COCFARM expects, so buttons can be missed.",
          "In the emulator's own settings, set the resolution and DPI that line of the log names, and restart it."),
    Known(r"COCFARM needs Clash of Clans in English",
          "The emulator isn't in English. If the game isn't either, COCFARM can't find its buttons.",
          "In Clash of Clans, open Settings, Language and pick English."),
    Known(r"adb not found",
          "COCFARM couldn't find ADB, the tool it controls the emulator with.",
          "Check that the emulator picked for this farm is installed, and pick it again."),
    Known(r"adb timed out|adb failed \(|could not connect to \S+:\d+|Android wasn't ready after",
          "The emulator stopped answering COCFARM for a while.",
          "If the farm didn't carry on by itself, restart the emulator, then start the farm."),
    Known(r"Zooming out (?:didn't zoom|still moves the view|stopped working)",
          "The emulator didn't pass on COCFARM's zooming out, so bases may be seen only in part.",
          "Restart the emulator."),
    Known(r"The donate window is set to pay with gems",
          "Your donate window is set to pay with gems, so COCFARM doesn't donate.",
          "In the game's donate window, switch it back to elixir."),
    Known(r"Windows' text reading isn't working",
          "COCFARM couldn't read the names in the upgrade list, so nothing you picked by name was upgraded.",
          "Restart COCFARM. If it goes on, send a bug report with Copy the log."),
    Known(r"Leaving .+ alone for .+ hours: it failed",
          "One part of the farm failed several times, so COCFARM leaves it out for some hours. The rest goes on.",
          "Nothing now: it's tried again by itself. If it keeps failing, send a bug report with Copy the log."),
)
MOST = 4  # told at once


def find(report: str) -> list[Known]:
    """The known problems ``report``'s log shows."""
    return [k for k in KNOWN if re.search(k.said, report)][:MOST]


def told(found: list[Known]) -> str:
    """Them in words, for the player."""
    return "\n\n".join(f"{k.what}\n→ {k.fix}" for k in found)
