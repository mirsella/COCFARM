# COCFARM for Android

For a rooted phone (KernelSU) running Android 13 or newer. It's the same Python bot
as on a computer, packed into an app, and it needs no computer once it's installed.
It plays Clan Games, the home village and the Builder Base.

The app also shows the controls of a bot running on a computer (`farmbot run`
with `[device] mode = "phone"`).

**Supercell can ban accounts for automation.** This is an experimental build: watch
the first battle on your phone.

## Use it

1. Install the APK, grant **COCFARM** superuser access in KernelSU, and allow it
   to display over other apps. The app says which of the two is still missing. Set
   the game's language to English.
2. Tap **Start**: Clash of Clans opens with the controls over it, and the bot
   plays.
3. Tap the status on the controls to open them, for this run's loot and the
   settings. The bot stands still while they're open, and folds them itself after
   a minute.

It plays a Clan Games challenge that's already going first, then the home
village, then the Builder Base. A village is done when its gold or elixir is 90%
full; **Earn the Star Bonus first** on the controls has it wait for that too. With
both villages done, the bot stops. It never spends gems.

With **Extra battles for the games** on, Clan Games challenges come before full
storages: the bot plays on until your score reaches its goal, then stops as above.
After trading a challenge in, it waits the 10 minutes until the next one can start.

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
  of the app keeps both, and adds settings that are new in it. Android's backup takes
  only the list of runs.

It has played Clan Games, the home village and the Builder Base on a POCO F5. It's
slower there than from a computer.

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
