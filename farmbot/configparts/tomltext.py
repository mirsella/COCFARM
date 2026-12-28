"""TOML written, and a settings file edited line by line; its daily copies."""

from __future__ import annotations

import logging
import re
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 on Android
    import tomli as tomllib
from datetime import date
from pathlib import Path
from typing import Any

log = logging.getLogger("farmbot.config")  # (its lines keep the name they had in config.py)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    if isinstance(value, dict):  # an inline table (attack.army's entries)
        return "{" + ", ".join(f"{_toml_key(str(k))} = {_toml_value(v)}" for k, v in value.items()) + "}"
    raise TypeError(f"cannot write {type(value).__name__} to TOML")


def _toml_key(key: str) -> str:
    return key if key and all(c.isalnum() or c in "_-" for c in key) else _toml_value(key)


BACKUPS = "backups"  # beside the settings file
BACKUP_DAYS = 14  # a settings file's copies kept: its newest days


def backup_settings(path: Path, today: date | None = None, keep: int = BACKUP_DAYS) -> Path | None:
    """Before a settings file is first changed on a day, a copy of it as it
    was: ``backups/<name>.<YYYY-MM-DD><ext>`` beside it, the ``keep`` newest
    kept. The copy, or None (one is there for today already, or it
    couldn't be made: saving goes on regardless)."""
    day = (today or date.today()).isoformat()
    folder = path.parent / BACKUPS
    copy = folder / f"{path.stem}.{day}{path.suffix}"
    if copy.exists():
        return None
    try:
        folder.mkdir(exist_ok=True)
        copy.write_bytes(path.read_bytes())
        dated = re.compile(rf"{re.escape(path.stem)}\.\d{{4}}-\d{{2}}-\d{{2}}{re.escape(path.suffix)}$")
        old = sorted(p for p in folder.iterdir() if dated.match(p.name))
        for stale in old[:max(0, len(old) - keep)]:
            stale.unlink()
    except OSError as exc:
        log.warning("Settings not backed up to %s: %s", folder, exc)
        return None
    return copy


def _leaves(data: dict[str, Any], prefix: tuple[str, ...] = ()) -> dict[tuple[str, ...], Any]:
    out: dict[tuple[str, ...], Any] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            out.update(_leaves(value, prefix + (key,)))
        else:
            out[prefix + (key,)] = value
    return out


def _table_of(line: str) -> tuple[str, ...] | None:
    stripped = line.strip()
    if not (stripped.startswith("[") and stripped.endswith("]")) or stripped.startswith("[["):
        return None
    path, node = [], tomllib.loads(stripped)
    while isinstance(node, dict) and len(node) == 1:
        key, node = next(iter(node.items()))
        path.append(key)
    return tuple(path)


def _key_of(line: str) -> str | None:
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", "[")):
        return None
    parsed = tomllib.loads(stripped)  # a value spread over several lines raises: fall back
    if len(parsed) != 1 or isinstance(next(iter(parsed.values())), dict):
        raise ValueError("dotted keys are not edited in place")
    return next(iter(parsed))


def _set_line(lines: list[str], table: tuple[str, ...], key: str, value: Any) -> None:
    entry = f"{_toml_key(key)} = {_toml_value(value)}"
    current, start, last = None, None, None
    for i, line in enumerate(lines):
        header = _table_of(line)
        if header is not None:
            current = header
            if header == table:
                start = last = i
            continue
        if current == table and _key_of(line) is not None:
            last = i
            if _key_of(line) == key:
                lines[i] = entry
                return
    if start is None:
        lines.extend(["", "[" + ".".join(_toml_key(k) for k in table) + "]", entry])
    else:
        lines.insert(last + 1, entry)
