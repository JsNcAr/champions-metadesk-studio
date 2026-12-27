# Changelog

All notable changes to Champions MetaDesk Studio. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Add entries under **Unreleased** in the same PR as the change; that section becomes
the next release's description. See [docs/releasing.md](docs/releasing.md#writing-the-release-description)
for the headings and style.

## [Unreleased]

### Breaking changes

- **Running from source or `pip install` now needs Python 3.14 or newer.** The downloads include
  their own Python, so nothing changes there.

### Changed

- The downloads now run on Python 3.14 (they ran 3.12), built with Flet 0.86.

### Fixed

- **Sprites could fail to load on Python 3.14** when running from source.

## [0.9.0] - 2026-12-26

### Fixed

- **The team library could miss a change** made while it was still being read.
- **Closing the window right after a sync no longer logs an error.**
- **Meta could show results for the wrong filters.** Changing a filter while the list was still
  loading could leave the old teams on screen as if they matched.
- **Top teams ignored a filter changed while it was loading.** It now recalculates.
- **Calc opponents could load without their tournament set** if picked while the sets were still
  being calculated.

### Performance

- Meta's Top teams loads in about a quarter of the time: each lineup's teams and item spread
  are now loaded when you open its card or use one of its buttons.
- **Tournament sets are ready about twice as fast** on a large tournament database, and are now
  worked out during the sync instead of when you first open a slot or the calculator.

## [0.8.0] - 2026-12-25

### Added

- **Regulation M-D.** Pokémon Champions v1.3.0's species, Mega Evolutions (Mega Heatran, Mega
  Latias, Mega Latios, and Curly/Droopy/Stretchy Mega Tatsugiri), held items (`Choice Band`,
  `Choice Specs`, `Assault Vest`, `Weakness Policy`, `Flame Orb`, `Toxic Orb`, `Adrenaline Orb`,
  `Mirror Herb` and the four new Mega Stones), moves and damage-calculator mechanics (`Special
  Order`, `Toxic Boost`, `Transistor`, `Dragon's Maw`, `Download`, `Slow Start`, `Storm Drain`,
  `Dragon Energy`, `Crush Grip`, `Order Up`, and the persistent Flash Fire side boost) are now
  supported, and **Regulation M-D** is the new default across formats, tournament sync, Box
  usage sorting, and Calc.
- **Install help with every release.** Each GitHub release now ends with an Installing
  section that explains the Windows and macOS first-launch warnings (the builds aren't
  code-signed yet), and lists the archives' checksums in `SHA256SUMS.txt`. The release
  workflow is ready to sign and notarize as soon as signing credentials are added.
- **New-version notice.** Once a day the app asks GitHub whether a newer release is out and
  says so once, with a Download link to the release page; Settings › About shows the
  latest version, has Check now, and a switch to turn the daily check off. Nothing is
  downloaded or installed by the app.
- **Backup & restore** in Settings. Back up now saves one zip with your box, teams, plans,
  rival presets, formats and settings (to Downloads in a downloaded build). Restore… lists
  the backups it finds or takes a path, checks the backup, and replaces your data the next
  time the app starts, after saving the current data to the `backups` folder. The app also
  saves a copy there before a new version upgrades your data, keeping the newest five.

### Changed

- **The app has its own logo.** A crimson tile with a split disc: the two sides of a matchup, with the hit
  that lands first. It replaces the Poké Ball icon at the top of the menu rail, and it's the icon of the
  Windows, macOS and Linux builds, the browser tab in the web version and an installed web app. The
  masters, lockups and a short usage guide are in `assets/brand/`. On Linux the desktop app runs Flet's client under
  its own app ID and installs a hidden desktop entry and the icon in your user folder, which is how GNOME, KDE
  and other desktops pick the dock icon; other Flet apps keep theirs.
- **Native desktop apps.** The Windows, macOS and Linux downloads are now built with `flet build`:
  each is a real app with its own name, icon and identity, and starts without unpacking anything
  into `~/.flet`. On macOS the signature covers the whole app. The Windows download is now a
  folder (run `champions-metadesk.exe` inside it); the Linux archive includes an `install.sh` that
  adds a menu entry. Your data stays where it was.

### Fixed

- **Player names on Asian Premier Ball League and Victory Road events.** Events that list
  players without a parenthesized handle (such as Singapore, Taiwan, Malaysia and Hong Kong
  Premier Ball Leagues, plus players with single-letter handles or two-column Grand Challenge
  tables) now extract the player's real name instead of `"Unknown Player"`, and existing
  `"Unknown Player"` rows are repaired in-place without re-downloading their team pastes.
