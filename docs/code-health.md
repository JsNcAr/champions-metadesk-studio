# Code health analysis

Analysis of commit `1089d9a` (v0.8.0 plus documentation), made on 2026-12-26 as input for a
rework. No application code was changed. **Measured** means a tool or a probe produced the
number; **judgement** means it comes from reading the code.

## Summary

The codebase is in reasonable shape: 918 tests pass, coverage is high and there is little
copy-paste. The problems are concentrated:

1. **Two race conditions** that show wrong data (both reproduced).
2. **Two slow paths** on a large database: tournament builds (7.7 s) and Top teams (3–13 s).
3. **Complexity in a few places**: tournament sync, `repositories.py`, the Calc store and
   several long `update_from` / `validate` functions.
4. **Layering that no longer matches `architecture.md`**: the views import each other.

## 1. Baseline (measured)

- 918 tests pass. Combined line and branch coverage of `src/` is **85%**.
- Weakest: `terminal_shell.py` 7%, `csv_operations.py` 21%, `ui/app.py` 33%, `main.py` 34%.
- The hotspots below are at 76–95%, so most can be refactored with a reasonable safety net.
  Coverage does not test timing: neither race below is caught by the suite.

## 2. Size and complexity (measured)

40,832 lines, 2,113 functions. **122 functions** have cognitive complexity over 15, and
**43** over 30. Worst outside the damage engine (paths are under
`src/pokemon_champions_planning_tool/`):

| Function | Cognitive |
|---|---|
| `_sync_victory_road`, `services/tournament_sync_service.py:535` | 103 |
| `validate`, `ui/views/plans/flow.py:305` | 96 |
| `action_hits`, `ui/views/plans/flow_calc.py:71` | 65 |
| `SlotCard.update_from`, `ui/views/team/slot_card.py:295` | 60 |
| `PokemonPanel.update_from`, `ui/views/calc/panels.py:443` | 54 |
| `parse_showdown_text`, `services/showdown_service.py:285` | 54 |
| `run_side`, `ui/views/calc/store.py:151` | 50 |
| `apply_box_import`, `services/box_transfer_service.py:337` | 48 |
| `_sync_limitless`, `services/tournament_sync_service.py:241` | 46 |

`domain/damage/` holds the two highest scores (147 and 131). It mirrors Smogon's calculator
and is left out of the backlog on purpose.

## 3. Hotspots: churn × complexity (measured)

| File | Commits | Cognitive (file total) | Coverage |
|---|---|---|---|
| `infrastructure/database/repositories.py` | 58 | 335 | 85% |
| `ui/views/calc/store.py` | 25 | 438 | 87% |
| `ui/views/calc/view.py` | 29 | 186 | 83% |
| `infrastructure/database/database.py` | 32 | 165 | 78% |
| `ui/views/box/view.py` | 26 | 183 | 76% |
| `ui/views/team/store.py` | 20 | 233 | 87% |
| `services/tournament_sync_service.py` | 18 | 258 | 88% |
| `ui/views/meta/view.py` | 26 | 146 | 78% |

`repositories.py` holds 12 repository classes; `TournamentRepository` (from line 1209) is
the largest part. Splitting by class is mechanical and low-risk (judgement).

## 4. Duplication

Measured: jscpd finds 13 clones, 175 lines (0.47%). Judgement on the ones worth removing:

| Duplicate | Where | Suggested home |
|---|---|---|
| Dialog `close()`, ~25 lines, three copies (cognitive 37 each) | box export and import dialogs, team export dialog | one helper in `ui/dialogs.py` |
| Mega lookup when loading a team | `ui/views/team/store.py:137` and `:182` | one private method |
| `_assemble_showdown_from_limitless` / `_from_vrpaste`, identical bodies | `services/tournament_sync_service.py:125`, `:151` | one function |
| `latest_regulation` / `available_regulations` | `ui/views/box/store.py:166`, `ui/views/calc/store.py:651` | a shared service call |
| `_name(canonical_id)` | `ui/views/plans/editor.py:367`, `grid_view.py:211` | `ui/catalogs.py` |

The other clones are small or are field lists of parallel data classes; some were not
examined closely.

## 5. Dead code

No references in `src/`, `tests/` or `scripts/` beyond the definition (measured). Delete
after a last check:

