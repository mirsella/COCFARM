"""`search.settle_reads`: how many readings of a base's loot the search
takes for two in a row to agree (the counters count up as a base loads).
A first base whose counters are still going after 4 readings was skipped
(2 Dec: 11 of 124 bases, every one the first of its search)."""
import pytest

from farmbot.config import Config
from farmbot.tasks import search
from farmbot.tasks.search import Loot


class _Game:
    def wait(self, *_):
        pass

    def refresh(self):
        pass


def _counting(monkeypatch, moving):
    """Readings that count up ``moving`` times, then hold."""
    seq = [Loot(100 * (i + 1), 100 * (i + 1), 0) for i in range(moving)] + [Loot(9000, 8000, 70)] * 10
    it = iter(seq)
    monkeypatch.setattr(search, "read_loot", lambda game, regions, reads=None: next(it))


def test_four_readings_give_up_on_counters_still_going(monkeypatch):
    _counting(monkeypatch, 4)
    assert search.read_settled_loot(_Game(), None, tries=4) is None


def test_more_readings_wait_for_them_to_settle(monkeypatch):
    _counting(monkeypatch, 4)
    assert search.read_settled_loot(_Game(), None, tries=8) == Loot(9000, 8000, 70)


def test_the_setting_reaches_the_search_and_is_checked():
    cfg = Config()
    assert cfg.search.settle_reads == 4
    cfg.search.settle_reads = 1
    with pytest.raises(ValueError):
        cfg.validate()
