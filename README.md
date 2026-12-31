# TwinHalls

TwinHalls plays the Home Village and Builder Base on a rooted Android phone.
It reads the screen locally, finishes available Star Bonuses and shows what
each run earned. You can let it fund idle Home builders after both bonuses.

**Automation violates Supercell’s Terms of Service and can result in a permanent
ban.** TwinHalls is independent of Supercell. Clash of Clans is a trademark of
Supercell Oy.

## Android

1. Follow the [build and installation guide](android/README.md#build-from-source).
   Use Android 13 or later, grant root and overlay access, and set the game to
   English. This fork has no verified public APK feed. Update checks and online
   recovery downloads default to off.
2. Tap **Full farm** and watch the first run. Touching the screen pauses the bot.
   The controls let you change villages, daily goals and optional Home jobs.
3. Open **Upgrades** for who is free and what comes next, **Loot** for measurable
   battle results, or **History** for individual runs.

The package remains `org.cocfarm.marble`. Use the same signing key for an
in-place update so Android keeps your settings, armies and run history.
Recognition, learning and reports work offline. The game itself needs a
connection. See [phone controls and safeguards](android/README.md#use-it).

## Troubleshooting and development

For help with this fork, use the maintainer who supplied your build. Include
the app version, device resolution and the failing step. Remove account names,
tags and private screenshots before sharing a report. On the desktop, the
title-bar help button opens local diagnostics.

- [Desktop engine and emulator reference](DESKTOP.md)
- [Keeping the shared engine up to date](UPSTREAM.md)
- [Example desktop settings](farmbot.example.toml)

## Credits and license

TwinHalls builds on [BilinP/COCFARM](https://github.com/BilinP/COCFARM)
and the COCFARM Android project. Their contributors retain copyright in
their work. The upstream project maintains its own releases and support.

This fork is free software under the [GNU GPL version 3 or later](LICENSE).
See [third-party notices](THIRD_PARTY_NOTICES.md) for bundled libraries and
their licenses.
