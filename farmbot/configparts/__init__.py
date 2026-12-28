"""Parts of the settings (farmbot/config.py): what the dataclasses don't need to be beside.

Each holds code moved out of ``config.py`` as it was written; ``config.py``
imports every name back. The dataclasses stay there: their types are looked
up by name in the module that defines them (sharing.py, snapshots.py).
"""