- `repositories.py`: `promote_planned_entry` (:174), `count_moves` (:1086), `list_moves`
  (:1113), `list_teams_by_tournament` (:1460)
- `victory_road_provider.py:445` `fetch_all_known_events`
- `showdown_service.py:328` `_is_property_line`
- `tournament_sync_service.py:930` `reset_startup_sync_guard` (called a test hook; no test calls it)
- `ui/views/box/store.py:303` `multi_entries`, `ui/views/box/view.py:699` `_open_import`,
  `ui/views/plans/editor.py:175` `set_mine`
- `csv_operations.py:62` `upsert_to_spreadsheet`

False positives: `_set_sqlite_pragmas` (event listener) and `_adjust_thread_count`
(executor override). Hits inside `domain/damage/` were left alone.

## 6. Architecture

Measured:

- `domain/`, `infrastructure/` and `services/` have no outward imports. That boundary holds.
- **28 imports cross view packages**, although `architecture.md` says views never import
  each other. Most point at `calc`: `CalcState` / `PokemonState`, `calc.store` (used by the
  Plans grid, flow and pins), `calc.hit`, `calc.classes`, and Teams' item and move pickers.
- `ui/` imports `infrastructure/` directly in 28 places, mainly stores using repositories.
- Two import cycles: `main` ↔ `ui.app`, and `calc.benchmarks` ↔ `calc.store`.
- 62 imports are inside functions.

Judgement: the Calc state and its `run` functions are really shared logic. Moving them out
of `ui/views/calc/` (into `domain/` and `services/`) would remove most cross-view imports.
For UI → repository access, either route it through services or change the documented rule.

## 7. Implicit state machines

### 7.1 Meta list loading: wrong results (reproduced)

State is spread over `_loading` (`ui/views/meta/view.py`) and `_stale`, `_loaded_key`,
`exhausted`, `rows` (`ui/views/meta/store.py`), written from worker threads.

```mermaid
stateDiagram-v2
    [*] --> Stale
    Stale --> Loading: _reload
    Loading --> Fresh: done
    Loading --> Loading: filter changes, second _reload
    Fresh --> Stale: filters, sync or box change
    Fresh --> LoadingMore: _load_more
    LoadingMore --> Fresh: done
```

- `load_first_page` (`store.py:218`) queries with the filters at the start, then sets
  `_loaded_key = self.filters` at the end. If the filters change in between, the old rows
  are recorded as current: the probe ended with the filter at "1st place only", rows up to
  8th, and `needs_load = False`.
- `_reload` (`view.py:312`) has no request number, so two loads can finish in either order.
  `_load_more` can also append a page from the old filters (judgement).
- `TopTeamsPanel.reload` (`top_teams_view.py:261`) **drops** the request while one is
  running, so a filter change during a load is never applied (read, not reproduced).

Fix: one "load request" (filters + generation number); apply a result only if it is still
the newest. `BackgroundRefresh` (`ui/views/calc/refresh.py`) already does this with a key.

### 7.2 Calc tournament presets: empty presets (reproduced)

`preset_builds` (`ui/views/calc/store.py:617`) sets `_preset_builds = {}` **before**
computing. `presets_ready` tests `is not None`, so it reports ready while the worker is
still aggregating, and other callers get `{}`. A click on an opponent during warm-up loads
it without its tournament set. `_presets_warming` in `view.py` is a second flag for the
same state.

```mermaid
stateDiagram-v2
    Empty --> Computing: preset_builds
    Computing --> Ready: done
    Ready --> Empty: invalidate_presets
```

`Computing` cannot currently be told apart from `Ready`. Fix: assign the result only when
it is complete, and keep the state in one place.

### 7.3 Views that are loaded lazily

Teams, Meta and Plans each invent `_loaded` / `_stale` flags (Teams adds
`_library_loading`, `_library_auto` and `mode`; `ui/views/team/view.py`). Judgement: a
small shared "unloaded → loading → fresh → stale" helper would replace them.

`TeamView._refresh_library` drops a request while one is running. A change made after the
running query has read the data would be missed (read, not reproduced; a narrow window).

### 7.4 Plans view: sound but verbose

Grid, flow and pins each keep a version counter, plus `_flow_edits` per scenario
(`ui/views/plans/view.py:247-450`). Stale results are dropped correctly. The four counters
could be one "latest request wins" helper (judgement).

