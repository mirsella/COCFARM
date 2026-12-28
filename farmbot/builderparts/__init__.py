"""Parts of the builder base's round (farmbot/tasks/builder.py): what it reads and taps on the way.

Each holds code moved out of ``builder.py`` as it was written; ``builder.py``
imports every name back. What reads a name replaced on ``farmbot.tasks.builder``
(by tests and live test scripts: tests/test_builder_parts.py lists them) stays
there, with the round itself: moved, it wouldn't see the replacement.
"""
