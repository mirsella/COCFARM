"""What "Learn from my battles" says, in the window and in the log."""

from __future__ import annotations

from farmbot.i18n import tr
from farmbot.tunerparts.judge import PLAN
from farmbot.tunerparts.knobs import FARM


def say(knob: str, value) -> str:
    """A setting's value in words, as what an attack does."""
    if knob == "no_loot_seconds":
        return f"leaving after {value:g} s without loot"
    if knob == "end_at_loot_share":
        share = round(value * 100)
        return f"leaving once {share}% of the loot is taken" if share else "not leaving over the loot taken"
    if knob == "pair_sides":
        return "troops from two opposite sides" if value else "troops from all your sides"
    if knob == "placement":
        return {"layout": "troops placed by the base", "loot": "troops toward the loot"}.get(value, "troops all round")
    if knob == "waves":
        return "all troops at once" if value == 1 else f"troops in {value} waves"
    if knob == "hero_ability_delay":
        return f"hero abilities after {value:g} s"
    if knob == "ability_health":
        health = round(value * 100)
        return f"hero abilities at {health}% health" if health else "hero abilities by time only"
    if knob == "push_lead":
        return "heroes in first" if value == "heroes" else "troops in first"
    if knob == "funnel":
        return {"heroes": "heroes clearing the way in", "troops": "troops clearing the way in"}.get(value, "no funnel")
    if knob == "rage_ahead":
        return "Rage ahead of the troops" if value else "Rage all at once"
    return f"{knob}: {value}"


def _said(knob: str, value) -> str:
    return tr(say(knob, value))


def trying(kind: str, trial: dict) -> str:
    """The trial going on, and how far it is."""
    what, was = _said(trial["knob"], trial["value"]), _said(trial["knob"], trial["was"])
    done, battles = len(trial["rows"]), 2 * PLAN[kind]
    if kind == FARM:
        return tr(f"Farming: trying {what} against {was}. {done} of {battles} battles.")
    return tr(f"Star Bonus battles: trying {what} against {was}. {done} of {battles} battles.")


def learned(kind: str, win: dict) -> str:
    """A change that did better, in use now."""
    what = _said(win["knob"], win["value"])
    if kind == FARM:
        gain = round(win["gain"] * 100)
        return tr(f"Farming: {what} does better, about {gain}% more loot an hour. In use.")
    gain = round(win["gain"])
    return tr(f"Star Bonus battles: {what} does better, about {gain} more damage. In use.")


def finished(kind: str, tried: int) -> str:
    """Nothing left to try with this army and these settings."""
    if kind == FARM:
        return tr(f"Farming: everything that fits your army is tried ({tried}).")
    return tr(f"Star Bonus battles: everything that fits your army is tried ({tried}).")


def waiting() -> str:
    return tr("It starts with your next farming or Star Bonus battles.")


def on_hold() -> str:
    return tr("On hold: the attack commander plans your farming battles.")
