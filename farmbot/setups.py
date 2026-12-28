"""Attack setups: the attack settings saved under a name, to load again.

Kept in ``attack_setups.json`` beside the settings file, shared by every
profile: ``{"name": {...the [attack] settings...}}``. A setup saved by an
older COCFARM loads with today's defaults for anything it doesn't have;
settings since removed are skipped.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, fields
from pathlib import Path

from farmbot.config import AttackConfig, _merge, _two_spell_choices

log = logging.getLogger(__name__)

FILE = "attack_setups.json"
MAX_NAME = 40


def path_for(settings: str | Path) -> Path:
    """The saved attack setups' file, beside the settings file ``settings``."""
    return Path(settings).with_name(FILE)


def load_all(path: Path) -> dict[str, dict]:
    """Every saved setup by name (in the order saved); none if the file is
    missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("Attack setups not read from %s: %s", path, exc)
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def clean_name(name: str) -> str:
    """``name`` with its spaces tidied and cut to length. Raises ValueError
    if nothing is left."""
    name = " ".join(str(name).split())[:MAX_NAME]
    if not name:
        raise ValueError("give the setup a name")
    return name


def save(path: Path, name: str, attack: AttackConfig) -> str:
    """Save (or replace) the setup ``name``; its cleaned-up name."""
    from farmbot import strategies

    name = clean_name(name)
    if strategies.named(name):
        raise ValueError(f"\"{name}\" is a built-in strategy: give your setup another name")
    setups = load_all(path)
    setups[name] = asdict(attack)
    _write(path, setups)
    return name


def delete(path: Path, name: str) -> None:
    """Deletes the setup ``name`` from the file at ``path`` (nothing if it
    isn't there)."""
    setups = load_all(path)
    if setups.pop(name, None) is not None:
        _write(path, setups)


def attack_of(data: dict) -> AttackConfig:
    """A saved setup as attack settings: today's defaults under what it has."""
    attack = AttackConfig()
    known = {f.name for f in fields(AttackConfig)}
    _merge(attack, {k: v for k, v in data.items() if k in known}, "attack.")
    _two_spell_choices(attack)  # (saved with "Bats + quakes" or "All spells": now Auto)
    return attack


def put_back(path: Path, name: str, setup: dict) -> None:
    """A setup just deleted, as it was (Undo); one saved under its name since stays."""
    setups = load_all(path)
    _write(path, {**setups, name: setups.get(name, setup)})


def _write(path: Path, setups: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(setups, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)  # (never half written)