- **Redacted tournament decklists no longer break Calc's opponent sweep.** Closed-teamsheet
  entries from Limitless (`x Nature`, `@ x`, `- x`, `No Item`) and typo/non-English natures
  are now cleaned on sync, during database upgrade and in Calc presets, and background worker
  callbacks after closing the window no longer print un-awaited coroutine warnings.
- **Downloaded builds keep your data in your user folder.** On Windows and Linux the app kept
  its database, preferences and sprites in whatever folder it was started from, so a
  different shortcut showed an empty app, and a read-only folder (such as Program Files)
  stopped it from saving at all. It now uses `%LOCALAPPDATA%\Champions MetaDesk Studio` on
  Windows and `~/.local/share/champions-metadesk-studio` on Linux (macOS already used
  Application Support). The first launch copies your existing data over and leaves the old
  files in place. Running from source still uses the working directory.
- **A log file for bug reports.** Warnings, failed syncs and crashes are now written to
  `logs/app.log` in the data folder (rotated, at most about 4 MB) instead of a console a
  downloaded build doesn't have. A background task that fails is logged with its traceback,
  and so is a crash in any thread. Settings › About shows the data folder and the log file,
  each with a button that opens the folder. Nothing is sent anywhere.
- **The app identifies itself to the sites it reads.** Victory Road requests were sent with a
  Chrome browser User-Agent; every request (Victory Road, Limitless, Pokepast, VRPaste,
  Showdown, PokéAPI, sprites) now sends `ChampionsMetaDeskStudio/<version>` with a link to
  this repository, so site owners can see what is calling them and who to contact.
- Box exports from a downloaded build are saved to your Downloads folder, and the message
  shows the full path, instead of the folder the app was started from.

## [0.7.0] - 2026-10-15

### Added
- **Plans.** A new view (Ctrl+5) for each of your teams' matchup plans against common meta
  teams, like the matchup section of a team report. The app runs the calcs; the plan is
  yours to write.
  - A plan holds the opposing six as its own copy (Mega forms resolved from held stones), a
    difficulty from Very easy to Very hard, the two you lead with and the two you keep in the
    back, a game plan written one step per line, and a note on each of their Pokémon.
  - A matchup grid puts your six against theirs under the plan's own field (Doubles or
    Singles, weather, terrain, Trick Room, each side's Tailwind and Stealth Rock): your best
    hit and theirs, who moves first and the Crushed/Threat/… class in each cell, the KO text
    on hover. Click a cell to open both in Calc with that field.
  - Pinned calcs keep the exact calc you want to remember, boosts, HP and field included,
    and recompute every time: a side that follows your team member or their Pokémon takes
    its current set, so the line stays right after you change a spread. Pin from Calc
    (the new Pin to plan… button, which pins the open move card) or right-click a grid cell.
  - Add a plan from Meta (Add to plan… on a Top teams lineup, on one team of its group or on
    an Events team), from Calc's rival menu, from one of your rival presets, or from a paste
    or Poképaste link. It asks which of your teams the plan is for.
  - Battle flow: for each lead pair they might show (plus "Any other lead"), what you do
    turn by turn: each of your two Pokémon picks a move and target, a switch, or Mega
    Evolution, and who is on the field next turn follows. Each attack shows its damage and
    KO chance under the plan's field; click it to open in Calc or pin it. One level of
    "If…" branches covers the game going wrong ("If Tyranitar is KO'd after T1 → bring
    Incineroar") with their own turns. Problems (a member that left the team, a move no
    longer in the moveset, a second Mega) show as warning chips.
  - Copy a plan, or every plan of a team, as Markdown: difficulty, Lead/Back, the game plan
    and battle flow as bullets, threat notes and the key calcs.
  - Edit as paste… replaces their sets; threat notes, pinned calcs and the battle flow
    follow each Pokémon that stays, even when the paste lists it in another slot.
  - Duplicating a team copies its plans; deleting it deletes them. Lead and Back follow the
    Pokémon, so reordering the team keeps them.

