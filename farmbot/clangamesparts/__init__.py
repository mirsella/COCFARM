"""Parts of the Clan Games (farmbot/tasks/clan_games.py): what tells the challenges and reads the board.

Each holds code moved out of ``clan_games.py`` as it was written; ``clan_games.py``
imports every name back. What reads a name replaced on ``farmbot.tasks.clan_games``
(by tests and live test scripts: tests/test_clan_games_parts.py lists them) stays
there, with the playing itself: moved, it wouldn't see the replacement.
"""
