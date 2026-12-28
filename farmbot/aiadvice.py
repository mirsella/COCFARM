"""What to do next, suggested by the local AI model (Ollama, ``farmbot/ai.py``).

Every ``ai.suggest_every`` attacks the bot writes down how things stand
(its loot and storages, the builders, the last attacks, today's count, the
breaks). :func:`steps` works out from the numbers which next steps make
sense and why; the model only chooses between those, and isn't asked when
there is one (a small model left to itself said to spend with the storages
half empty). Suggestions only: the bot does nothing with them, and never waits for one (asked on a
thread of its own; one at a time). Said in the log and shown in COCFARM.

No pictures and nothing personal is sent: numbers and settings only.
"""

from __future__ import annotations

import logging
import re
import statistics
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Callable

from farmbot import ai

if TYPE_CHECKING:
    from farmbot.tasks.search import Loot

log = logging.getLogger(__name__)

ANSWER_TIMEOUT = 120
CONTEXT = 4096  # tokens: how things stand is short
RECENT = 8  # attacks described
WHY_LENGTH = 160
FULL = 90  # % of a storage: loot is about to be wasted
MANY_SEARCHES, FEW_SEARCHES = 20, 2  # bases looked at per attack, the middle one of the last attacks
ENOUGH = 4  # attacks, to say something of the searches
LONG_RUN = 40  # attacks without a break, with breaks off
LONG_DAY = 120  # attacks, with no limit set

ACTIONS = {
    "keep_farming": "Keep farming as now",
    "raise_minimums": "Ask for more loot per base (raise the search minimums)",
    "lower_minimums": "Ask for less loot per base (lower the search minimums): searches take too long",
    "spend": "Spend: storages are full or nearly, start upgrades or walls",
    "take_break": "Take a break now",
    "stop_today": "Stop for today",
}

SYSTEM = (
    "You advise someone farming Clash of Clans with a bot, COCFARM. You are given how things stand: "
    "resources and storage sizes, builders, the last attacks (loot gained, searches, stars), today's attack "
    "count and the bot's settings, then the next steps that make sense and why. Pick the one that helps most "
    "now. Answer with JSON only: {\"action\": one of those steps, \"why\": one short sentence with the numbers "
    "that matter, only ones you were given}. Farming is for loot, not trophies or stars. Full storages waste loot. Many searches per "
    "attack waste time. Long runs without breaks look less like a person.")


@dataclass
class Suggestion:
    action: str
    why: str

    def text(self) -> str:
        """The suggestion as a line for the log: the step, then why."""
        return f"{ACTIONS[self.action]}. {self.why}".strip()


def describe(now: datetime, resources: Loot | None, storage: dict[str, int], builders: tuple[int, int] | None,
             free_in: float | None, recent: list, attacks: int, today: int, limit: int | None,
             since_break: int, settings: dict[str, object]) -> str:
    """How things stand, for the model (numbers only)."""
    lines = [f"Now: {now:%A %H:%M}. Attacks this run: {attacks}; today: {today}"
             + (f" of at most {limit}" if limit else "") + f"; since the last break: {since_break}."]
    if resources is not None:
        parts = []
        for kind in ("gold", "elixir", "dark"):
            have, room = getattr(resources, kind), storage.get(kind)
            if room:
                parts.append(f"{kind} {have:,} of {room:,} ({min(100, round(have * 100 / room))}% full)")
            elif have:
                parts.append(f"{kind} {have:,}")
        lines.append("Resources: " + "; ".join(parts) + ".")
    if builders is not None:
        busy, total = builders
        lines.append(f"Builders busy: {busy} of {total}"
                     + (f"; the next free in {max(1, round(free_in / 60))} min." if free_in is not None else "."))
    if recent:
        lines.append("Last attacks (newest last):")
        for r in recent[-RECENT:]:
            got = r.gained
            lines.append(f"- {r.time:%H:%M}: gained "
                         + (f"gold {got.gold:,}, elixir {got.elixir:,}, dark {got.dark:,}" if got else "not read")
                         + (f"; {r.searches} searches" if r.searches else "")
                         + (f"; {r.stars} stars" if r.stars is not None else ""))
    lines.append("Settings: " + "; ".join(f"{k}: {v}" for k, v in settings.items()) + ".")
    return "\n".join(lines)


