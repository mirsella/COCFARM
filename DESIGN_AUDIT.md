# COCFARM design audit: 40 laws of app design

The Windows app (`farmbot/gui.py`, the first-run tour in `farmbot/tour.py`) and the phone page
(`farmbot/web.py`) checked against 40 widely used design laws: the 29 Laws of UX (including the
Gestalt grouping laws), Nielsen's 10 usability heuristics and WCAG text contrast. Each was checked
on screenshots of every page and tab, in the light and the dark theme, and against the code.

**Result:** 36 pass as they were and 4 have been fixed on this branch.

## What changed

| Fix | Law | Before | After |
|---|---|---|---|
| Green and red account pills on the Farms page, light theme | 40 Contrast | 4.20:1 and 4.26:1 | 4.71:1 and 4.83:1 (a fainter fill on the light theme) |
| "Emulator open" pill, dark theme | 40 Contrast | 3.76:1 | 5.16:1 (a lighter blue for its text) |
| Grey notes on the phone page, light scheme | 40 Contrast | 4.40:1 on the page | 5.03:1 |
| "Switch accounts when full" (Farms page) had a bare switch | 4 Consistency, 26 Similarity | the only setting card without On / Off | On / Off like every other setting |

The pill fills now update when the theme changes (before, a pill kept the fill of the theme it was
made in). New tests: `test_pills_meet_wcag_aa_on_their_fill_in_both_themes` (test_gui.py) and
`test_grey_text_reads_at_wcag_aa_on_the_page_in_both_schemes` (test_web.py).

## Law by law

| # | Law | Verdict | Where it shows |
|---|---|---|---|
| 1 | Fitts's Law | Pass | Start and Pause stay in the title bar on every page (F5 and Esc too). Small buttons are 26 px or more, above the 24 px WCAG 2.2 minimum, which suits a mouse-driven desktop app. |
| 2 | Hick's Law | Pass | 8 pages, each with at most 6 tabs. Rarely used options are folded away (Where on a side, Deploy speeds), and technical settings are kept under Advanced. |
| 3 | Jakob's Law | Pass | Windows 11 Fluent controls, a navigation rail, and Follow Windows for the theme. |
| 4 | Miller's Law | Pass | At most 6 tabs a page. The Dashboard shows 3 resources and 3 counts. |
| 5 | Tesler's Law | Pass | The app takes on the complexity itself: suggested amounts follow the Town Hall, the bot reads the village data, and installed emulators are found. |
| 6 | Doherty Threshold | Pass | Settings save as soon as they are valid. A status pill and a line of text in the title bar always say what the bot is doing. |
| 7 | Aesthetic-Usability Effect | Pass | One card style throughout, and both themes are finished. |
| 8 | Peak-End Rule | Pass | Last attack shows what the base offered and what was gained, and alerts go out when an upgrade starts. |
| 9 | Serial Position Effect | Pass | The Dashboard is first in the rail and Advanced is last. Start sits in the top corner. |
| 10 | Von Restorff Effect | Pass | Start is the only filled accent button. The Farms page repeats it next to the farms it starts. |
| 11 | Zeigarnik Effect | Pass | The tour's step rail, the time left on each upgrade in the Builders card, and B.O.B's "1 of 4 done". |
| 12 | Goal-Gradient Effect | Pass | "Step 1 of 5" in the tour, plus B.O.B's progress. |
| 13 | Postel's Law | Pass | Amounts accept 500k, 1.5m or 1,500,000. |
| 14 | Occam's Razor | Pass | One switch for each habit, and one master switch ("Play like a person"). |
| 15 | Pareto Principle | Pass | What to farm is on the Dashboard; rare settings are under Advanced. |
| 16 | Parkinson's Law | Pass | Built-in attack setups for each Town Hall, "Pick these for the bot", and suggested amounts. |
| 17 | Cognitive Load | Pass | Every setting has a one-line explanation under it. |
| 18 | Chunking | Pass | Settings are grouped under headings (Deploying, While searching, Breaks…). |
| 19 | Choice Overload | Pass | Segmented choices have 2 to 4 options, and a sensible one is picked by default. |
| 20 | Mental Model | Pass | "Deploy from" is laid out like the map. The pages follow the game (Home village, Builder base, Wars & raids). |
| 21 | Working Memory | Pass | Like a person shows the time each habit costs next to the habit. Disabled options say why. |
| 22 | Selective Attention | Pass | Problems are shown in the warning colour with a button that fixes them. Nothing on screen looks like an ad. |
| 23 | Paradox of the Active User | Pass | The tour can be skipped and everything can be changed later. Each setting explains itself where it is. |
| 24 | Flow | Pass | No Save button and no modal steps while the bot runs. |
| 25 | Proximity | Pass | Each control sits on the card of the setting it belongs to. |
| 26 | Similarity | **Fixed** | Every setting switch now shows On / Off (see above). Each resource keeps the same colour everywhere. |
| 27 | Common Region | Pass | Every setting and every stat is in a card. |
| 28 | Uniform Connectedness | Pass | Coloured bars tie each number to its resource (gold, elixir, dark elixir). |
| 29 | Prägnanz | Pass | Plain rounded cards and pills, with no decoration. |
| 30 | Visibility of system status | Pass | The status pill, a headline, the Dashboard's live base and the step-by-step log. |
| 31 | Match the real world | Pass | The game's own words. A test keeps technical words out of every page but Advanced. |
| 32 | User control and freedom | Pass | Pause, and Esc twice to stop now. A History of share codes. Deleting asks first. |
| 33 | Consistency and standards | **Fixed** | See Similarity. |
| 34 | Error prevention | Pass | Start is disabled while a setting is invalid. Upgrade automatically is off by default, because it spends loot. |
| 35 | Recognition rather than recall | Pass | Every icon-only button has a tooltip. Values are shown, not just referred to. |
| 36 | Flexibility and efficiency | Pass | F5, Esc and Ctrl+1…8, plus saved setups and share codes. |
| 37 | Aesthetic and minimalist design | Pass | One explanation line per setting; longer notes are folded away. |
| 38 | Help users recover from errors | Pass | A setting's explanation turns into the error message, and problems come with a fix button. |
| 39 | Help and documentation | Pass | The Help tab, the tour and Discord in the title bar. |
| 40 | Accessibility: text contrast (WCAG AA 4.5:1) | **Fixed** | Three pills and the phone page's grey text (see above). Every text colour is now under test in both themes. |

## Not covered

- The running, attacking and problem states were checked in the code only, not on screen. They need
  a live run, and their chip colours are already under test.
- Dialogs (Share, Review, Army, What's new) and the Android app (its own repo).
- Screen reader behaviour.