### Fixed
- **Warning messages showed nothing.** A warning toast ("None of this lineup's Pokémon are
  in the species catalogue", "This slot cannot be calculated"…) raised an error instead of
  appearing, in Box, Teams and Meta.

## [0.6.0] - 2026-09-29

### Added
- **Meta › Top teams.** A second tab beside Events, ranking tournament teams by lineup: two
  teams count as the same when they field the same six Pokémon and the same Mega Evolutions
  (a Choice Scarf and a Life Orb Tyranitar are one team; a Mega Tyranitar is another). Each
  row shows usage share, team count, best finish, top-cut rate and a 30-day trend arrow;
  expanding it shows each slot's most used item, ability, nature and moves (in italics, with
  their share, to read as "most common" rather than a fixed build) and the teams behind it —
  each with its own tournament name, and a Preview of that one player's own set alongside
  Import and Save as rival. Import
  loads the group's most common set through the usual import flow, Save as rival adds it as
  a rival preset, and the ⋮ menu offers a damage calc against any member or the raw Showdown
  text. Shares Meta's filter bar and Box filtering; only lineups with at least two teams are
  listed (one-offs still count toward the total).

### Fixed
- **Top teams no longer flashes the Events list.** A background tournament sync finishing
  while on the Top teams tab used to reach for the Events-only reload, briefly making the
  (empty or stale) events list or grid visible underneath it. The sync's "new teams" banner
  and its Refresh action now target whichever tab is actually on screen.
- **The regulation filter now works from a straight landing on Top teams.** Its dropdown
  options were only ever fetched by an Events reload, so a session remembering Top teams as
  the active tab left it stuck on "All regulations" — unpickable — until a visit to Events
  happened to run. It's now filled as soon as Meta opens, regardless of the active tab.
- **Some official Pokémon Champions Megas showed no sprite.** Showdown's icon sprite set is
  hand-drawn and lags behind newly added forms (Raichu-Mega-Y, Staraptor-Mega and others),
  so those requests 404'd with nothing to fall back to. A failed sprite download now
  automatically retries Showdown's `ani` directory (already has a static render for most of
  these) and self-heals the local cache from the next launch — no hard-coded species list,
  so it also covers whichever new Mega Champions adds next.
- **Mega sprites in Top teams are now actually cached.** Tournament rosters store the base
  species, so neither the startup prefetch (box only) nor Settings › Pre-cache ever asked
  for the Mega forms Top teams draws. Both now also cache tournament species and every
  legal Mega form.
- **Pre-cache no longer looks stuck.** A sprite found nowhere was re-queued on every click,
  so the toast repeated the same "Pre-caching 7 sprites" forever. It is now tried once per
  launch and reported as unavailable, the toast says when downloads show up (the next
  launch), and a long status line wraps instead of pushing the button off the card.

## [0.5.0] - 2026-09-28

### Added
- **Calc benchmarks.** An open move card, and the Build tab for the best move, say how many
  stat points a guaranteed OHKO or 2HKO needs (the lowest roll) and how many HP and defence
  points the other side needs to survive one or two hits (the highest roll), with the field,
  items and stages as set. Apply sets them, with Undo.
- **Spread moves on one target.** In Doubles a spread move's card says it hits two targets
  (×0.75 each); a click on that chip calculates it on a single target, for when one foe is
  left. The opponents list and the ratings always use two targets.

### Changed
- **The calculator is laid out as a versus screen.** Your team and the rival team share one
  line, each on its own card over its Pokémon's column (green for yours, red for the rival's,
  "VS" between them), each member tinted by its matchup (click: load on its side, right-click: the other side). A one-line field bar
  follows, then the two Pokémon side by side, now about 490 px wide each instead of 360, so
  damage and KO text are no longer cut. The two stay side by side on laptop-sized windows
  instead of stacking below 1280 px, and at 1440×900 both show all four moves without
  scrolling.
  - Each Pokémon has a fixed header (sprite, form, types, speed, ability, item, HP) and three
    tabs: Moves, Build (nature, stat points and a small radar) and Stages (the tab counts
    what is set). Alt+1 / 2 / 3 switch both columns; the search opens from the name (Ctrl+F).
  - The field bar shows only what is set: Singles/Doubles, then Weather, Terrain and Rooms
    menus. Weather or terrain set by an ability names it. Each side's conditions sit in that
    side's column above the tabs: **Tailwind** and **Helping Hand** (Doubles) are one-click
    toggles, the rest (screens, Protect, hazards…) are added with + Condition.
  - Opponents, the rival team's details and the Box share one narrow side panel (300 px) with
    tabs; it closes from its header or Ctrl+\ and starts closed on narrower windows. The
    opponents' controls take two short lines: search with a menu for the sort and tournament
    sets, and the classes (Threat, Wall…) as coloured count pills.
  - Opponent and rival cards show each side's best hit as a small damage gauge instead of a
    line of text: → your move in teal, ← theirs in orange (brighter the harder it hits), a
    bar with a tick at half the HP, and "58–68%", "90%+" (a KO on the high rolls) or "OHKO".
    The speed sits beside the name.
  - The team rows scale with the window: the sprites shrink, then the pickers, so all six
    members always show; when even that is too tight the two teams stack. The rival team's
    picker and every rival action (team preview, load, presets, Team vs team) moved to the
    strip above the Defender.
  - The matchup bar is gone: each Pokémon's header shows its best hit on the other ("Best:
    Knock Off 57.6–68.3% · guaranteed 2HKO", click to open the move), and the Spe chip beside
    its name says who moves first.
  - Move cards take one line (name, BP, type multiplier, targets, damage, crit, edit) with the
    KO text and a thin damage bar under it: about half their old height.

