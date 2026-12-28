"""Parts of the home village's chores (farmbot/tasks/village.py): what they find, read and tap.

Each holds code moved out of ``village.py`` as it was written; ``village.py``
imports every name back. What reads a name replaced on ``farmbot.tasks.village``
(by tests and live test scripts: tests/test_village_parts.py lists them) stays
there, with the chores themselves: moved, it wouldn't see the replacement.
"""
