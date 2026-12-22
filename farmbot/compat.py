"""After a game update: does COCFARM still see the game as it did?

Supercell changes the game's look now and then. When it does, a button's
picture can stop matching, or the resource bars stop reading, and the bot
only finds out mid-run, often in a battle. So the game's version is kept
for each farm (``game_version.json`` beside its settings), and the first
home screen after a new version is looked over: the Battle button found,
the resources read. What isn't is said in the log and, with "When a round
fails" on, in an alert, with what to do about it.

Only looks: nothing here taps anything.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from farmbot.config import RegionsConfig
    from farmbot.game import Game

log = logging.getLogger(__name__)

FILE = "game_version.json"


def changed(folder: Path, version: str | None) -> str | None:
    """The version this farm last played, if ``version`` is a different
    one; None when it's the same, or none was kept before (the first run:
    nothing to compare with; ``version`` kept from now on), or the version
    isn't known. A different one isn't kept here: ``keep`` it once the
    home screen has had its look, so a stop before that looks again."""
    if not version:
        return None
    try:
        before = json.loads((Path(folder) / FILE).read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        before = None
    if before == version:
        return None
    if not before:
        keep(folder, version)
    return before or None


def keep(folder: Path, version: str) -> None:
    """Remembers ``version`` as the game's version in ``folder``. A file that
    can't be written is only logged."""
    path = Path(folder) / FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": version}), encoding="utf-8")
    except OSError as exc:
        log.info("Couldn't keep the game's version in %s: %s", path, exc)


def check_home(game: Game, regions: RegionsConfig) -> list[str]:
    """What the bot can't see on the home screen as it should, one line
    each (empty: all well). Looks only."""
    from farmbot.game import T
    from farmbot.tasks import search

    problems = []
    game.refresh()
    for name, what in ((T.BATTLE, "Battle"), (T.BUILD, "Build")):
        if game.has(name) and game.find(name) is None:  # (a picture not there to look for: not judged)
            problems.append(f"the {what} button wasn't found")
    if search.own_resources(game, regions) is None:
        problems.append("your gold, elixir and dark elixir couldn't be read")
    return problems


def advice(old: str, new: str, problems: list[str]) -> str:
    """What to tell the user when the game updated from ``old`` to ``new``
    and ``problems`` were seen."""
    return (f"The game updated from {old} to {new}, and COCFARM may not see it as before: "
            + "; ".join(problems) + ". If attacks or upgrades go wrong, update COCFARM (Advanced → App → "
            "Check now), or teach the changed buttons again (Advanced → Pictures).")