## [0.4.1] - 2026-09-24

### Added
- **Formats and mechanics.** A team is built for a format, and the team builder shows only the
  mechanics that format has. Pokémon Champions (Regulations M-A to M-C) has Mega Evolution
  and no Terastallization, so the Tera dropdown is gone from the slot cards. **Settings ›
  Format & mechanics** sets the default format and creates custom ones: singles or doubles,
  Mega Evolution and Terastallization on or off, one Mega per team, Item Clause. Z-Moves and
  Dynamax are listed as not supported yet. The chip next to the team name picks a team's own
  format.
  - Without Mega Evolution a Mega Stone no longer changes the form, the item picker hides
    the stones, and the calculator hides its Base/Mega switch (it follows the default
    format, which also decides Singles or Doubles when the calculator is reset).
  - Tera types are kept: export writes the `Tera Type:` line only when the team's format
    has Terastallization, and imports still read it.

- **A reworked Teams view.** The six slots are compact cards that all fit on screen: sprite,
  types, item, ability, weaknesses, moves, nature and spread, and level-50 Speed. Clicking one
  opens its editor in a pane under the cards; the cards stay where they are (they only shrink
  while the editor is open) and ‹ › step through the team. The editor puts the build, the
  moves and the stat-point spread side by side. The spread is edited inline and saved as you
  go, a move can be cleared with ×, notes are always visible, and the common partners open
  their tournament teams in Meta.
- **Defensive matchups for each Pokémon.** The editor lists what hits it 4× and 2×, what it
  resists (½, ¼) and what it is immune to, counting abilities such as Levitate, Flash Fire,
  Water Absorb, Thick Fat or Fluffy; each card shows a "Weak: Rock 4× · Water…" line. The
  team's defensive grid counts abilities too.
- **Move and item details.** Move rows show the category, power, accuracy and a STAB mark,
  with the effect, priority and targets on hover; the held item shows its effect.
- **Popular items first.** The item picker (Teams and Calc) lists the items that species holds
  in tournaments first, with their share; "A–Z" switches back to alphabetical.
- **Tournament set.** The editor's "Tournament set" menu shows the species' most used set and
  applies it (or only its moves) to the slot, with Undo.
- **Team library.** The team switcher (six sprites and the name) and Ctrl+L open every team
  as a tile: its six Pokémon, format, size and last edit. Search by team or Pokémon, sort by
  last edit, name or completeness, and open, rename, duplicate, compare, copy or delete a team
  from its tile. With no teams yet it is the Teams view's starting screen.