### 7.5 Tournament sync

Guarded by `_SYNC_LOCK` (one at a time) and `_STARTUP_SYNC_DONE` (once per process). The
phases are bare strings (`listing`, `standings`, `official`, `pastes`, `done`, `error`,
`busy`), and `running` is derived by excluding three of them. An enum would be safer
(judgement). No state defect was found.

## 8. Data access (measured)

Database: a copy of the local one, with 2,128 tournaments, 87,058 teams and 522,348 team
members.

| Action | Time | Queries |
|---|---|---|
| Box load, Team load, team library | 2–9 ms | 1–10 |
| Meta first page / load more | 40 / 17 ms | 6 / 4 |
| Meta first page with the Box filter | 191 ms | 5 |
| Item usage for a slot | 115 ms | 2 |
| **Tournament builds, cache empty** | **7.7 s** | 11 |
| Same, after running `ANALYZE` on the copy | 3.6 s | 11 |

- **Tournament builds** (`services/tournament_service.py:429`) aggregate the whole member
  table four times, about 2 s each. The result is cached in `app_state`, but
  the sync drops the cache whenever it saves or replaces teams (`save_teams` and
  `delete_teams_for_tournament`, `repositories.py:1384-1432`), so the first use after a sync
  that changed teams pays again. It runs on a worker; the tournament set
  menu and Calc presets stay empty meanwhile.
- The database has **no planner statistics** (`sqlite_stat1`), and `database.py` never runs
  `ANALYZE` or `PRAGMA optimize`. Adding it after a sync is the cheapest win found.
- Better still (judgement): rebuild the cache at the end of a sync, or aggregate the four
  columns in one pass.
- Loading a team or a plan's members runs the same query 6 times (once per slot). It costs
  under 10 ms, so it is not worth a change on its own.

## 9. Runtime performance (measured)

| Action | Time |
|---|---|
| `initialize_database` + `Catalogs.load` | ~70 ms |
| Calc sweep, 381 species, on a worker | 539 ms |
| Plans grid: first pass / KO text | 30 / 18 ms |
| **Top teams, default filter** | **3.0 s** |
| **Top teams, all placements** | **13.3 s** |
| Headless start, all views built and loaded (`ui_smoke.py`) | 2.3 s |
| Serialising the whole shell (7,000 controls) | ~0.5 s |

- **Top teams** loads one row per member into Python and groups it there
  (`team_members_for_filters`, `tournament_service.py:358`; `ui/views/meta/top_teams.py`).
  The profile is dominated by row building, UUID and JSON decoding. Options: store a lineup
  key per team at sync time and group in SQL, then load details only for the rows shown.
- The whole-shell serialisation is a full first render, not the cost of an ordinary update.

**Not done:** timing clicks and patch sizes in the web build (it needs a browser harness;
the figures above are from the Python side only), and profiling a live tournament sync (it
needs the network). The per-query times in the probes counted statement execution, not row
fetching.

## 10. Backlog

Effort: S is a small single change, M several files, L a staged refactor.

| # | Item | Gain | Risk | Effort | Safety net |
|---|---|---|---|---|---|
| **Phase A: correctness** |||||
| 1 | Meta: discard stale loads (7.1) | wrong rows fixed | low | S | add a test from the reproduction |
| 2 | Top teams: queue instead of dropping a reload | filter changes applied | low | S | add a test |
| 3 | Calc presets: publish only complete results (7.2) | presets never silently empty | low | S | add a test |
| **Phase B: speed** |||||
| 4 | `ANALYZE` / `PRAGMA optimize` after sync | builds 7.7 → 3.6 s | low | S | timing probe |
| 5 | Rebuild the builds cache at the end of a sync | no wait at first use | low | S–M | existing sync tests |
| 6 | Top teams: lineup key and SQL grouping | 3–13 s → well under 1 s (estimate, not measured) | medium (schema migration) | M | `test_meta_top_teams.py` |
| **Phase C: clean** |||||
| 7 | Delete dead code (5) | smaller surface | low | S | suite |
| 8 | Remove the five duplicates (4) | less drift | low | S | suite |
| **Phase D: simplify** |||||
| 9 | Shared "latest wins" and load-state helper (7.3, 7.4) | fewer flags, fewer races | medium | M | UI tests plus new ones |
| 10 | Move Calc state and engine glue out of the view (6) | layering restored | medium | L | 87% coverage |
| 11 | Split `repositories.py` by class | easier to work in | low | M | 85% coverage |
| 12 | Break up `_sync_victory_road`, `_sync_limitless` | readability | medium | M | sync tests, 88% |
| 13 | Break up `validate`, `action_hits` and the `update_from` methods | readability | medium | M | 81–95% coverage |

