# TwinHalls desktop reference

Adapted from the COCFARM desktop guide. Screenshots show the upstream interface.

## What it does

**Farming**
- ⚔️ **Farms the home village.** It finds bases with the loot you want, sends out every troop, hero and spell in your army, fires the heroes' abilities, and comes home. It can activate your **super troops** before a battle, paying with dark elixir.
- 🎯 **Deploys right at the red line.** Troops land just outside the red line, or just outside the buildings where it can't be seen, not out at the map's edge.
- 🏰 **Fits your Town Hall.** The loot a base must have follows suggested amounts for your Town Hall, rising as it goes up (see them all in a table, or type your own). What you haven't unlocked yet is greyed out, and your village (from the game's Data Export) is a click away.
- 📦 **Knows when to stop.** A battle ends early once your storages are full, and the loot cart is left alone while they are.
- 🛠️ **Farms the builder base.** It plays both stages of builder battles with your hero and troops (an all **Night Witch** army works best), fires the hero's ability when it's charged, and uses the **Clock Tower**'s free boost.
- 🔄 **Switches between villages for you.** With **Auto switch** on, it farms one village until its storages are full, then moves to the other.
- 🏰 **Raids the Clan Capital (beta).** On Raid Weekends it uses every raid attack with the capital army you set in the game. Super Miners get Healing spells just ahead of where they're digging, and Lightning goes on the defences in their way.

**Looking after your village**
- 💰 **Collects everything.** Resources, the loot cart, and in the builder base the gem mine and the elixir cart.
- 🧱 **Spends your spare loot (if you turn it on).** It upgrades as many walls as the spare covers, all at once. When a storage is full it starts the dearest upgrades it can pay for: buildings and heroes in the order you pick, research and pets. It also **upgrades the Town Hall**, **builds new buildings** as they unlock, and clears gravestones. This works in both villages and never uses gems.
- 🤝 **Helps your clan.** It fills donation requests with troops and spells suited to each requester's Clan Castle level, and requests troops for you.

**Running it**
- 👥 **Farms several accounts at once (beta).** Switch on a farm for each emulator instance (LDPlayer, MuMu or BlueStacks, mixed as you like), all from one page. Each account keeps its own settings, picked by the player name in the game, and one account is never farmed twice. Farms sharing a port are moved off it by themselves.
- ⏰ **Plays when you want.** You pick the hours, a daily attack range and random breaks, so it plays more like a person.
- 🛟 **Recovers by itself.** If the game gets stuck it restarts it, and if the emulator stops answering it restarts that too. A farm that stops anyway **starts again by itself** after a wait, maintenance breaks are waited out, and an extra (builder base, Clan Capital, upgrades) that keeps failing is paused instead of stopping the farm. A game that isn't in English is named rather than reported as stuck.
- 📱 **Sets up the emulator the same way every time.** Screen size, CPU, memory, frame rate and phone model are set by itself, ads over the game are switched off, and the emulator is muted (with a switch to turn it off).
- 🧑 **Plays like a person.** Switch on habits one by one (taps around a button, varied pauses and swipes, a battle rhythm of its own) and see in a table how much time each adds.
- 📊 **Tracks your loot.** The History page shows every attack and what you gained.
- 🔔 **Sends Discord alerts.** You'll hear when storage is full, when it stops (with a summary of the run), and get a daily summary.
- The Windows build adds itself to the Start menu and Installed apps. This fork leaves GitHub updates off by default.

## Get started

Run `pip install -e .` and `farmbot gui` from a checkout with the native
library built. The engine still uses the original settings and filenames.
Use **Settings → Help** to inspect what it sees and copy a diagnostic report.

### Tested emulators

Home village and builder base attacks were tested live on each of these (COCFARM 0.6.0):

| Emulator | Version | Android |
|---|---|---|
| BlueStacks 5 | 5.22.110.1028 (Pie 64-bit) | 9 |
| LDPlayer 9 | 9.5.25.0 | 9 |
| LDPlayer 14 | 14.0.29.2 | 14 |
| MuMu Player | 6.8.9.0 (COCFARM 0.9.0) | 15 |

BlueStacks, LDPlayer and MuMu Player can all run side by side.
TwinHalls sets the emulator's screen (860 × 672), CPU cores, memory, frame rate and phone model (a OnePlus 10 Pro) by itself,
and mutes it; you can turn that off under **Settings → Emulator → More emulator options**.

### Several accounts at once (beta)

Each farm plays one emulator instance and keeps to the account signed in there. Farms can mix
emulators: LDPlayer, MuMu Player and BlueStacks side by side. All of them run from the **Farms** page, which
opens from the account at the bottom left of the side bar:

1. **Farms** lists every emulator instance on this PC. Switch one on and it becomes a farm. To make another
   instance, press **New instance** and pick an emulator. On LDPlayer and MuMu, it copies the last farm's
   instance, game included. On BlueStacks, TwinHalls opens the **Multi-Instance Manager**: clone an instance
   there, and TwinHalls adds the farm once it appears. The bin on an instance's row deletes it from the
   emulator, after asking (an emulator's first instance is never deleted). Instances of other emulators show
   under **Other emulator instances**, ready to switch on.
2. The copy is signed in to the same account. Open it once and switch to another account with Supercell ID.
   It stays on that account from then on.
3. Pick the farms to run with their switches, then press **Start**. **Stop** switches them all off, each after
   its current step. While farms run, a switch starts or stops its own farm too. A farm finds its account's
   profile by the player name it sees.

**View** shows a farm in the main window. Every farm keeps farming while another one is shown. The small
square button opens a farm in a window of its own; closing that window switches the farm off. Each instance
needs about 2 CPU cores and 4 GB of memory.

## A quick look

| Farms | Home village: loot to look for |
|---|---|
| ![Farms page](readme/farms.png) | ![Home village settings](readme/home_village.png) |
| Every emulator instance on this PC, one switch each. | Loot minimums for your Town Hall, with a table of every Town Hall's suggested amounts. |

| Home village: attacking | Home village: upgrades |
|---|---|
| ![Attack settings](readme/attacking.png) | ![Upgrade settings](readme/upgrades.png) |
| Troops, spells, heroes and super troops. | Walls, buildings, heroes, research and the Town Hall. |

| Raid Weekend | Builder base |
|---|---|
| ![Raid Weekend settings](readme/raid_weekend.png) | ![Builder base settings](readme/builder_base.png) |
| Clan Capital raids, with heals and Lightning for Super Miners. | How builder battles are played. |

| History | How it plays: hours and breaks |
|---|---|
| ![History page](readme/history.png) | ![Hours and breaks](readme/when_to_play.png) |
| Every attack, daily totals, and a chart you can hover for exact numbers. | Playing hours and breaks; the next tab says when to stop. |

| Like a person | Alerts |
|---|---|
| ![Like a person page](readme/like_a_person.png) | ![Discord alerts](readme/alerts.png) |
| Human habits, and the time each one adds. | Discord alerts for full storages, stops and a daily summary. |

![Setup page](readme/setup.png)

## Tips

- **Spending loot is off by default:** turn on walls and upgrades under
  **Home village → Upgrades** (and **Builder base → Upgrades**), and set how much to keep.
- **Super troops:** switch on **Activate super troops** under **Home village → Army**.
  It pays 25,000 dark elixir for each, and never uses a Super Potion or gems.
- **Builder base army:** train only Night Witches.
- **Spells:** by default it casts only **Bat Spells**, all at once on one spot: the middle of the base,
  or a random spot near the middle each battle. Pick **Auto** for all of them under
  **Home village → Army → Spell options → Spells to cast**.
- **Check what the bot sees:** scout a base in the game, then press
  **What the bot sees** under **Settings → Help**.
- **Can't find a setting?** Type a word of it in **Find a setting**, at the top of the side bar.
- **Keyboard shortcuts:** F5 starts, Esc pauses, Ctrl+F finds a setting, and Ctrl+1 to Ctrl+8 switch pages.

### Removing Home village obstacles

Start with **Remove obstacles** off under **Home village → Collecting**.
The current detector needs English game titles and the standard 860 × 672
emulator view that TwinHalls normalizes to 1177 × 920.

1. With the bot stopped, zoom out on the Home map. In **Settings → Pictures**,
   select the map entry for an ordinary obstacle, press **Take screenshot**,
   draw a tight crop around the object, enter a variant name, and press **Save picture**.
   Add a variant for each appearance you want the bot to recognize.
2. Select an ordinary obstacle in the game without pressing Remove. Save its
   full selected title in the matching title entry. Also save the shared
   **Remove button**, **Gold removal cost icon**, and **Elixir removal cost icon**
   from their selected panels. Use just the button or icon in each crop.
3. Expand **Remove obstacles**, choose the types you want, and turn it on.
   A type with missing pictures is skipped. The bot removes at most one per
   Home round, keeping the configured matchmaking gold and wall elixir reserves.
   The detector is designed for ordinary obstacles. Seasonal decorations can
   look similar and are outside the supported set.

Obstacle pictures go in `templates/obstacles/`. Templates in that folder can
be tracked in Git and are included in Windows builds when present. Use
**Settings → Pictures** to add any missing pictures.

### The Craft Event

While the Crafting Station is in the village (the event, each December), the
bot opens its Orders board every few hours. Once a material shows it's full
(the red "!" by its count), it crafts every free order the materials allow in
that one visit. It never taps Refresh (gems), Trade, the Craft Pass or the
paid order. Turn it off with **Craft Event orders** (Home village).

## Something went wrong?

The Dashboard tells you what happened in plain words, with a button to fix it.
If the game gets stuck, TwinHalls restarts it by itself, and restarts the emulator if needed
(up to three times). After three failed rounds in a row, it stops, says why, and starts
again by itself after a wait (unless you pressed Stop or it isn't signed in).
For more detail, check `logs/farmbot.log` and the screenshots in `screens/errors/` (`instances/<farm>/screens/errors/` for farms after the first)
in the working folder.

<details>
<summary><b>For developers</b></summary>

TwinHalls is written in Python. It controls the emulator over ADB, reads the
screen with OpenCV, and has a [PySide6](https://doc.qt.io/qtforpython-6/) +
[Fluent Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets) window.
Every setting is listed in [`farmbot.example.toml`](farmbot.example.toml).

```sh
pip install -e .
farmbot gui         # the window
farmbot run         # farm without the window
farmbot devices     # list emulator instances and their ADB ports
farmbot inspect     # show the loot, troop cards and deploy points it sees
farmbot pictures    # list the button pictures and which are missing
```

</details>
