"""Parts of the Build list (farmbot/tasks/build_list.py): what it reads, nothing it taps.

Each holds code moved out of ``build_list.py`` as it was written; ``build_list.py``
imports every name back. What reads a name replaced on ``farmbot.tasks.build_list``
(by tests and live test scripts: tests/test_build_list_parts.py lists them) stays
there, with all that scrolls, filters and buys: moved, it wouldn't see the replacement.
"""
