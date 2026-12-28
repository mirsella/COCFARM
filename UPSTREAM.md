# Updating TwinHalls from COCFARM

Keep `upstream` pointing at `https://github.com/BilinP/COCFARM.git` and
`origin` at the fork. The 1.16 integration includes `02aabe5`. Keeping its
ancestry lets Git show exactly which changes are new. Upstream often has
useful fixes for recognition after a game update, match searches, Clan Games
and recovery. A desktop launcher or installer change may have little impact
on the phone.

## Review first

From the fork branch you intend to update:

```sh
git remote -v
git fetch upstream main
git rev-list --left-right --count HEAD...upstream/main
git log --oneline HEAD..upstream/main
git diff --stat HEAD...upstream/main -- farmbot tests templates
```

The right count is the number of upstream commits still missing. At zero,
stop. Otherwise read the relevant commits, including changes to defaults,
templates, dependencies and migrations. Compare game versions and supported
platforms. Record the upstream SHA you tested.

## Integrate on a temporary branch

Start from a committed, clean fork tip. A new worktree **does not carry
uncommitted changes**. Keep the existing checkout and its private settings
in place. Choose an unused branch name and path:

```sh
git worktree add -b integrate/upstream ../TwinHalls-integration HEAD
cd ../TwinHalls-integration
git merge --no-ff --no-commit upstream/main
```

Inspect conflicts individually. Keep the shared algorithms and fixes that
apply to both platforms. Put phone policy, payment verification, forecasting
and learning in `farmbot/mobile/`. Keep the original task names available
when upstream splits files into `*parts`. Call the task's public attribute
at runtime where tests or adapters replace it. Keep hardware, touch, low
battery, heat and end-of-battle checks ahead of any new inputs.

Preserve the GPL notices and attribution, TwinHalls branding,
`org.cocfarm.marble`, signing key, private paths, settings, armies and run
history. Keep the phone offline and automatic upstream updates and recovery
downloads disabled. Recheck that no paid helper, gem action or excluded job
has become eligible. Review new defaults against a copy of an existing
profile, including the zero-reserve and daily bonus settings.

## Verify before adopting

Run from the integration checkout, using its own build directories and
virtual environment. Follow [Android build instructions](android/README.md#build-from-source)
for SDK and signing prerequisites. For example:

```sh
git diff --cached --check
python -m pytest tests/test_mobile.py tests/test_alchemist.py tests/test_upgrade_order.py tests/test_phone.py tests/test_onphone.py tests/test_builder.py tests/test_clan_games.py tests/test_flow.py
gradle --offline --no-daemon -p android :app:assembleRelease -Pabis=arm64-v8a
```

Run affected desktop tests and replay saved screens locally. Check a signed
in-place update on an isolated emulator with sample history. Compare failures
with the same upstream revision on the same host. If the merge is unsuitable,
use `git merge --abort` in the temporary worktree before committing. Otherwise
review and commit the merge there, then fast-forward the original fork branch
to the tested integration commit when ready.

Prefer a merge for shared history. Rebase only unpublished local patches
when that simplifies review. Never force-push a rewritten shared branch.
Fetching code on a development machine does not install it on a device.
