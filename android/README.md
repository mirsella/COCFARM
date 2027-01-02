# TwinHalls for Android

For a rooted phone (KernelSU) running Android 13 or newer. It's the same Python bot
as on a computer, packed into an app, and it needs no computer once it's installed.
It plays Clan Games, the home village and the Builder Base.

The app also shows the controls of a bot running on a computer (`farmbot run`
with `[device] mode = "phone"`).

**Supercell can ban accounts for automation.** This is an experimental build: watch
the first battle on your phone.

## Use it

1. Install the APK, grant **TwinHalls** superuser access in KernelSU, and allow it
   to display over other apps. The app says which of the two is still missing. Set
   the game's language to English.
2. Tap **Full farm**: Clash of Clans opens with the controls over it, and the bot
   plays.
3. Tap the status on the controls to open them, for this run's loot and the
   settings. The bot stands still while they're open, and folds them itself after
   a minute.

A finished run closes Clash and the controls, unless you're touching the game. Its
result stays as a notification. Turn **Close Clash when done** off to keep playing by
hand. A run you stop never closes the game. **Quick pass**, beside **Full farm**, uses
what's ready and gives your phone back: it opens the game, starts the upgrades it can pay
for in both villages, sends the helpers, takes the Clock Tower's free boost and closes
both, at any hour. It never attacks. It empties the collectors and the loot cart only when
no run has for 20 hours, and the Builder Base's collectors only when it goes there anyway.
It doesn't look at the Treasury or count storages. It goes by what the last run read, as long as your name still shows at the top left. It reads the village data
only the first time, after three days, or when it can't tell when something ends (an
upgrade you started by hand, say).

**Tournament attacks** is off on a fresh install. Turned on, every ranked attack left
is made before farming. Sign up for the tournament yourself.

**Daily Star Bonuses** is on by default. Choose **Home**, **Builder** or
**Both** under **Play in**. The bot finishes each
battle and checks for another available bonus after a claim. It skips battles
in a village that already has its bonus. If it can't read the count after
three tries, or the count stays the same for three battles, it stops and tells
you why. Daily runs skip random distractions between rounds. The configured
delay, breaks and pauses after a touch still apply.

**Home upgrades and helpers** is off on a fresh install. Turn it on to
choose existing buildings, lab research, pets and unlocked helpers.
Each Home visit tries buildings first, then research and pets, using the
resources on hand. All six regular builders can work. The Builder’s Apprentice and Lab Assistant can
stay assigned to the longest remaining jobs even when new upgrades are
off. Heroes, the Town Hall, walls, new placements and equipment are excluded.
The bot skips a job if it can't verify the free slot, name, resource or price.
Each run needs a fresh village export before it can spend or learn for an
account. Until the Home Star Bonus is complete, upgrades and conversions
leave enough gold for the configured matchmaking minimum.

With **Farm for idle Home builders after bonuses** on, the bot finishes the
selected bonuses first, then checks Home again. It farms extra only for
available Home builders, stopping when they're busy or both gold and elixir
are full (99%). It stops if it can't verify room or free builders. A free
lab or pet slot alone never prolongs the run.

**Collect Treasury at 80%** checks the Clan Castle for a resource at least
80% full that has room in Home storage. Collect moves everything that fits;
the rest stays protected. The bot checks again after upgrades and bonus claims.

**Alchemist: fullest to emptiest** runs after Home upgrades. It compares
the percentage filled in gold, elixir and dark elixir storage. The bot uses
the free daily conversion only if the village export shows an unlocked
Alchemist whose cooldown has ended. It limits the amount to available room
and stops short of reversing the two resources' order. It skips uncertain
prices, unreadable balances and paid buttons. It never hires or upgrades a
helper. Turn this option off under **Home upgrades and helpers** to keep
resources in their original form.

The run panel and History show totals for each village. These include battle
loot, collectors, carts, Treasury withdrawals and other measured rewards.
The Alchemist subtracts the input and adds the output. Upgrade spending
(including research and pets) and measured gold search fees appear separately.
Loot sums recent runs that recorded totals. Player input or unreadable
balances exclude that change; battle stars and damage still count. The CSV
keeps the original net battle changes. History keeps the whole run when
accounts change. Loot counts only the selected account's identified
results. The app lists an upgrade as paid only after reading the exact
resource debit. An uncertain payment pauses further spending for the run.

At TH15 and above, daily Home searches count only loot that fits. The
automatic target is 1.2M each of gold and elixir, or 2.4M combined plus
10,000 dark elixir, before boosts. With only dark elixir left to fill,
the bot spends up to four offers looking for it. It can take a little less
loot for an exposed Town Hall, especially with one star left, when it also
looks for exposed resource buildings. From opponent four, a loot boost can
add 25% to the gold and elixir the bot counts.

