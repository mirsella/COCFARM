"""Bot.use_device: the window hands the bot a new device after closing the
emulator for another farm's turn (gui.py's hand-off)."""

from farmbot.bot import Bot
from farmbot.config import Config


def test_a_new_device_opens_the_game_afresh(make_game):
    game, _ = make_game(lambda d: None)
    bot = Bot(game, Config())
    checked = []
    bot._check_display = lambda: checked.append(True)
    bot._left_selected = bot._left_zoomed_in = True
    bot._fresh_at = 123.0
    game.screen = object()
    other, _ = make_game(lambda d: None)

    bot.use_device(other.device)

    assert bot.game.device is other.device and bot.game.screen is None
    assert not bot._left_selected and not bot._left_zoomed_in
    assert bot._fresh_at is None  # rested: the hand starts fresh
    assert checked == [True]