def steps(resources: Loot | None, storage: dict[str, int], builders: tuple[int, int] | None, recent: list,
          today: int, limit: int | None, since_break: int, breaks: bool, minimums: bool) -> dict[str, str]:
    """The next steps the numbers speak for, the most pressing first, each
    with why. ``breaks``: the bot takes them by itself; ``minimums``: a
    search asks for some loot."""
    found: dict[str, str] = {}
    share = {k: round(getattr(resources, k) * 100 / storage[k]) for k in ("gold", "elixir", "dark")
             if resources is not None and storage.get(k)}
    named = {"gold": "Gold", "elixir": "Elixir", "dark": "Dark elixir"}
    full = [k for k in share if share[k] >= FULL]
    if full:
        why = ", ".join(f"{named[k]} is {min(100, share[k])}% full" for k in full) + "."
        if len(full) == len(share) and builders is not None and builders[1] and builders[0] >= builders[1]:
            found["stop_today"] = f"{why} All {builders[1]} builders are busy."
        found["spend"] = why
    searches = [r.searches for r in recent[-RECENT:] if r.searches]
    if len(searches) >= ENOUGH and minimums:
        middle = round(statistics.median(searches))
        if middle >= MANY_SEARCHES:
            found["lower_minimums"] = f"The last {len(searches)} attacks took about {middle} searches each."
        elif middle <= FEW_SEARCHES and not full:
            found["raise_minimums"] = f"The last {len(searches)} attacks took only about {middle} searches each."
    if not breaks and since_break >= LONG_RUN:
        found["take_break"] = f"{since_break} attacks without a break."
    if not limit and today >= LONG_DAY:
        found.setdefault("stop_today", f"{today} attacks today.")
    return found or {"keep_farming": "Nothing needs changing."}


def read_answer(text: str, sensible: dict[str, str] | None = None, state: str = "") -> Suggestion:
    """The model's ``text`` as a Suggestion. Raises AIError if its action
    isn't one of the steps it could pick (``sensible``; None: any). A reason
    with a number that isn't in ``state`` is made up: ours is given."""
    data = ai.json_object(text)
    if data is None or data.get("action") not in (ACTIONS if sensible is None else sensible):
        raise ai.AIError("The model's suggestion wasn't one of the steps it could pick")
    action = str(data["action"])
    why = " ".join(str(data.get("why") or "").split())
    if sensible is not None:
        digits = lambda said: {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,.]*", said)}  # noqa: E731
        given = digits(why)
        if not given or given - digits(f"{state} {' '.join(sensible.values())}"):
            why = sensible[action]
    return Suggestion(action, why[:WHY_LENGTH])


def ask(base: str, model: str, state: str, sensible: dict[str, str] | None = None) -> Suggestion:
    """What to do next, given ``state``: the one ``sensible`` step, or the
    one of them the model at ``base`` picks (the most pressing if it can't)."""
    if sensible and len(sensible) == 1:
        return Suggestion(*next(iter(sensible.items())))
    offered = list(sensible or ACTIONS)
    if sensible:
        state += "\nSteps that make sense: " + "; ".join(f"{a} ({ACTIONS[a]}): {why}" for a, why in sensible.items())
    limits = {"type": "object", "required": ["action", "why"], "properties": {
        "action": {"type": "string", "enum": offered}, "why": {"type": "string"}}}
    try:
        model = ai.pick_model(base, model)
        answer = ai.chat(base, model, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": state}],
                         ANSWER_TIMEOUT, json_answer=limits, context=CONTEXT, temperature=0.0)
        return read_answer(answer, sensible, state)
    except ai.AIError as exc:
        if not sensible:
            raise
        log.info("The AI didn't pick a next step (%s): the most pressing one is given", exc)
        return Suggestion(*next(iter(sensible.items())))


class Adviser:
    """Asks now and then, on a thread of its own (one at a time); the
    answer goes to the log and ``on_suggestion``."""

    def __init__(self, on_suggestion: Callable[[Suggestion], None] | None = None,
                 asker: Callable[[str, str, str, dict[str, str] | None], Suggestion] = ask, start=None):
        self.on_suggestion = on_suggestion
        self.asker = asker
        self.start = start or (lambda work: threading.Thread(target=work, name="ai-suggest", daemon=True).start())
        self.busy = False
        self.asked_at = 0  # attacks then

    def due(self, every: int, attacks: int) -> bool:
        """Whether to ask again: every ``every`` attacks, never while a question
        is still out (``every`` 0: never)."""
        return bool(every) and not self.busy and attacks - self.asked_at >= every

    def ask_now(self, base: str, model: str, state: str, attacks: int,
                sensible: dict[str, str] | None = None) -> None:
        """Asks off the bot's thread; the answer is logged and handed to
        ``on_suggestion``. A failure is only logged."""
        self.busy, self.asked_at = True, attacks

        def work() -> None:
            try:
                found = self.asker(base, model, state, sensible)
            except Exception as exc:  # noqa: BLE001 - never the bot's problem (an AIError most often)
                log.info("No suggestion from the AI: %s", exc)
                return
            finally:
                self.busy = False
            log.info("AI suggests: %s", found.text())
            if self.on_suggestion is not None:
                self.on_suggestion(found)

        try:
            self.start(work)
        except BaseException:
            self.busy = False
            raise
