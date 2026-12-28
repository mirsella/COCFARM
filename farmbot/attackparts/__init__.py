"""Parts of the home village's battle (farmbot/tasks/attack.py): what it works out.

Each holds code moved out of ``attack.py`` as it was written; ``attack.py``
imports every name back. What reads a name replaced on ``farmbot.tasks.attack``
(by tests and live test scripts: tests/test_attack_parts.py lists them) stays
there, with the battle itself: moved, it wouldn't see the replacement.
"""
