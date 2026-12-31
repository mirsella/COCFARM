"""Writes farmbot/mobile/times.py, how long each upgrade takes, from the game's own tables. After an
update of the game that changes them:

    adb pull "$(adb shell pm path com.supercell.clashofclans | grep asset_pack | cut -d: -f2)" game.apk
    python tools/upgrade_times.py game.apk [newer tables, from the game's own update/logic folder ...]
"""

from __future__ import annotations

import csv
import io
import lzma
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from farmbot import gamedata  # noqa: E402

# Each table's level column, and whether a row has the time to reach its level (else to leave it).
TABLES = {"buildings": ("BuildingLevel", True), "traps": ("Level", True), "characters": ("VisualLevel", False),
          "spells": ("Level", False), "heroes": ("VisualLevel", False), "pets": ("TroopLevel", False)}
FIRST = {"heroes": 28000000, "pets": 73000000}  # no ids in these: they count up from here, in the table's order
MINUTES = {"D": 1440, "H": 60, "M": 1}
KNOWN = {**gamedata.BUILDINGS, **gamedata.TRAPS, **gamedata.HEROES, **gamedata.TROOPS, **gamedata.SPELLS,
         **gamedata.PETS}


def rows(data: bytes) -> list[dict[str, str]]:
    if data[:4] == b"Sig:":
        data = data[68:]
    # (LZMA whose header has a size of 4 bytes where 8 are the rule)
    text = lzma.decompress(data[:9] + bytes(4) + data[9:], format=lzma.FORMAT_ALONE).decode()
    heading, _types, *lines = csv.reader(io.StringIO(text))
    return [dict(zip(heading, line)) for line in lines]


def times(name: str, data: bytes) -> dict[int, dict[int, int]]:
    column, reaches = TABLES[name]
    found: dict[int, dict[int, int]] = {}
    what = FIRST.get(name, 0) - 1
    for row in rows(data):
        if row["Name"]:
            what = what + 1 if name in FIRST else int(row["GlobalID"])
        minutes = sum(int(row.get(f"{kind}Time{unit}") or 0) * worth
                      for kind in ("Build", "Upgrade") for unit, worth in MINUTES.items())
        if what in KNOWN and minutes and row[column]:
            found.setdefault(what, {})[int(row[column]) - reaches] = minutes
    return found


def main(game: str, *newer: str) -> None:
    with zipfile.ZipFile(game) as apk:
        tables = {name: apk.read(f"assets/logic/{name}.csv") for name in TABLES}
    tables.update({Path(path).stem: Path(path).read_bytes() for path in newer if Path(path).stem in TABLES})
    found = {}
    for name, data in tables.items():
        found.update(times(name, data))
    lines = ['"""How long each upgrade takes, in minutes, by the level it goes up from (0: being built). Written by',
             'tools/upgrade_times.py from the game\'s tables: change that, not this."""', "",
             "TIMES: dict[int, tuple[int, ...]] = {"]
    for what, levels in sorted(found.items()):
        lines.append(f"    {what}: {tuple(levels.get(level, 0) for level in range(max(levels) + 1))},  # {KNOWN[what]}")
    (ROOT / "farmbot/mobile/times.py").write_text("\n".join([*lines, "}", ""]), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