With one star left, 50% destruction is enough to finish the bonus. Even
with a well-protected Town Hall, the bot can take 90% of each useful loot
target from opponent three, 75% from opponent eight and 60% from opponent
sixteen. With more stars left, it can take 85% from opponent eight and 75%
from opponent sixteen. Manual minimums, ordinary farming and active Home
Clan Games challenges keep their usual filters.

For the Home bonus, an all-Electro Dragon army looks for a short approach to
the Town Hall with room for one dragon on each flank. Lightning targets Air
Defenses along that route. Donated Lightning continues where the first
card left off. The free C.O.O.K.I.E. troops join the dragons without
changing their approach. If the Town Hall is obscured or unfamiliar, the
bot uses the Air Defenses and the width of the deployment area to pick a side.

**Choose P.E.K.K.A. entry** is on by default for close Builder drops. When a
Power P.E.K.K.A. leads, the bot looks for a route to the Builder Hall or
O.T.T.O.'s Outpost that avoids Crushers, Mega Teslas and Giant Cannons.
On each stage, it checks the objective at the usual zoom and, if missing,
at the wider zoom. It uses the same scale for defenses and distances.
With at least four P.E.K.K.A.s, it tries a nearby flank and checks the first
drop there before sending a partner. Overcharge can fire near a key defense
before the troop reaches half health. In stage two, fresh reinforcements
lead wounded survivors. The bot can switch a wounded hero sooner if the
route exposes the Battle Machine to heavy ground defenses or the Battle
Copter to Firecrackers.
If it can't identify the objective or the game refuses the drop, it retries
from the configured corner. Turn the option off to use that corner every time.

To farm by storage instead, turn off **Daily Star Bonuses**. The bot then farms until
gold or elixir reaches **Stop at storage** (90% by default). Turn on **Earn
the Star Bonus first** to require both the storage target and the bonus.
It never spends gems.

The bot plays the Clan Games' challenges, never their rewards: once the games are over it
leaves the board alone, and you pick them yourself within the week.

With **Extra battles for the games** on, Clan Games challenges take priority
over either stopping rule. Leave it off for a short run. Trading in an active
challenge starts a ten-minute wait. An expired challenge can be discarded
immediately if trading is enabled. The bot checks for the red **Trash**
button and never buys extra time.

After a stop for full storages, **Continue** plays on until you press **Stop**: the
home village until its Star Bonus is earned, then the Builder Base. To stay in one
village, pick it at **Play in** first.

- Pulling down the notifications, opening another app or pressing **Pause** makes
  it wait. It carries on by itself once the game is back in front.
- Touching the game makes it wait too, until 10 seconds after your last touch.
- It closes the game for breaks, between 01:00 and 08:00, and below 20% battery or
  above 45 °C. If the screen went off meanwhile, it wakes the phone to carry on; a
  phone locked with a code has to be unlocked first (a notification says so).
- The controls show how long the run took, its battles, loot, average stars and Clan
  Games points. The app lists this for every run.
- **Close**, in the notification, or on the opened controls when no run is going, ends
  it. Only one bot plays at a time: a computer can't start one while the app's own is up (with
  `phone_panel = false` in its settings it doesn't check).
- If you set your own army as `army` under `[attack]` in its `farmbot.toml` (there's an
  example in it), it's put back each time a Clan Games challenge ends, before the next
  one is chosen. The bot never changes the army for a challenge itself.
- What isn't on the controls is in `files/cocfarm/farmbot.toml` in the app's data
  (it starts as `android/phone.toml`); logs are in `files/cocfarm/logs`. An update
  of the app keeps both, and adds settings that are new in it. Cloud backup
  excludes app files. Android device transfer copies only the run history.

## Results, planning and learning

**Loot** adds up the latest account's loot and battles from the last 30 runs,
rewards that land with a battle included. **History** keeps earlier versions' summaries and adds individual
results, search fees, purchases, collector income and Treasury transfers.
Builder damage spans both stages (up to 200%); an unread star count stays unknown.

The plan starts with the finish times in the village export. As the bot
visits the Build list, it reads prices and durations from the visible rows.
It assigns the next affordable job when each worker becomes available,
using your priorities to break ties. Builders, research and pets share the
same balance. A shortfall or unreadable duration stops the forecast for
that worker. The plan assumes no future loot or boosts and never authorizes
spending. Newly started jobs may need a fresh export to show their timers.

**To do** lists what's next in both villages, soonest first: each upgrade under way, with
the one planned after it, the Clock Tower's free boost and the two Star Bonuses. A row
fills up as its time passes, and turns gold once there's something to do. When an upgrade
ends, a notification says so and what comes next, with **Quick pass** (starts the next
upgrades and closes Clash) and **Full farm**, which comes first when the last run left too
little loot for any of them. Others say when the Clock Tower's boost is ready (**Boost
now** starts it, and any upgrades, and closes Clash) and when both villages have a Star
Bonus to earn. Android keeps the alarm, so neither the app nor Clash has to stay open.
Each kind has its own switch in Android's notification settings.

