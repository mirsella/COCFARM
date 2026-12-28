"""The names of the game's pictures and fonts in templates/."""

from __future__ import annotations


class T:
    """Template names the bot expects under the template root.

    See ``templates/README.md`` for what to crop for each one.
    """

    # Getting into a battle: Battle → Find a Match → Attack! (army screen)
    BATTLE = "buttons/battle"  # directory: the button with its old and new icons
    FIND_MATCH = "buttons/find_match"
    ARMY_ATTACK = "buttons/attack"
    # A super troop that isn't boosted: "Activate" under its card on the army screen, the
    # "Boost?" window that opens, and that window's dark elixir button (never the Super Potion)
    SUPER_ACTIVATE = "buttons/super_activate"
    SUPER_BOOST_TITLE = "buttons/super_boost_title"
    SUPER_BOOST_DARK = "buttons/super_boost_dark"
    # Scouting / battle
    NEXT = "buttons/next"
    END_BATTLE = "buttons/end_battle"  # directory: "End Battle", or "Surrender" once units are out
    SURRENDER_OK = "buttons/okay"
    SPEED = "buttons/speed_1x"  # "1x" in the last minute of a home battle: tap for 4x
    SPEED_ON = "buttons/speed_4x"  # the same button once tapped: the battle plays at 4x (it matches "1x" closely)
    RETURN_HOME = "buttons/return_home"  # directory: "Return Home", or "Claim Reward" after a star bonus
    EVENT_CHEST = "buttons/event_chest"  # chest room shown after some battles during events
    # "Skip", bottom right of every chest room: the room's scenery changes with
    # the events (a hall with an arched window, a kitchen, ...), its Skip doesn't.
    CHEST_SKIP = "buttons/chest_skip"
    CHEST_TAP = "buttons/chest_tap"  # "Tap!" over a chest in a room without Skip (the Star Bonus chest, Nov 2026)
    CONTINUE = "buttons/continue"  # under the chest's reward
    PICK_REWARD = "buttons/pick_reward"  # "Pick a Reward!" banner over event reward cards
    # Home village (optional)
    CLOSE = "buttons/close"
    BUILD = "buttons/build"  # home village, bottom right: opens Buildings & Heroes
    GOBLIN = "buttons/goblin"  # over the builder/lab counter: the Goblin Builder/Researcher (gems)
    WALL_SUGGESTION = "buttons/wall_suggestion"  # "Wall x N" in that list
    TOWN_HALL_ROW = "buttons/town_hall_row"  # "Town Hall" in that list: left to the player if they want
    UPGRADE_LOCKED = "buttons/upgrade_locked"  # the title of the window a locked upgrade opens (the Town Hall's)
    FREE_ROW = "buttons/free_row"  # "FREE" on a row of that list: a new wall to put down
    # Over a new building being put down: the green tick (build it there) and red cross (don't).
    PLACE_OK = "buttons/place_ok"
    PLACE_CANCEL = "buttons/place_cancel"
    UPGRADE = "buttons/upgrade"  # under a selected building (gold and elixir versions look alike)
    UPGRADE_CONFIRM = "buttons/upgrade_confirm"  # "Confirm" in the upgrade window
    # The helpers (farmbot/tasks/helpers.py): beside Buildings & Heroes, a helper's bubble's word
    # "Available" (idle), and the Builder's Apprentice's face in his; his window's title; its rows'
    # Assign; the assign window's unticked "Keep assigned" box, and its Confirm (with his face).
    HELPER_AVAILABLE = "buttons/helper_available"
    HELPER_HUT = "buttons/helper_hut"
    APPRENTICE_FACE = "buttons/apprentice_face"
    APPRENTICE_TITLE = "buttons/apprentice_title"
    LAB_ASSISTANT_FACE = "buttons/lab_assistant_face"  # (beside Army Upgrades)
    LAB_ASSISTANT_TITLE = "buttons/lab_assistant_title"
    HELPER_ASSIGN = "buttons/helper_assign"
    HELPER_KEEP = "buttons/helper_keep"
    HELPER_CONFIRM = "buttons/helper_confirm"
    UPGRADE_MORE = "buttons/upgrade_more"  # under a selected wall: starts picking more of its level
    # then: the words "Add Wall" under the +10 button (left) and the +1 one (only +1
    # when fewer than ten walls of that level are left). The words, not the
    # buttons' wall pictures: those look different at every wall level.
    ADD_WALL = "buttons/add_wall"
    # The Buildings & Heroes list's filter menu (the slider button left of its
    # title). The buttons light up yellow when on; the resource and type
    # ones aren't used yet (for upgrading other things later).
    LIST_FILTER = "buttons/list_filter"
    SORT_COST_MAX = "buttons/filter/cost_max"  # "Max" of Cost Max: dearest first
    SORT_COST_MIN = "buttons/filter/cost_min"  # "Min" of Cost Min: cheapest first
    FILTER_GOLD = "buttons/filter/gold"
    FILTER_ELIXIR = "buttons/filter/elixir"
    FILTER_DARK = "buttons/filter/dark"
    FILTER_ARMY = "buttons/filter/army"
    FILTER_DEFENSE = "buttons/filter/defense"
    FILTER_HERO = "buttons/filter/hero"
    FILTER_RESOURCE = "buttons/filter/resource"
    FILTER_NEW = "buttons/filter/new"
    FILTER_PERMANENT = "buttons/filter/permanent"
    FILTER_TROOPS = "buttons/filter/troops"  # the Army Upgrades tab's types
    FILTER_SPELLS = "buttons/filter/spells"
    FILTER_SIEGE = "buttons/filter/siege"
    # A list row's price icon (right of the number).
    COST_GOLD = "buttons/cost/gold"
    COST_ELIXIR = "buttons/cost/elixir"
    COST_DARK = "buttons/cost/dark"
    # Builder base
    BB_HOME_BOAT = "builder/home_boat"  # home village, bottom left: sails to the builder base
    BB_BUILDER_BOAT = "builder/builder_boat"  # builder base, top right: sails back
    BB_BOAT_MARKER = "builder/boat_marker"  # home village, a scenery whose boat looks different: the pin above it
    BB_BATTLE = "builder/battle"  # builder base Battle (crossed axes)
    BB_FIND_NOW = "builder/find_now"
    BB_SEARCH_CANCEL = "builder/search_cancel"
    BB_ATTACK_COOLDOWN = "builder/attack_cooldown"
    BB_BATTLE_STARTS = "builder/battle_starts"  # "Battle starts in:" before the first troop
    BB_BATTLE_ENDS = "builder/battle_ends"  # "Battle ends in:" once it started
    BB_RETURN_HOME = "builder/return_home"  # builder battle result
    BB_OKAY = "builder/okay"  # Star Bonus window after a builder battle
    BB_CHANGE_HEROES = "builder/change_heroes"  # the hero picker that opens from the hero card's swap button
    BB_HERO_MACHINE = "builder/hero_machine"  # the Battle Machine's card art
    BB_HERO_COPTER = "builder/hero_copter"  # the Battle Copter's card art
    BB_PEKKA = "builder/power_pekka"  # the Power P.E.K.K.A.'s card art, once she's on the field
    BB_SPEED = "builder/speed_1x"  # "1x" during a builder battle: tap for 4x
    BB_COLLECT_GOLD = "builder/collect_gold"  # bubbles over full builder base collectors
    BB_COLLECT_ELIXIR = "builder/collect_elixir"  # (the elixir cart's tag looks the same)
    BB_COLLECT_GEMS = "builder/collect_gems"  # the green gem over a full gem mine
    BB_CART_BUBBLE = "builder/cart_bubble"  # the frame of the bubble over the elixir cart, its icon cut out
    BB_CART_WORLD = "builder/cart_world"
    BB_CART_TITLE = "builder/cart_title"
    BB_CART_COLLECT = "builder/cart_collect"  # Collect in the Elixir Cart window
    BB_CLOCK_READY = "builder/clock_ready"  # the clock over the Clock Tower while its free boost is ready
    BB_CLOCK_FREE_BOOST = "builder/clock_free_boost"  # "Free Boost!" under the selected Clock Tower
    BB_FREE_BOOST_WINDOW = "builder/free_boost_window"  # title of the window it opens
    BB_FREE_BOOST_CONFIRM = "builder/free_boost_confirm"  # its green Boost (no price: free)
    BB_UPGRADE = "builder/upgrade"  # under a selected builder base building
    BB_UPGRADE_TITLE = "builder/upgrade_title"  # "Upgrade to level N?" window (price on a green button)
    BB_FILTER_GOLD = "builder/filter/gold"  # the Build list's filter menu, builder base resources
    BB_FILTER_ELIXIR = "builder/filter/elixir"
    BB_COST_GOLD = "builder/cost/gold"  # right of a builder base row's price
    BB_COST_ELIXIR = "builder/cost/elixir"
    LOOT_CART = "buttons/loot_cart"  # the "Collect" label over the loot cart
    LOOT_CART_COLLECT = "buttons/loot_cart_collect"  # the Collect button once it is selected
    CRAFT_STATION = "craft/station"  # directory: the Craft Event's anvil in the village (grass left out)
    CRAFT_EVENT = "craft/event"  # the Orders board's title, "Craft Event"
    CRAFT_ORDER = "craft/order"  # a free order's green Craft button: its word and arrow
    CRAFT_FULL = "craft/full"  # the red "!" by a full material's count on the board
    SNACK_BOX = "buttons/snack_box"  # the box left of Build: snacks and potions (a red number: some waiting)
    SNACK_USE = "buttons/snack_use"  # the green "Use" ribbon over a snack that can be used, in the box's strip
    SNACK_USE_WINDOW = "buttons/snack_use_window"  # the big green Use in a snack's window
    SNACK_CONFIRM_TITLE = "buttons/snack_confirm_title"  # "Use Magic Snack?": the game asking again after Use
    SNACK_CONFIRM_USE = "buttons/snack_confirm_use"  # the green Use beside Cancel under that question
    CASTLE_BADGE = "redact/castle_badge"  # your own Clan Castle's clan badge, village zoomed out (personal: kept out of git)
    CASTLE_LABEL = "buttons/castle_label"  # "Full!" or "Request" over the Clan Castle (the same in every clan)
    TREASURY = "buttons/treasury"  # under the selected Clan Castle
    TREASURY_BUBBLE = "buttons/treasury_bubble"
    TREASURY_TITLE = "buttons/treasury_title"  # the Treasury window's title
    TREASURY_COLLECT = "buttons/treasury_collect"  # its green Collect button
    TREASURY_CONFIRM = "buttons/treasury_confirm"  # "Collect Resources?", the question Collect asks
    TREASURY_OKAY = "buttons/treasury_okay"  # its green Okay
    GRAVESTONE = "collectors/gravestone"  # left by an attacker's troops: tapping one clears them all
    # Full-collector bubbles (one tap empties every collector of that kind)
    COLLECT_GOLD = "collectors/gold"
    COLLECT_ELIXIR = "collectors/elixir"
    COLLECT_DARK = "collectors/dark"
    TRY_AGAIN = "buttons/try_again"
    RELOAD = "buttons/reload"
    # "New Content: Builder needs a moment to add new game data to the village,
    # Chief. Choose Refresh to reload the game" (after Attack!, Nov 2026): its title and its Refresh
    NEW_CONTENT = "buttons/new_content"
    NEW_CONTENT_REFRESH = "buttons/new_content_refresh"
    LOGIN = "buttons/login"  # the game's start screen with no account logged in: "Log in with Supercell ID"
    RATE_TITLE = "buttons/rate_title"  # Google Play's "Rate Clash of Clans" dialog, over the game
    RATE_NEVER = "buttons/rate_never"  # its NEVER: it isn't asked again
    MAINTENANCE = "buttons/maintenance"  # the "Maintenance break" banner: the game can't be played meanwhile
    OKAY = "buttons/okay"
    STAR_BONUS_CLAIM = "buttons/star_bonus_claim"  # "Claim" on "Star Bonus received!" (Nov 2026; Okay before)
    DAILY_REWARD_CLAIM = "buttons/daily_reward_claim"  # "Claim" on "Daily Reward!" (Dec 2026: its X brings it back)
    REMOVE_ADS = "buttons/remove_ads"  # an ad's window, top right: its Okay opens the ad, its small X closes it
    # Clan (optional)
    REQUEST = "buttons/request"
    REQUEST_SEND = "buttons/request_send"
    OPEN_CHAT = "buttons/open_chat"
    CLOSE_CHAT = "buttons/close_chat"
    NO_CLAN = "buttons/no_clan"  # "Join A Clan" in the chat panel: not in a clan
    EDIT_ARMY = "buttons/edit_army"  # battle menu, bottom left: "Edit Army" (opens the army window)
    CASTLE_ROW = "buttons/castle_remove/castle_row"  # army window: the Clan Castle row's first icon (castle, troop)
    CASTLE_TRASH = "buttons/castle_remove/trash"  # the bin at that row's right (only while the castle holds something)
    CASTLE_REQUEST = "buttons/castle_remove/request"  # the army window's request button, free (a castle, a "+" bubble)
    REMOVE_TROOPS = "buttons/castle_remove/title"  # the bin's question: "Remove troops?" (its Okay removes them)
    CASTLE_EMPTY = "buttons/castle_remove/tap_to_edit"  # that row's "Tap to edit": the castle holds nothing, none asked for
    REQUEST_TRASH = "buttons/request_trash"  # the chat: the bin on a request of our own (deletes it, no question)
    DONATE = "buttons/donate"
    CONFIRM = "buttons/confirm"  # "Confirm" on notices such as "The Event has ended"
    GEM = "icons/gem"  # a gem: a Confirm window showing one is never pressed
    STORAGE_MAX = "icons/storage_max"  # "Max:" in the box a tapped resource bar opens
    STAR_BONUS_DONE = "icons/star_bonus_done"  # the green check on Battle: the day's Star Bonus received
    STAR_BONUS = "icons/star_bonus"  # a star of the Star Bonus strip above Battle (earned or not: see starbonus.py)
    # "Defensive Layout obstructed" after asking for a battle, and its Attack button
    LAYOUT_OBSTRUCTED = "buttons/layout_obstructed"
    OBSTRUCTED_ATTACK = "buttons/obstructed_attack"
    # "Unable to attack Village! Try again later." after Find a Match: the last battle,
    # left without surrendering, still runs on the server
    UNABLE_TO_ATTACK = "buttons/unable_to_attack"
    # That screen's Return Home (a portrait, its words on two lines): looked
    # for only once Unable to attack is seen, since the searching screen
    # shows a faded one that would pass for a lockout.
    LOCKOUT_RETURN_HOME = "buttons/lockout_return_home"
    # "Searching for opponents..." on the clouds: still looking for a base (the
    # lockout has its words there instead). Offline, it stays about a minute
    # before "Connection lost".
    SEARCHING = "buttons/searching"
    # ...shown in the battle menu instead: the regular card's "Attack available in:" countdown
    ATTACK_COOLDOWN = "buttons/attack_cooldown"
    # The village export (tasks/export.py): profile → Settings → More Settings → Data Export
    SETTINGS_TAB = "buttons/settings_tab"  # directory: the tab picked, or not
    MORE_SETTINGS = "buttons/more_settings"
    # Switching accounts (tasks/switch_account.py): that Settings tab's round arrows beside Supercell
    # ID's "Open", and the X at the top left of the Switch ID list it opens
    SWITCH_ACCOUNT = "buttons/switch_account"
    SWITCH_CLOSE = "buttons/switch_close"
    DATA_EXPORT = "buttons/data_export"  # "Export Village data in JSON format"
    EXPORT_COPY = "buttons/export_copy"  # its "Copy" (looked for in that row only)
    # Clan Capital raids (Raid Weekends)
    CAPITAL_BADGE = "capital/raid_badge"  # the sword on the red badge over the capital airship: raids left
    CAPITAL_COLLAPSE = "capital/collapse_bar"  # "<" at the end of the event buttons: folds them off the airship
    CAPITAL_AIRSHIP = "capital/airship"  # the capital airship's balloons (found without its badge)
    CAPITAL_START_RAID = "capital/start_raid"  # "Start Raid", bottom right of the capital before the raid began
    CAPITAL_NEXT_RAID = "capital/next_raid"  # "Next Raid" under the last raid's summary
    CAPITAL_RAID_MAP = "capital/raid_map"  # "Raid Map", bottom right of the capital
    CAPITAL_LEAVE_RAID = "capital/leave_raid"  # the airship "Map" button, bottom left of the raid map
    CAPITAL_RETURN_HOME = "capital/return_home"  # "Return Home", bottom left of the capital
    CAPITAL_DISTRICT_ATTACK = "capital/district_attack"  # red Attack under a picked district
    CAPITAL_ATTACK_NOW = "capital/attack_now"  # "Attack Now?" title
    CAPITAL_ATTACK_GO = "capital/attack_go"  # its Attack, green only with a full army
    CAPITAL_SURE_ATTACK = "capital/sure_attack"  # "Capital Gold storage is full. Attack anyway?"
    CAPITAL_NOT_MEMBER = "capital/not_member"  # "Only members who were in the Clan before the Raid Weekend..."
    CAPITAL_CARD_DIR = "capital/cards"  # capital/cards/<name>.png: the army editor's units, found in the troop bar too
    CAPITAL_BATTLE_HEAL = "capital/battle_heal"  # the heal spell's card in the raid's troop bar
    CAPITAL_RESULT_MAP = "capital/result_map"  # "Map" under a raid's result
    CAPITAL_EDIT_ARMY = "capital/edit_army"  # "Edit army" in the Attack Now window
    CAPITAL_ARMY_EDITOR = "capital/army_editor"  # "Change Capital Army", the army editor's title
    CAPITAL_ARMY_TRASH = "capital/army_trash"  # the editor's bin: empties the army
    CAPITAL_ARMY_SAVE = "capital/army_save"  # the editor's Save
    CAPITAL_ARMY_CANCEL = "capital/army_cancel"  # the editor's Cancel: the army as it was
    # Clan Games (tasks/clan_games.py)
    CG_ICON = "clan_games/icon"  # the bearded builder among the event buttons, bottom of the village
    CG_UNFOLD = "clan_games/unfold"  # ">" after the event buttons when they're folded away
    CG_CHOOSE = "clan_games/choose"  # "Choose" over the caravan while no challenge is going
    CG_TITLE = "clan_games/title"  # the "Clan Games" sign, top left of the board
    CG_CHALLENGES_TAB = "clan_games/challenges_tab"  # the board's "Challenges" tab
    CG_REWARDS_TAB = "clan_games/rewards_tab"  # its "Rewards" tab
    CG_MEDAL = "clan_games/medal"  # the medal after a challenge's points (in colour: it can be started)
    CG_GOING = "clan_games/going"  # the stopwatch on the challenge that's going
    CG_START = "clan_games/start"  # a challenge's "Start" (green; grey while another one goes)
    CG_TRASH = "clan_games/trash"  # the started challenge's "Trash"
    CG_TRASH_TITLE = "clan_games/trash_title"  # "Trash Challenge?" (then Okay)
    CG_CLOSE = "clan_games/close"  # the board's red X
    CG_NOTE = "clan_games/note"  # "Challenge Progress", on the note after a battle that helped the challenge
    CG_INFO = "clan_games/info"  # the "i" on a reward that's an item (Rewards tab)
    WAR_BUTTON = "war/button"  # the crossed swords of the war button, left of the home village
    WAR_RETURN_HOME = "war/return_home"  # "Return Home", bottom left of the war map
    WAR_BATTLE_DAY = "war/battle_day"  # "Battle Day" under the war's timer
    WAR_PREPARATION_DAY = "war/preparation_day"  # "Preparation Day" there, the day before
    WAR_SPECTATOR = "war/spectator"  # "War Spectator" under it: this account isn't in the war
    WAR_DONATE = "war/donate"  # "Donate" on the panel of a clan mate's base
    WAR_TO_ENEMY = "war/to_enemy"  # "Enemy" on the map's side button (the home map is showing)
    WAR_TO_HOME = "war/to_home"  # "Home" on it (the enemy map is showing)
    WAR_RECOMMENDED = "war/recommended"  # "Recommended target" under an enemy base
    WAR_ATTACK = "war/attack"  # "Attack!" on a base's panel
    WAR_SCOUT = "war/scout"  # "Scout" under it
    WAR_ARMY_ATTACK = "war/army_attack"  # "Attack!" on the war army's window (after a base's Attack!)
    WAR_CONFIRM_TITLE = "war/confirm_title"  # "Confirm Attack": "Proceeding will use one of your remaining attacks"
    WAR_CONFIRM_ATTACK = "war/confirm_attack"  # its green "Attack!"
    BAT_SPELL_CARD = "cards/bat_spell"  # the Bat Spell card's picture in the troop bar
    EARTHQUAKE_SPELL_CARD = "cards/earthquake_spell"  # the Earthquake Spell card's
    TOTEM_SPELL_CARD = "cards/totem_spell"  # the Totem Spell card's: cast with the troops, to tank for them
    WARDEN_CARD = "cards/grand_warden"  # the Grand Warden card's picture in the troop bar
    WARDEN_GROUND = "cards/warden_ground"  # his walk/fly picker: the boot on the Warden who walks
    WARDEN_AIR = "cards/warden_air"  # ...the cloud on the one who flies
    QUEEN_CARD = "cards/archer_queen"  # the Archer Queen card's (her face): she walks first
    CHAMPION_CARD = "cards/royal_champion"  # the Royal Champion card's (her face)
    HEALER_CARD = "cards/healer"  # the Healer card's: they follow the Queen on her walk
    INVISIBILITY_SPELL_CARD = "cards/invisibility_spell"  # the Invisibility Spell card's: hides the walker
    ROCKET_SPEAR = "cards/rocket_spear"  # the Rocket Spear over the Royal Champion's card, once she's down
    AIR_CARDS = "cards/air"  # air troops' card pictures (one per troop): the army is an air army
    BONUS_COOKIE = "cards/bonus_cookie"  # the temporary extra card in the C.O.O.K.I.E. event
    GROUND_CARDS = "cards/ground"  # ground troops' card pictures: the army is a ground army
    UNIT_CARDS = "cards/units"  # each troop's and spell's card picture, by name: troops and spells by role
    LURE_CARDS = "cards/lure"  # a cheap troop's card picture: one goes in first to pull out the Clan Castle
    AIR_DEFENSE = "buildings/air_defense"  # an enemy Air Defense, battle view zoomed out (a few turns per level)
    AIR_SWEEPER = "buildings/air_sweeper"  # an enemy Air Sweeper, battle view zoomed out (a few turns)
    WIZARD_TOWER = "buildings/wizard_tower"  # an enemy Wizard Tower, battle view zoomed out (one or more per level)
    CLAN_CASTLE = "buildings/clan_castle"  # an enemy Clan Castle, battle view zoomed out (one per level)
    DARK_DRILL = "buildings/dark_elixir_drill"  # enemy Dark Elixir Drills, battle view zoomed out (one per level)
    DARK_STORAGE = "buildings/dark_elixir_storage"  # enemy Dark Elixir Storages (one per level)
    LOOT_BUILDINGS = "buildings/loot"  # enemy storages, collectors, drills (any): troops go toward the loot
    DONATE_ITEM_DIR = "donate"  # donate/<unit slug>.png: units in the donate window
    DONATE_WINDOW = "buttons/donate_window"  # the donate window's "Donation Resource" title
    ARMY_CARDS = "army"  # army/<unit slug>.png: each unit's card art in the army window (My Army, its pickers, heroes' Select Hero)
    ARMY_BIN = "buttons/army_bin"  # My Army: the bin right of a troop, spell or siege row's label (lit while the row holds something)
    # Digit glyphs (directory, made with ``farmbot learn-digits``)
    LOOT_FONT = "fonts/loot"