- **Team analysis in tabs.** Health (every check), Stats (level-50 stats of the six,
  sortable, so Spe gives the team's speed order), Types (defensive and offensive coverage)
  and a new **Roles** checklist: speed control, Fake Out, Intimidate, redirection, weather,
  terrain, priority, spread moves, pivoting, setup, support and the Protect count. Doubles-only
  roles are skipped for singles formats.

### Changed
- The team bar is one line: the team, its format, and one chip that sums up the health checks
  (it opens the Health tab). Rename moved into the team menu next to New, Duplicate, Compare
  and Delete.
- Slot cards move with a visible drag handle or Move left / right in their menu (instead of
  five "Swap with slot N" entries); Alt+Shift+←/→ moves the focused card, Enter opens it in
  the editor, Alt+←/→ steps through the team while the editor is open, and Escape closes the
  editor, then clears the focus, then closes the panel.
- Swapping two slots no longer reloads the whole team.
- The box picker says when it shows only the first 60 matches.
- The team export dialog says "Stat points" instead of "EVs". Copy and Publish still write
  them on Showdown's `EVs:` line, which is what Showdown and Poképaste read, and pasting a
  "Stat points:" line back into the app works too.
- While a slot's editor is open the other cards keep showing their moves, and a card with a
  problem shows a short warning next to its item ("⚠ Illegal move", "⚠ 2nd Mega Stone",
  "⚠ Wrong stone") instead of only an icon; the full text is in its tooltip and the editor.
- Slot cards are more compact (146 px instead of 180, and 128 instead of 160 while the editor is open).
- Slot cards show the held item's sprite.
- Settings' "Battle format" dropdown is now called **Tournament filter**: it filters
  tournament data (Doubles only, All, Singles only) and is separate from the formats above.
- On macOS the keyboard shortcuts use Cmd instead of Ctrl (⌘1–4, ⌘F, ⌘K, ⇧⌘S…), and the
  help dialog and tooltips show them the Mac way: ⌘, ⌥ and ⇧ in Apple's order. Windows and
  Linux are unchanged.
- The macOS app keeps its database, preferences and sprite cache in
  `~/Library/Application Support/Champions MetaDesk Studio/`. A database made by running the
  app from a terminal stays where it was; move it there, or point `PCPT_DATABASE` at it.

### Fixed
- The macOS app closed right after opening when started from Finder: it tried to create its
  database in `/`, which is read-only.
- Pressing a shortcut repeatedly (Ctrl+/ for help, Ctrl+K…) opened one dialog on top of
  another until the app crashed. While a dialog is open, only Escape works; it closes the
  dialog.
- Items lost their sprite, effect text and category after an item catalogue update: an
  unforced sync rewrote the items already stored without the PokéAPI data it had skipped
  fetching. Stored data is now kept, and items left without a sprite are fetched again on
  the next start.
- Items PokéAPI has no art for (the Champions-only Mega Stones such as Excadrite, Fairy
  Feather…) now show their icon from Pokémon Showdown's item sheet. The sheet is cached with
  the Pokémon sprites, so the browser build shows these icons from the second launch.

## [0.4.0] - 2026-09-21

### Added
- **Rival teams in the calculator.** A switch above the opponents list shows a rival team
  instead: each member is coloured against your attacker, and one click loads it as the
  Defender (your team is then coloured against it too).
  - **In a battle**, Team preview (Ctrl+B) takes the six species you see and fills each with
    its most used tournament set. What you set on a rival in the Defender panel (item,
    ability, moves, nature, stat points) is kept for the rest of the battle, and its ? mark
    stops listing what you have seen.
  - **Presets** keep teams to plan against or battle again. **Load team…** saves one from
    your own teams (Teams view), a Showdown paste or a Poképaste link, and Meta saves any
    tournament team from its calculator menu. **Use in battle** loads a preset into the
    current battle: what the battle reveals goes to the battle's copy, and the preset only
    changes through "Save Defender to …".
  - **Team vs team** shows your active team against theirs, every pairing coloured, with
    how many rivals each of your Pokémon answers and how many of yours each rival threatens.

### Fixed
- Ctrl+F in the calculator did not focus the species search.
- The calculator's **?** buttons only showed a tooltip on hover and did nothing when
  clicked; they now open the explanation.

## [0.3.1] - 2026-09-21

### Fixed
- The Teams **Export** button did nothing: its menu (Copy Showdown text, Show export /
  publish…) never opened. The Box detail panel's **Add to team** menu had the same problem.
- Links that open a website did nothing: the Meta event results and Poképaste links, and
  the Poképaste link shown after publishing a team.

## [0.3.0] - 2026-09-21

### Added
- **Your team, rated against the rival.** Put a Pokémon in the Calc's Defender panel and each
  member of your active team is coloured by how it fares against it, using the opponents
  list's colours: Crushed (green), Mitigated (blue), Neutral, Wall (amber), Threat (red).
  Hover a member for its best move each way and who moves first. The colours follow the
  field (weather, screens, Trick Room…) and your team edits.

## [0.2.3] - 2026-09-21

### Added
- The project is now open source under the MIT License.
- Settings → About shows the license and a trademark disclaimer: this is an unofficial fan
  tool, not affiliated with Nintendo, Game Freak, Creatures Inc. or The Pokémon Company.

### Changed
- The downloadable Windows, macOS and Linux archives include the license and third-party
  notices.

### Performance
- Selecting a Pokémon in a full Box is instant: it used to redraw the whole Box (about a
  second with 250 entries), and now redraws only the two cards and the detail panel.

### Fixed
- Dropdown values (the team selector, abilities, every Meta filter), text typed into fields
  and some labels were nearly black on the dark background.
- The damage calculator could forget the last change made just before closing the app.
- Z Mega Evolutions show as "Mega Garchomp Z" rather than "Garchomp-Mega-Z" in the Box.
- Opponent names in the Calc opponents list were cut off at medium window widths.

## [0.2.2] - 2026-09-21

A calculator that answers first: the matchup is always in view, and the field takes a
third less room.

### Added
- **Calc matchup bar** under the page title: each side's best move on the other, its
  damage and KO chance, and who moves first. It stays visible while you scroll.
- **Clear** in the field strip resets weather, terrain, rooms, side conditions, stat
  stages, statuses and activated abilities, keeping both Pokémon as they are. It can be
  undone.
- **Fill with top moves** for a Pokémon with no moves: tournament favourites, or the
  hardest hitters against the other side.
- Reset in Calc can be undone.

### Changed
- Calc shows the moves and their damage right under each Pokémon; the spread and the new
  "Stages & status" section follow and can be collapsed (a collapsed section still shows
  what is active, like "+2 Atk · Burned").
- The team/box rail, the calculator and the opponents list scroll separately, so the rail
  and the opponents stay in view.
- The field strip is always open but about a third smaller: Tailwind sits with each
  side's conditions, and Helping Hand and Friend Guard are hidden in Singles.
- In windows narrower than 1280px the attacker and defender panels stack instead of
  squeezing.
- The ability "Activate" chip and "Allies fainted" only appear for the abilities they
  affect.

### Performance
- Dragging a spread slider recomputes, saves and re-runs the opponents list once when
  you let go, instead of on every step (11 recomputes and 22 panel redraws → 1 and 1).

### Fixed
- Chip labels across the app were nearly black on dark chips and looked disabled.
- Calc's species search now says when nothing matches instead of doing nothing.
- The Calc page caption disappeared after the first result.
- The opponents list and the panels showed the speed arrow the opposite way round.
- The box list in Calc stopped at 40 Pokémon without saying so; it now offers "Show more".
- The HP box in Calc ignored a value typed without pressing Enter.

## [0.2.1] - 2026-09-21

### Fixed
- Importing a box file onto Pokémon you already have kept their tags and favourites
  but dropped the notes, while reporting them as updated.
- Calc showed the species name twice in both the attacker and defender panels.
- Settings reported "1 sprite cached (0 KB)" before any sprite was downloaded, and
  clearing the sprite cache deleted more than the sprites.

## [0.2.0] - 2026-09-21

Faster everywhere, and sprites finally work in the browser build.

### Added
- Release tooling: `scripts/release.py` and a release workflow that tests, checks the
  version, builds all platforms and publishes these notes.

### Performance
- The window opens straight away, even on first launch; catalogues download in the
  background behind a "Setting up" banner instead of blocking for ~20 s.
- Switching between Box, Teams, Meta and Calc is near-instant and crossfades; returning
  to a section no longer rebuilds it, and sections are prepared while the app is idle.
- Box filter results appear ~0.35 s after you stop typing instead of ~2.4 s; the Box
  draws its first screenful sooner and card clicks are cheaper.
- Much faster Meta filtering ("N missing from my box": 2.0 s → 0.2 s), move usage,
  teammate suggestions and team loading on large tournament databases.
- Faster start-up once the database is migrated, and no delay when closing the window.

### Fixed
- Sprites are served from the local cache again, and show at all in the browser
  build (they were blocked there by its cross-origin policy).
- "Sync sprites" in Settings failed on any non-empty box.
- Keyboard focus (Tab) could land in the Box while another section was on screen.
- Official events whose team lists Victory Road posts late (e.g. 2027 Baltimore
  Regionals) were given up on after 14 days; they are now retried for 45 days, with a
  clear "no team list published yet" message.
- The app no longer fails to open when it cannot create its sprite cache folder
  (a macOS app opened from Finder starts in the read-only `/`).
- Settings → About shows the real version in packaged builds.

## [0.1.0] - 2026-09-14

First public release: Box roster, team builder, tournament meta explorer, Champions
damage calculator, and desktop builds for Linux, Windows and macOS.
