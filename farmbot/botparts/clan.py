"""The clan round: the clan chat, troop requests and donations, a look round
the game, and the Clan Capital."""

from __future__ import annotations

import logging

from farmbot import human
from farmbot.game import T
from farmbot.tasks import browse, clan, village

log = logging.getLogger("farmbot.bot")  # (its lines keep the name they had in bot.py)

CHAT_UP_EVERY = 600.0  # s between two looks further up the clan chat for requests


class ClanMixin:
    """The clan round (a part of :class:`farmbot.bot.Bot`)."""

    def _shows(self, name: str) -> bool:
        """``name`` (the loot cart's label, a gravestone) shows in the
        village as it is: looked for before zooming out and centring it
        for the job, so a round with nothing there leaves the view be.
        Already zoomed out this round (collecting did), or no picture to
        look for: the job looks for itself."""
        if not self._zoom_due or not self.game.has(name):
            return True
        self.game.refresh()
        cart = name == T.LOOT_CART
        threshold = village.cart_threshold(self.game.ui_scale) if cart else village.COLLECTOR_THRESHOLD
        return self.game.find(name, threshold=threshold) is not None

    def _clan_visit(self) -> None:
        cfg = self.config
        if (cfg.clan.donate or cfg.clan.request_troops) and self._not_yet("clan", "donations and troop requests"):
            return
        # One visit to the clan chat: the membership check, donations and the
        # request all run in it, and it's closed once at the end.
        if (cfg.clan.donate or cfg.clan.request_troops) and self._in_clan is None:
            self._extra(self._clan_check)
        clan_ok = self._in_clan is not False
        self.checkpoint()
        # The request first: it's on a timer, and donating can take a while.
        # Each is an extra of its own, so donations failing don't pause it.
        if cfg.clan.request_troops and clan_ok:
            self._extra(self._request_troops)
        if cfg.clan.donate and clan_ok:
            self._extra(self._donate)
        if cfg.clan.donate or cfg.clan.request_troops:
            self._extra(self._close_chat)

    def _clan_check(self) -> None:
        self._in_clan = clan.in_clan(self.game, close=False)
        if self._in_clan is False:
            log.info("Not in a clan: skipping troop requests and donations (join one in the game)")

    def _close_chat(self) -> None:
        clan.close_chat(self.game)

    def _request_troops(self) -> None:
        # (Not emptied while a war attack waits for it to be filled.)
        army = self.config.clan.empty_castle and not self._castle_awaited()
        # A little early through the chat: a cooldown that short is waited out there.
        early = 0 if army else clan.WAIT_OUT
        if self._next_request is not None and self.game.clock() < self._next_request - early:
            return
        self.status("Requesting troops")
        if army:
            # From the army window: the Clan Castle emptied and the request sent in one
            # trip, the chat not opened for it (its timer isn't read there).
            if not clan.request_from_army(self.game, self.config.clan):
                self._next_request = None  # still on cooldown, or it couldn't be done: again next round
                return
            wait = None
        else:
            _, wait = clan.request_troops(self.game, self.config.clan, close=False)
        # Back when the game's cooldown (read off the button) may be over, or
        # after the configured interval when it couldn't be read. (0: it couldn't
        # be tried, the chat didn't open: due again the next round.)
        self._next_request = self.game.clock() + (clan.soonest(wait) if wait is not None
                                                  else self.config.clan.request_every_minutes * 60)

    def _donate_due(self) -> bool:
        """The clan chat is due a look for requests (clan.donate_every_*;
        0 and 0: every round)."""
        if not self.config.clan.donate_every_max:
            return True
        return self._donate_at is None or self.game.clock() >= self._donate_at

    def _donate(self) -> None:
        cfg = self.config.clan
        if not self._donate_due():
            log.info("Donations: next look at the chat in %.0f min",
                     -(-(self._donate_at - self.game.clock()) // 60))
            return
        self.status("Donating")
        if cfg.donate_every_max:  # (set before: a failed look waits its turn too)
            self._donate_at = self.game.clock() + self.game.rng.randint(
                max(1, cfg.donate_every_min), max(1, cfg.donate_every_max)) * 60.0
        # (Looking further up takes 13 s, live 25 Dec, and the chat is visited
        # every round: new requests come in at its end, so now and then does.)
        now = self.game.clock()
        further = self._chat_up_at is None or now >= self._chat_up_at
        if further:
            self._chat_up_at = now + CHAT_UP_EVERY
        clan.donate(self.game, cfg, close=False, further=further)

    def _browse(self) -> None:
        """"Look around the game": every few rounds, something besides farming."""
        self.game.note("browse", human.BROWSE_EXTRA)
        if not self.game.uses("browse"):
            return
        if self._browse_due is None:
            self._browse_due = human.browse_gap(self.game.rng)
        self._since_browse += 1
        if self._since_browse < self._browse_due:
            return
        self._since_browse, self._browse_due = 0, None
        began = self.game.clock()
        self.status("Looking around")
        what = browse.look_around(self.game)
        self.game.note("browse", 0.0, self.game.clock() - began)
        if what:
            log.info("Looked around: %s", what)

    def _capital(self) -> None:
        if self.config.capital.raid and not self._not_yet("clan", "Clan Capital raids"):
            self.raid_capital()
