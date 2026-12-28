"""The Army tab's one list of armies: the dropdown, what's in the one picked, and its buttons
(shown while ``farmbot.army.ENABLED``; what the buttons do is in gui.py)."""

from __future__ import annotations

from qfluentwidgets import ComboBox, FluentIcon as FIF, PushButton, TransparentPushButton

from farmbot import army
from farmbot.armylist import Choice
from farmbot.guiparts.bindings import Binding
from farmbot.guiparts.pages import Pieces
from farmbot.i18n import tr


def army_label(choice: Choice) -> str:
    """An army as the dropdown names it."""
    name = choice.name
    if choice.kind == "none":
        return tr("None: leave the army as it is")
    if choice.kind == "own":
        return tr("The army you had before")
    if choice.kind == "recipe":
        return tr(f"{name} (in the game)")
    if choice.kind == "builtin":
        return tr(f"{name} (built-in)")
    if choice.kind == "unsaved":
        return tr(f"Unsaved army: {name}") if name else tr("Unsaved army")
    return name


def army_about(choice: Choice) -> str:
    """What the picked army is, under the dropdown."""
    if choice.kind == "none":
        return tr("The army is left as it is.")
    if choice.army is None:
        return tr("Its troops couldn't be read. The bot can still use it.") if choice.unreadable else tr(
            "Not read yet: press Read my saved recipes to see its troops. The bot can use it already.")
    units = army.describe(choice.army) or tr("Nothing in it")
    if choice.kind == "builtin":
        return units + "\n" + tr("Sized to your camps when the bot makes it. Heroes and siege machines stay as they are.")
    return units


class ArmyListMixin:
    """The Army tab's list of armies (a part of :class:`farmbot.gui.FarmbotWindow`)."""

    def _army_list_cards(self, yours) -> Pieces:
        box = self.army_choice = ComboBox()
        box.setFixedWidth(330)  # (a built-in strategy's name fits)
        kept = [""]  # (attack.recipe: a recipe picked here. The army itself isn't on the form: attack.army)
        recipe = Binding(lambda: kept[0], lambda v: kept.__setitem__(0, str(v or "")), lambda changed: None, [box])
        self._bind("attack.recipe", recipe)
        self.save_army_button = PushButton(FIF.SAVE, "Save to the list")
        self.save_army_button.setToolTip("Keep this army in the list, to pick it again later")
        self.save_army_button.clicked.connect(self._save_army)
        self.rename_army_button = TransparentPushButton(FIF.EDIT, "Rename")
        self.rename_army_button.clicked.connect(self._rename_army)
        self.delete_army_button = TransparentPushButton(FIF.DELETE, "Delete")
        self.delete_army_button.clicked.connect(self._delete_army)
        self.army_card = self._card(yours, "attack.recipe", FIF.PEOPLE, "Army", "", box, self.save_army_button,
                                    self.rename_army_button, self.delete_army_button)
        self._explain("attack.recipe", "The bot makes the army you pick here at its next visit home. The one you had "
                      "is kept in the list, to go back to.")
        self._show_army()
        recipe.after_set(self._show_army)
        box.currentIndexChanged.connect(self._pick_army)
        yield
        self.read_army_button = PushButton(FIF.SYNC, "Read my army from the game")
        self.read_army_button.setToolTip("Adds the army you have now in the game to the list")
        self.read_army_button.clicked.connect(self._read_my_army)
        self.read_recipes_button = PushButton(FIF.BOOK_SHELF, "Read my saved recipes")
        self.read_recipes_button.setToolTip("Lists the recipes saved in the game (Battle, Edit Army, Saved Recipes) "
                                            "with their troops. None of them is changed or used.")
        self.read_recipes_button.clicked.connect(self._read_my_recipes)
        self._card(yours, None, FIF.ADD, "Add armies from the game",
                   "Nothing is started: the game must already be open on this account.", self.read_army_button,
                   self.read_recipes_button)
        yield
        copy_army = PushButton(FIF.COPY, "Copy army code")
        copy_army.clicked.connect(self._copy_army_code)
        paste_army = PushButton(FIF.PASTE, "Paste army code")
        paste_army.clicked.connect(self._paste_army_code)
        self._card(yours, None, FIF.SHARE, "Share an army",
                   "The army picked above as one line of text. A pasted one is added to the list.", copy_army, paste_army)
        yield
