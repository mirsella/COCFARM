"""Parts of the Bot class, one per kind of work, as mixins ``Bot`` inherits.

Each holds methods moved out of ``farmbot/bot.py`` as they were written; ``Bot``
keeps its fields (``Bot.__init__``) and the round itself (``cycle``, ``run``).
Old import paths still work: ``farmbot.bot`` imports back the names that moved.
"""
