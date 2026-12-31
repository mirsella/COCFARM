"""What a run leaves on the phone for the next visit for the upgrades alone
(``Bot.queue_only``), so that it can start them at once: whose village it was,
what the storages hold, the prices seen, the upgrades still under way that the
last village export doesn't have yet, and when the Star Bonuses start. Only ever an aid: anything missing,
old or another player's, and the visit reads the village as a full run does.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import numpy as np

from farmbot import accounts, townhall
from farmbot.mobile import learning, progress

log = logging.getLogger(__name__)

FILE = "visit.json"
OLDEST_EXPORT = 3 * 86400  # s: levels and unlocks this old are read again


def _path(session) -> Path:
    return session.root / FILE


def _read(session) -> dict:
    try:
        kept = json.loads(_path(session).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("What the last run left can't be read; reading the village again: %s", exc)
        return {}
    return kept if isinstance(kept, dict) else {}


def _letters(kept: dict) -> np.ndarray | None:
    try:
        height, width, bits = kept["name"]
        flat = np.unpackbits(np.frombuffer(bytes.fromhex(bits), np.uint8), count=height * width)
    except (KeyError, TypeError, ValueError):
        return None
    return flat.reshape(height, width) * np.uint8(255)


def look(session) -> np.ndarray | None:
    """The name beside the village about to be exported: ``session.name``, once that says whose it is."""
    screen = accounts.name_screen(session.bot.game)
    known = _letters(_read(session))
    # The first picture may have some snow in it. One that is still found keeps its place.
    return known if known is not None and accounts.still_shows(screen, known) else accounts.name_mask(screen)


def remember(session) -> None:
    """Keep what the next visit needs, if this run knows whose village it is."""
    village = session.bot.village
    key = learning.account_key(village)
    if key is None or key != session.key or session.name is None:
        return
    kept = _read(session)
    storage = session.bot.config.storage
    height, width = session.name.shape
    pending = running(session, time.time())
    going = {item for item, _, _ in pending}
    kept = dict(
        player=key,
        players=sorted({*kept.get("players", []), key}),
        name=[height, width, np.packbits(session.name > 0).tobytes().hex()],
        storages=storage.of("home") if storage.read else {},
        offers=[[*offer, session.durations.get(offer)] for offer in sorted(session.prices) if offer not in going],
        payments=[[*item, paid, seconds] for item, paid, seconds in pending],
        bonus=session.bonus,
    )
    path = _path(session)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = path.with_suffix(".tmp")
        fresh.write_text(json.dumps(kept), encoding="utf-8")
        fresh.replace(path)
    except OSError as exc:
        log.warning("Couldn't keep what the next visit needs: %s", exc)


def bonus(session) -> dict[str, int]:
    """When this player's Star Bonuses start, by the last run."""
    kept = _read(session)
    times = kept.get("bonus")
    if session.key is None or kept.get("player") != session.key or not isinstance(times, dict):
        return {}
    return {where: at for where, at in times.items() if isinstance(at, int)}


def recall(session) -> bool:
    """The village as the last run left it, if its player's name still shows."""
    bot, kept = session.bot, _read(session)
    known = _letters(kept)
    if known is None:
        return False
    screen = accounts.name_screen(bot.game)
    if len(kept.get("players", [])) > 1:  # several accounts here: the whole name has to match
        seen = accounts.name_mask(screen)
        same = seen is not None and accounts.likeness(seen, known) >= accounts.SAME
    else:
        same = accounts.still_shows(screen, known)
    if not same:
        log.info("Not sure this is the last run's village: reading it again")
        return False
    village = townhall.load(bot._village_path(bot._account))
    if village is None or learning.account_key(village) != kept["player"]:
        return False
    if time.time() - village.timestamp > OLDEST_EXPORT:
        log.info("The village data is over %d days old: reading it again", OLDEST_EXPORT // 86400)
        return False
    try:
        offers = {(slot, name, kind, int(price)): seconds for slot, name, kind, price, seconds in kept["offers"]}
        payments = [((slot, name, kind, int(price)), int(paid), seconds)
                    for slot, name, kind, price, paid, seconds in kept["payments"]]
        sizes = {kind: int(size) for kind, size in kept["storages"].items()}
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        log.warning("What the last run left makes no sense; reading the village again: %r", exc)
        return False
    bot.village = village
    session.sync()
    session.name = known
    if bot.config.storage.read and sizes:
        bot.config.storage.set("home", sizes)
    session.recalled = set(offers)
    session.prices.update(offers)
    session.durations.update({offer: seconds for offer, seconds in offers.items() if seconds})
    # What this run paid for is in its own ledger already (after a break, or a touch).
    own = {(item, paid) for item, paid, _ in session.payments[session.key]}
    session.carried = [p for p in payments if p[:2] not in own]
    return True


def running(session, now: float) -> list[tuple]:
    """The paid upgrades still under way that the village export is too old to have."""
    since = getattr(session.bot.village, "timestamp", 0)
    return [(item, paid, seconds) for item, paid, seconds in [*session.carried, *session.payments[session.key]]
            if paid >= since and not (seconds and paid + seconds <= now)]


def timers_known(session) -> bool:
    """Whether the end of everything under way is known without another
    export: each upgrade paid for since the last one showed how long it takes,
    and no more workers are busy than those and the export account for."""
    from farmbot import tracker

    village = session.bot.village
    if session.unverified or village is None:
        return False
    now = time.time()
    pending = running(session, now)
    if any(not seconds for _, _, seconds in pending):
        return False
    known = [job.slot for job in tracker.jobs(village, now) if job.where == "home"]
    known += [item[0] for item, _, _ in pending]
    for slot in progress.SLOTS.values():
        free = session.available.get(slot)
        if free is None:
            continue
        workers = min(village.builders or 6, 6) if slot == "builders" else 1
        if workers - free > known.count(slot):
            log.info("Upgrades: something else is under way too (%s)", slot)
            return False
    return True
