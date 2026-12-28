"""Parts of the window (farmbot/gui.py): its widgets and dialogs, and its pages
as mixins ``FarmbotWindow`` inherits.

Each holds code moved out of ``farmbot/gui.py`` as it was written; ``gui.py``
imports every name back, so ``farmbot.gui.<name>`` still works. What reads a
name tests replace on ``farmbot.gui`` (``notice``, ``undo_notice``, ``Confirm``,
``ReviewDialog``, ``HAND_OFF_POLL``) stays there: moved, it wouldn't see the
replacement. Import ``farmbot.gui`` first: it readies the widget library.
"""
