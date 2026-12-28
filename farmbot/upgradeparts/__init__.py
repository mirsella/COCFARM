"""Parts of the upgrades (farmbot/tasks/upgrade.py): what's worked out before the list is touched.

Each holds code moved out of ``upgrade.py`` as it was written; ``upgrade.py``
imports every name back. What reads a name replaced on ``farmbot.tasks.upgrade``
(by tests and live test scripts: tests/test_upgrade_parts.py lists them) stays
there, with all that opens the list and buys: moved, it wouldn't see the replacement.
"""
