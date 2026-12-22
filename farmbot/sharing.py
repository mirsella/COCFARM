"""Share codes: settings as one line of text to paste in Discord, and back.

A code is ``COCFARM1:`` and the settings as compressed JSON (base64). Only
what's worth sharing goes in it: how to attack, search, donate, upgrade
and play. Never what's this PC's or this account's (the emulator, alerts
and their webhooks, the AI, the web page, storage sizes, profiles), nor
the window's own (theme, language), nor where files or updates come from.
A code someone else made is checked as it's read: a section that isn't
shared turns it down; a setting of another kind than this COCFARM's (an
update changed it) or one it doesn't know is skipped, the rest loads.
"""

from __future__ import annotations

import base64
import binascii
import copy
import json
import logging
import math
import typing
import zlib
from dataclasses import asdict, dataclass, is_dataclass
from typing import Any

from farmbot.config import Config, _merge, _two_spell_choices

log = logging.getLogger(__name__)

PREFIX = "COCFARM1:"
MAX_SIZE = 256_000  # bytes of settings at most, unpacked (a code is a few KB)
MAX_TEXT = 200  # characters in one text setting at most
# What each kind of code carries: settings sections.
PARTS = {
    "attack": ("attack", "zone", "redline"),
    "army": ("attack",),
    "all": ("search", "attack", "zone", "redline", "clan", "capital", "clan_games", "ranked", "war",
            "schedule", "human", "walls", "upgrade", "builder", "bot"),
}
# The attack settings an army code carries (and nothing else of them).
ARMY_KEYS = ("army", "army_name")
# The bot section's settings that stay on this PC.
NOT_SHARED = {"bot": ("theme", "language", "templates", "threshold", "update_repo", "check_updates", "history",
                      "error_screens")}


def _not_shared(section: str) -> tuple[str, ...]:
    """The settings of ``section`` a code never carries (the army too while army.ENABLED is off)."""
    from farmbot import army

    extra = ("army", "army_name") if section == "attack" and not army.ENABLED else ()
    return tuple(NOT_SHARED.get(section, ())) + extra


@dataclass
class Shared:
    """A share code, read: what it carries (``part``), its name, and its
    settings by section."""
    part: str
    name: str
    settings: dict[str, dict[str, Any]]


def make_code(config: Config, part: str = "all", name: str = "") -> str:
    """``config``'s settings of ``part`` ("army", "attack" or "all") as a share code."""
    settings = {}
    for section in PARTS[part]:
        data = asdict(getattr(config, section))
        if part == "army":
            data = {key: data[key] for key in ARMY_KEYS}
        for key in _not_shared(section):
            data.pop(key, None)
        settings[section] = data
    body = {"part": part, "name": " ".join(str(name).split())[:40], "settings": settings}
    packed = zlib.compress(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 9)
    return PREFIX + base64.urlsafe_b64encode(packed).decode("ascii").rstrip("=")


def read_code(text: str) -> Shared:
    """The share code in ``text`` (spaces and line breaks Discord adds are
    fine). Raises ValueError, saying why, for anything else."""
    text = "".join(str(text).split())
    start = text.find(PREFIX)
    if start < 0:
        raise ValueError("that isn't a COCFARM share code (it starts with COCFARM1:)")
    raw = text[start + len(PREFIX):]
    try:
        packed = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        unpacker = zlib.decompressobj()
        data = unpacker.decompress(packed, MAX_SIZE)
        if unpacker.unconsumed_tail:
            raise ValueError("the code is too big")
        body = json.loads(data.decode("utf-8"))
    except RecursionError as exc:
        raise ValueError("the code is changed: it nests too deep") from exc
    except (binascii.Error, zlib.error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("the code is cut short or changed: copy all of it again") from exc
    if not isinstance(body, dict) or body.get("part") not in PARTS or not isinstance(body.get("settings"), dict):
        raise ValueError("the code is from a newer COCFARM, or changed")
    part = body["part"]
    settings = {}
    defaults = Config()
    for section, values in body["settings"].items():
        if section not in PARTS[part]:
            raise ValueError(f"the code carries settings it shouldn't ({section})")
        if not isinstance(values, dict):
            raise ValueError(f"the code's {section} settings aren't a table")
        if part == "army" and not set(values) <= set(ARMY_KEYS):
            raise ValueError(f"the code carries settings it shouldn't ({section})")
        settings[section] = _checked(getattr(defaults, section), values, f"{section}.",
                                     _not_shared(section))
    name = body.get("name")
    return Shared(part, " ".join(name.split())[:40] if isinstance(name, str) else "", settings)


def _checked(obj: Any, values: dict[str, Any], path: str, skip: tuple[str, ...] = ()) -> dict[str, Any]:
    """``values`` for ``obj``'s settings, each of the type it's declared as.
    Left out: ones this COCFARM doesn't know (an older or newer one's),
    ``skip``, and ones of another kind than here (changed by an update:
    that setting keeps its value, the rest of the code still loads)."""
    hints = typing.get_type_hints(type(obj))
    out: dict[str, Any] = {}
    for key, value in values.items():
        if key not in hints or key in skip:
            continue
        current = getattr(obj, key)
        if is_dataclass(current):
            if isinstance(value, dict):
                out[key] = _checked(current, value, f"{path}{key}.")
            else:
                log.info("Share code: the code's %s%s isn't a table, so it's skipped (yours stays)", path, key)
        else:
            try:
                out[key] = _as(hints[key], value, f"{path}{key}")
            except ValueError as exc:
                log.info("Share code: %s, so it's skipped (yours stays)", exc)
    return out


def _as(hint: Any, value: Any, name: str) -> Any:
    """``value`` as a ``hint`` (bool, int, float, str, list[...] or
    dict[str, ...]); ValueError if it isn't one."""
    kind, args = typing.get_origin(hint) or hint, typing.get_args(hint)
    wrong = ValueError(f"the code's {name} isn't a {getattr(kind, '__name__', kind)}")
    if kind is bool:
        if not isinstance(value, bool):
            raise wrong
        return value
    if kind in (int, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > 1e12                 or not math.isfinite(value):
            raise wrong
        if kind is int:
            if not float(value).is_integer():
                raise wrong
            return int(value)
        return float(value)
    if kind is str:
        if not isinstance(value, str) or len(value) > MAX_TEXT:
            raise wrong
        return value
    if kind is list and isinstance(value, list):
        return [_as(args[0], item, name) for item in value]
    if kind is dict and isinstance(value, dict):
        return {_as(args[0], k, name): _as(args[1], v, name) for k, v in value.items()}
    raise wrong


def army_of(shared: Shared) -> tuple[str, list[dict[str, int]]] | None:
    """The army ``shared`` carries, as (name, entries), whatever kind of
    code it is: the code's name, else the army's own, else "Shared army".
    None when it carries no army, or an empty one."""
    from farmbot.config import clean_army

    attack = shared.settings.get("attack", {})
    entries = clean_army(attack.get("army") or [])
    if not entries:
        return None
    return shared.name or attack.get("army_name") or "Shared army", entries


def applied(config: Config, shared: Shared) -> Config:
    """``config`` with ``shared``'s settings over it (a copy; ``config`` is
    left as it is). Raises ValueError if the result isn't valid."""
    new = copy.deepcopy(config)
    for section, values in shared.settings.items():
        _merge(getattr(new, section), values, f"{section}.")
    if new.bot.mode == "auto" and not new.bot.stop_when_full:
        new.bot.mode = config.bot.mode  # (auto needs storages to watch)
    _two_spell_choices(new.attack)
    new.validate()
    return new
