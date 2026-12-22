"""A game not in English: the bot says so instead of only 'stuck'."""

import logging

import numpy as np
import pytest

from farmbot import friendly, language, screens


class Device:
    def __init__(self, props):
        self.props, self.asked = props, 0

    def shell(self, *args):
        self.asked += 1
        return self.props.get(args[-1], "") + "\n"


def test_androids_language_is_read_once():
    device = Device({"persist.sys.locale": "fr-FR"})
    assert language.android_language(device) == "fr-FR"
    assert language.android_language(device) == "fr-FR" and device.asked == 1
    assert language.android_language(Device({"ro.product.locale": "de-DE"})) == "de-DE"  # older Androids
    assert language.android_language(object()) is None  # a device without a shell


def test_english_or_unknown_gives_no_hint():
    assert language.stuck_hint(Device({"persist.sys.locale": "en-GB"})) == ""
    assert language.stuck_hint(Device({})) == ""
    hint = language.stuck_hint(Device({"persist.sys.locale": "fr-FR"}))
    assert "French" in hint and language.NOT_ENGLISH in hint


def test_the_error_card_names_the_language_problem():
    message = ("3 rounds in a row failed, though the game was restarted after each: couldn't get back to a village "
               "(saw: unknown)" + language.stuck_hint(Device({"persist.sys.locale": "es-ES"})))
    assert friendly.explain(message).title == "Clash of Clans isn't in English"
    assert friendly.explain("couldn't get back to a village (saw: unknown)").title != "Clash of Clans isn't in English"


def test_a_game_in_french_is_named_when_nothing_is_recognised(make_game, monkeypatch):
    game, _ = make_game(lambda d: np.full((920, 1600, 3), 90, np.uint8))  # no English button anywhere
    game.device.shell = lambda *a: "fr-FR" if a[-1] == "persist.sys.locale" else ""
    monkeypatch.setattr(game, "wait", lambda *a, **k: None)
    with pytest.raises(screens.StuckError, match="French"):
        screens.settle(game, steps=2)


def test_the_log_warns_at_the_start(caplog):
    device = Device({"persist.sys.locale": "it-IT"})
    with caplog.at_level(logging.WARNING):
        language.warn_once(device)
        language.warn_once(device)
    assert [r.getMessage() for r in caplog.records if "Italian" in r.getMessage()].__len__() == 1