The times come from the village export of the last run: a boost or an upgrade started by
hand since then shows after the next run. With **Builder Base upgrades** on, the bot gives
work to that village's builders and Star Laboratory too, from its own loot: existing
buildings and troops, never its walls, heroes or hall. **Quick pass** sails there only
when the Clock Tower's boost is ready, when somebody is free and no run has tried since, or
six hours after one that had too little loot for them. The time a boost saves is counted.

**Loot** adds up the last 30 runs, and **History** lists them.

Star Bonus and ranked battles with ten Electro Dragons go in on the edge that faces the
Town Hall, away from the Air Defenses: Lightning on those first, then a dragon on each
flank, then the rest six seconds later. Without a clear Town Hall, the army goes in
where the settings say. The Grand Warden's Eternal Tome waits until the Town Hall has
woken with dragons round it; he uses it sooner if he's badly hurt, and after 35 seconds at
the latest. With two or more stars still to earn, the daily search passes over the first
bases that have five or more Inferno Towers, Scattershots, Monoliths and Eagle Artilleries
round their Town Hall. The Builder Base splits its Power P.E.K.K.A.s into two lanes.

Tap a Home village battle in **History** to see why it fell short of three stars, the plan
drawn on the base, and pictures of the battle with its damage. The last 40 battles are kept,
in `files/cocfarm/battles`.

After 24 comparable searches, useful loot per second can justify accepting
an earlier target. Explicit minimums still apply. Clan Games uses recorded
completion times and success rates for eligible challenges.

Pictures, touches and window checks go through one process that stays open as root
(`RootTool.java` and `farmbot/roottool.py`), which is several times as fast as starting
`screencap` or `input` each time. If it stops working, the bot goes back to those and
says so in its log.

It has played Clan Games, the home village and the Builder Base on a POCO F5.

## Build from source

With JDK 17 or later, Gradle 9.9, Android SDK 36 with its NDK, Python 3.10, and
Rust with its Android target and `cargo-ndk` (`rustup target add
aarch64-linux-android && cargo install cargo-ndk`) installed, run from the
repository root (`python.path=/path/to/python3.10` in `android/local.properties`
if it isn't on the PATH; `-Pabis=x86_64` builds for an emulator):

```sh
gradle -p android :app:assembleDebug :app:lintDebug
```

The signed debug APK is written to `android/app/build/outputs/apk/debug/app-debug.apk`.
For a non-debuggable build, run `gradle -p android :app:assembleRelease`.
Gradle writes an unsigned APK to `android/app/build/outputs/apk/release/`.
Use Android SDK `zipalign` before signing with `apksigner`. For an in-place
update, use the same signing key as the installed APK so Android can keep
settings and runs. Don't uninstall the existing app to work around
a signature mismatch unless you intend to erase its data.

OpenCV and its license notice are bundled in the APK. Screenshots are read on the
phone, their text by the bundled ML Kit recognizer; the app has no network access.

## Builder Base from a computer over USB

A small runner that plays only the Builder Base, for a physical `marble`. The image
processing happens on your computer. It needs neither the app nor root.

1. Install Android Platform Tools (`adb`) and [uv](https://docs.astral.sh/uv/).
2. Enable **USB debugging** on the phone, connect it with a data cable, and
   accept the debugging prompt. `adb devices -l` should list it as `device`.
3. Leave Clash of Clans open in English and landscape on Builder Base. If the
   app's bot is up, **Close** it.

Run from the repository root, first without any taps:

```sh
uv run --no-project --with opencv-python-headless python -m farmbot.marble_pc --check
uv run --no-project --with opencv-python-headless python -m farmbot.marble_pc --battles 1
```

Only an authorized USB connection to a physical `marble` is accepted. If more
than one USB device is connected, use `--serial SERIAL` with the value from
`adb devices -l`. To find and collect defense elixir instead, start on Builder
Base and use `--cart-only`. Press Ctrl+C to stop a run.