Items 1–3 build the pieces that item 9 generalises, so do them first. Do item 10 before
splitting the Calc views further.

## Progress (2026-12-26)

- **Items 7-8 done.** Ten unused functions and the helpers only they used are gone
  (`reset_startup_sync_guard` stays: a test uses it now). `close()` turned out to have four
  copies; all five duplicates have one home.
- **Items 1-3 done** (`1fd2a33`, `76e6f7a`, `b266921`).
- **Item 4 done differently** (`0f8275e`). `ANALYZE` halved the build time but slowed some Meta
  filters (1st place only: 9 → 39 ms), so the three slow queries now state their join order.
  Results are identical and no statistics are needed.
- **Item 5 done** (`eecf41a`): the sync computes the tournament sets it dropped.
- **Item 6 prototyped** on the database copy (queries and lineup keys only, without building
  the objects the view uses):

| | Default filter | All placements |
|---|---|---|
| Today: load and group | 1.8 s | 14.4 s |
| Slim query, no migration, details for 40 groups | ~0.5 s | ~2.3 s |
| Stored lineup key (migration), details for 40 groups | ~0.2 s | ~0.4 s |

  Both options need the view to load a group's details only when it is shown. A stored key
  depends on the item catalogue (Mega Stones), so it must be recomputed when that changes.

- **Item 6 done** without a migration: the ranking reads one packed row per team, and a lineup's
  details load on demand. Measured on the database copy: default filter 1.8 → 0.44 s, all
  placements 14.5 → 3.0 s, with the same lineups; a card's details take 9 ms (median) to 0.2 s.
  A stored lineup key remains the option if all placements needs to be faster.

- **Item 9 done** (#28): `ui/loading.py` (`Latest`, `SingleLoad`) replaces the hand-rolled load
  flags.
- **Item 10 done** (#31-#33). The Calc state, plan data and matchup calculation moved to `domain/`
  and `services/`; what views share is in `ui/components/` and `ui/stores/`. No view imports
  another, the inner layers import nothing outward, and both import cycles are gone.
  Repositories in the UI are limited to stores, `ui/catalogs.py` and `ui/regulations.py`.
  `tests/test_layering.py` enforces all of this.
- **Item 11 done** (#30): `infrastructure/database/repositories/` is a package.
- **Item 12 done** (#29): `_sync_victory_road` 103 → 7, `_sync_limitless` 46 → 6.
- **Item 13 done** (#34-#36):

| Function | Before | After |
|---|---|---|
| `validate` | 96 | 6 |
| `action_hits` | 65 | 25 |
| `SlotCard.update_from` | 60 | 4 |
| `PokemonPanel.update_from` | 54 | 4 |
| `parse_showdown_text` | 54 | 10 |
| `run_side` | 50 | 20 |
| `apply_box_import` | 48 | 10 |
| team `summarize` | 43 | 18 |
| `ScenarioCard._picker` | 42 | 10 |
| `MoveCard._apply` | 42 | 4 |
| `commit_team_import` | 41 | 12 |

  Across `src/`, functions above cognitive complexity 30 went from 37 to 26.

**Still above 30.** The damage engine (`domain/damage/`) was left alone on purpose: it follows
the reference calculator it is checked against. In the app, the highest are `benchmarks`,
`seed_from_file` and `fetch_standings` (41), `scenario_markdown` (40),
`fetch_champions_tournaments` (39), `_backfill_member_natures` and `compute_sweep` (38) and
`MoveButton.update_from` (37). Split them when they next need changing.

**Delivery:** small changes with no schema or data change go straight to `main`. Items 6 and
9-13 each get their own branch and pull request.

## How to reproduce

The tools ran through `uvx` / `npx` without changing the project's dependencies: `coverage`,
`radon`, `complexipy`, `lizard`, `jscpd`, `pylint` (duplicate-code, cyclic-import) and
`vulture`. The race, layering and timing probes were throwaway scripts and are not in the
repository.
