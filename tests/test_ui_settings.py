"""Settings store against a temporary database, and the view serialised headlessly."""

import contextlib
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import flet as ft
from sqlmodel import Session, SQLModel, create_engine

from _ui_stubs import StubPage, serialise
from pokemon_champions_planning_tool.infrastructure.database.models import (
    ItemCatalogMetaRecord,
    ItemRecord,
    MegaEvolutionRecord,
    TournamentRecord,
    TournamentTeamRecord,
)
from pokemon_champions_planning_tool.ui import events
from pokemon_champions_planning_tool.ui.context import AppContext
from pokemon_champions_planning_tool.ui.format import relative_time
from pokemon_champions_planning_tool.ui.views.settings import SettingsStore, SettingsView


class _TempDb:
    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.engine = create_engine(f"sqlite:///{Path(self.dir) / 'settings.db'}", connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(self.engine)

    @contextlib.contextmanager
    def session(self):
        with Session(self.engine) as s:
            yield s

    def close(self):
        self.engine.dispose()
        shutil.rmtree(self.dir)


class TestSettingsStore(unittest.TestCase):
    def setUp(self):
        self.db = _TempDb()
        self.store = SettingsStore(self.db.session)

    def tearDown(self):
        self.db.close()

    def test_empty_database_reports_zero_and_never(self):
        status = self.store.status()
        self.assertEqual((status.mega_count, status.item_count, status.tournament_count, status.tournament_team_count), (0, 0, 0, 0))
        self.assertIsNone(status.items_synced_at)
        self.assertIsNone(status.tournaments_synced_at)

    def test_counts_and_last_synced(self):
        synced = datetime(2026, 8, 24, 14, 41, tzinfo=timezone.utc)
        with self.db.session() as s:
            s.add(MegaEvolutionRecord(canonical_id="lucario-mega", species_name="lucario", display_name="Mega Lucario",
                                      types=["fighting", "steel"], hp=70, attack=145, defense=88, special_attack=140, special_defense=70, speed=112))
            s.add(ItemRecord(canonical_id="choice-band", display_name="Choice Band", category="held", is_champions_legal=True, stat_modifiers={"attack": 1.5}))
            s.add(ItemCatalogMetaRecord(id=1, total_holdable_items=1, last_synced_at=synced))
            s.add(TournamentRecord(tournament_id="t1", name="Cup", format_regulation="Regulation M-A", standings_synced=True, updated_at=synced))
            s.add(TournamentRecord(tournament_id="t2", name="Pending", format_regulation="Regulation M-A", standings_synced=False))
            s.commit()
            s.add(TournamentTeamRecord(tournament_id="t1", player_name="p", placement=1, showdown_text="x"))
            s.commit()
        status = self.store.status()
        self.assertEqual((status.mega_count, status.item_count, status.tournament_count, status.tournament_team_count), (1, 1, 2, 1))
        self.assertEqual(status.items_synced_at.replace(tzinfo=None), synced.replace(tzinfo=None))
        self.assertEqual(status.tournaments_synced_at.replace(tzinfo=None), synced.replace(tzinfo=None), "only synced tournaments count")

    def test_sync_methods_delegate_to_services_in_their_own_session(self):
        calls = []
        with patch("pokemon_champions_planning_tool.ui.views.settings.store.sync_all_champions_megas_on_startup", side_effect=lambda s: calls.append(("megas", s)) or {"added": 2, "total_local": 5}), \
             patch("pokemon_champions_planning_tool.ui.views.settings.store.sync_items_catalog", side_effect=lambda s, force: calls.append(("items", force)) or {"added": 1, "updated": 0, "total": 3}), \
             patch("pokemon_champions_planning_tool.ui.views.settings.store.TournamentService") as svc:
            svc.return_value.sync.return_value = {"status": "synced", "limitless": {"added": 4}, "victory_road": {"added": 0}}
            self.assertEqual(self.store.sync_megas()["total_local"], 5)
            self.assertEqual(self.store.sync_items()["total"], 3)
            self.assertEqual(self.store.sync_tournaments()["status"], "synced")
        self.assertEqual(calls[0][0], "megas")
        self.assertEqual(calls[1], ("items", True), "manual item sync forces a refresh")
        svc.return_value.sync.assert_called_once_with(force=False, max_age_days=365, include_official=True, on_progress=None)


class TestSyncSprites(unittest.TestCase):
    """The Settings "Sync sprites" action. It read ``.pokemon`` off raw box records, which
    have only ``pokemon_canonical_id``, and failed with AttributeError on any non-empty box."""

    def setUp(self):
        self.db = _TempDb()
        self.store = SettingsStore(self.db.session)

    def tearDown(self):
        self.db.close()

    def _box(self, *cids, planned=()):
        from pokemon_champions_planning_tool.domain.entities.box_entry import BoxEntry
        from pokemon_champions_planning_tool.domain.entities.pokemon import Pokemon
        from pokemon_champions_planning_tool.domain.entities.pokemon_stats import PokemonStats
        from pokemon_champions_planning_tool.infrastructure.database.repositories import BoxRepository

        stats = PokemonStats(hp=1, attack=1, defense=1, sp_atk=1, sp_def=1, speed=1)
        with self.db.session() as s:
            repo = BoxRepository(s)
            for cid in cids:
                repo.upsert_box_entry(BoxEntry(pokemon=Pokemon(canonical_id=cid, display_name=cid.title(), species_name=cid, stats=stats)))
            for cid in planned:
                repo.create_planned_entry(BoxEntry(pokemon=Pokemon(canonical_id=cid, display_name=cid.title(), species_name=cid, stats=stats), is_planned=True))

    def test_prefetches_the_box_including_planned_entries(self):
        from pokemon_champions_planning_tool.services.sprite_cache_service import sprite_cache

        self._box("pikachu", "charizard", planned=("mew",))
        asked = []
        with patch.object(sprite_cache, "prefetch", lambda targets: asked.extend(targets) or len(targets)), \
             patch.object(sprite_cache, "cache_stats", lambda: (0, 0)):
            result = self.store.sync_sprites()
        self.assertEqual(sorted(asked), ["charizard", "mew", "pikachu"])
        self.assertEqual(result["targets"], 3)

    def test_an_empty_box_is_not_an_error(self):
        from pokemon_champions_planning_tool.services.sprite_cache_service import sprite_cache

        with patch.object(sprite_cache, "prefetch", lambda targets: 0), \
             patch.object(sprite_cache, "cache_stats", lambda: (0, 0)):
            self.assertEqual(self.store.sync_sprites()["targets"], 0)

    def test_legal_mega_forms_are_prefetched_too(self):
        # Rosters store the base species; Top teams draws the Mega a held stone makes, so
        # those forms must come from the species catalogue or they are never cached.
        from pokemon_champions_planning_tool.infrastructure.database.models import SpeciesRecord
        from pokemon_champions_planning_tool.services.sprite_cache_service import sprite_cache

        with self.db.session() as s:
            s.add(SpeciesRecord(showdown_id="staraptormega", canonical_id="staraptor-mega", name="Staraptor-Mega", is_mega=True, is_legal=True))
            s.add(SpeciesRecord(showdown_id="raichumegay", canonical_id="raichu-mega-y", name="Raichu-Mega-Y", is_mega=True, is_legal=True))
            s.add(SpeciesRecord(showdown_id="beedrillmega", canonical_id="beedrill-mega", name="Beedrill-Mega", is_mega=True, is_legal=False))
            s.add(SpeciesRecord(showdown_id="staraptor", canonical_id="staraptor", name="Staraptor", is_legal=True))
            s.commit()
        asked = []
        with patch.object(sprite_cache, "prefetch", lambda targets: asked.extend(targets) or len(targets)), \
             patch.object(sprite_cache, "cache_stats", lambda: (0, 0)):
            self.store.sync_sprites()
        self.assertEqual(sorted(asked), ["raichu-mega-y", "staraptor-mega"])

    def test_item_sprites_and_sheet_are_prefetched_too(self):
        from pokemon_champions_planning_tool.infrastructure.database.models import ItemRecord
        from pokemon_champions_planning_tool.services.sprite_cache_service import sprite_cache

        with self.db.session() as s:
            s.add(ItemRecord(canonical_id="choice-scarf", display_name="Choice Scarf",
                             sprite_url="https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/items/choice-scarf.png"))
            s.add(ItemRecord(canonical_id="excadrite", display_name="Excadrite",
                             sprite_url="https://play.pokemonshowdown.com/sprites/itemicons-sheet.png#553"))
            s.add(ItemRecord(canonical_id="absolitez", display_name="Absolite Z",
                             sprite_url="https://play.pokemonshowdown.com/sprites/itemicons-sheet.png#554"))
            s.commit()
        urls_asked = []
        with patch.object(sprite_cache, "prefetch", lambda _targets: 0), \
             patch.object(sprite_cache, "prefetch_urls", lambda urls: urls_asked.extend(urls) or len(urls)), \
             patch.object(sprite_cache, "cache_stats", lambda: (0, 0)):
            result = self.store.sync_sprites()
        self.assertEqual(sorted(urls_asked), [
            "https://play.pokemonshowdown.com/sprites/itemicons-sheet.png",
            "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/items/choice-scarf.png",
        ])
        self.assertEqual(result["targets"], 2)

    def test_unavailable_sprites_are_reported_not_requeued_forever(self):
        from pokemon_champions_planning_tool.ui.views.settings.view import _result_summary, _toast_text

        first = {"enqueued": 7, "cached": 100, "unavailable": 0}
        again = {"enqueued": 0, "cached": 104, "unavailable": 3}
        self.assertIn("Downloading 7 sprites", _toast_text("sprites", first))
        self.assertIn("Downloading 1 sprite in", _toast_text("sprites", {"enqueued": 1}))
        self.assertNotIn("Downloading", _toast_text("sprites", again))
        self.assertIn("3 not available on Showdown yet", _toast_text("sprites", again))
        self.assertIn("3 unavailable", _result_summary("sprites", again))   # short: shares the row with the button


class TestRelativeTime(unittest.TestCase):
    def test_buckets(self):
        now = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
        mk = lambda **kw: relative_time(now - __import__("datetime").timedelta(**kw), now=now)
        self.assertEqual(relative_time(None), "never")
        self.assertEqual(mk(seconds=5), "just now")
        self.assertEqual(mk(minutes=5), "5m ago")
        self.assertEqual(mk(hours=2), "2h ago")
        self.assertEqual(mk(days=3), "3d ago")
        self.assertTrue(mk(days=40).endswith("2026"))


class TestSettingsView(unittest.TestCase):
    def setUp(self):
        self.db = _TempDb()
        self.page = StubPage()
        self.ctx = AppContext(self.page)
        self.view = SettingsView(self.ctx, SettingsStore(self.db.session))

    def tearDown(self):
        self.db.close()

    def test_builds_and_serialises(self):
        self.view.refresh()
        self.assertGreater(serialise(self.view), 30)
        self.assertEqual(self.view.row_megas._status.value, "Never synced")

    def test_sync_success_updates_row_toasts_and_emits(self):
        emitted = []
        self.ctx.bus.on(events.CATALOGS_RELOADED, emitted.append)
        with patch.object(self.view.store, "sync_items", return_value={"added": 3, "updated": 1, "total": 148}):
            self.view._sync("items")
        self.assertEqual(emitted, ["items"])
        self.assertEqual(self.view.row_items._result.value, "+3 added · 1 updated")
        self.assertFalse(self.view.row_items.button.disabled)
        self.assertFalse(self.view.row_items.spinner.visible)
        self.assertEqual(len(self.page.dialogs), 1, "one success toast")
        self.assertIsInstance(self.page.dialogs[0], ft.SnackBar)

    def test_sync_failure_marks_row_and_does_not_emit(self):
        emitted = []
        self.ctx.bus.on(events.CATALOGS_RELOADED, emitted.append)
        with patch.object(self.view.store, "sync_megas", side_effect=RuntimeError("offline")):
            self.view._sync("megas")
        self.assertEqual(emitted, [])
        self.assertEqual(self.view.row_megas._result.value, "Sync failed")
        self.assertFalse(self.view.row_megas.button.disabled)

    def test_meta_synced_event_refreshes_counts(self):
        with self.db.session() as s:
            s.add(TournamentRecord(tournament_id="t1", name="Cup", format_regulation="Regulation M-A", standings_synced=True))
            s.commit()
        self.ctx.bus.emit(events.META_SYNCED, {})
        self.assertIn("1 event", self.view.row_tournaments._status.value)


class TestAbout(unittest.TestCase):
    def test_about_names_the_license_and_the_trademark_disclaimer(self):
        from pokemon_champions_planning_tool.config import DISCLAIMER

        rows = dict(SettingsView._about_rows())
        self.assertIn("MIT", rows["License"].content)
        self.assertIn("Data folder", rows)
        self.assertIn("Log file", rows)
        self.assertEqual(rows["Disclaimer"].value, DISCLAIMER)
        for owner in ("Nintendo", "Game Freak", "Creatures Inc.", "The Pokémon Company"):
            self.assertIn(owner, DISCLAIMER)
        notice = (Path(__file__).resolve().parents[1] / "NOTICE.md").read_text()
        self.assertIn(DISCLAIMER.split(". ")[1], notice.replace("\n", " "), "NOTICE.md carries the same disclaimer")

    def test_the_folder_buttons_open_the_data_and_log_folders(self):
        from pokemon_champions_planning_tool.config import DEFAULT_DATABASE_FILENAME

        opened = []
        rows = dict(SettingsView._about_rows(on_open=opened.append))
        for key in ("Data folder", "Log file"):
            button = rows[key].controls[1]
            button.on_click(None)
        self.assertEqual(opened[0], Path(DEFAULT_DATABASE_FILENAME).resolve().parent)
        self.assertEqual(opened[1].name, "logs")


class TestReveal(unittest.TestCase):
    def test_opens_the_folder_with_the_platform_file_manager(self):
        from unittest.mock import patch

        from pokemon_champions_planning_tool.ui import tasks

        with patch.object(tasks.sys, "platform", "linux"), patch.object(tasks.subprocess, "run") as run:
            tasks.reveal("/data/folder")
        self.assertEqual(run.call_args.args[0], ["xdg-open", str(Path("/data/folder"))])
        with patch.object(tasks.sys, "platform", "linux"), patch.object(tasks.subprocess, "run", side_effect=FileNotFoundError("xdg-open")):
            with self.assertRaises(OSError):
                tasks.reveal("/data/folder")



class TestBackupPanel(unittest.TestCase):
    def setUp(self):
        import sqlite3

        from _ui_stubs import check_layout  # noqa: F401 - imported here to fail loudly if the helper moves
        from pokemon_champions_planning_tool import config, storage

        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.data, self.exports = root / "data", root / "Downloads"
        self.data.mkdir()
        self.exports.mkdir()
        db = self.data / "pokemon_champions.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE t (n INTEGER)")
        con.commit()
        con.close()
        for name, value in (("DEFAULT_DATABASE_FILENAME", str(db)), ("DEFAULT_PREFERENCES_FILENAME", str(self.data / "preferences.json")),
                            ("EXPORT_DIR", self.exports)):
            patcher = patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.storage = storage
        self.page = StubPage()
        self.ctx = AppContext(self.page)
        from pokemon_champions_planning_tool.ui.views.settings.backup_panel import BackupPanel

        self.panel = BackupPanel(self.ctx)

    def tearDown(self):
        self._tmp.cleanup()

    def test_back_up_now_writes_a_zip_and_says_where(self):
        self.panel.back_up()
        backups = list(self.exports.glob("ChampionsMetaDesk-backup-*.zip"))
        self.assertEqual(len(backups), 1)
        toast = self.page.dialogs[-1]
        self.assertIsInstance(toast, ft.SnackBar)
        self.assertFalse(self.panel._backup.disabled)

    def test_restore_lists_backups_checks_one_and_stages_it(self):
        from _ui_stubs import check_layout

        self.storage.create_backup()
        self.panel.open_restore()
        dialog = self.page.dialogs[-1]
        self.assertEqual(len(dialog._choices.content.controls), 1, "the backup in Downloads is listed")
        serialise(dialog)
        check_layout(dialog)
        dialog._advance()                      # check it
        self.assertIsNotNone(dialog._checked)
        self.assertTrue(dialog._details.visible)
        self.assertIsNone(self.storage.pending_restore(), "checking stages nothing")
        dialog._advance()                      # replace my data
        self.assertIsNotNone(self.storage.pending_restore())
        self.assertEqual(dialog.title.value, "Restore ready")
        self.assertTrue(self.panel._pending.visible, "the panel says a restore is waiting")
        self.panel._cancel_pending()
        self.assertIsNone(self.storage.pending_restore())
        self.assertFalse(self.panel._pending.visible)

    def test_a_bad_path_shows_the_reason(self):
        self.panel.open_restore()
        dialog = self.page.dialogs[-1]
        dialog._path.value = str(self.exports / "missing.zip")
        dialog._advance()
        self.assertTrue(dialog._error.visible)
        self.assertIn("No file", dialog._error.value)
        self.assertIsNone(dialog._checked)


if __name__ == "__main__":
    unittest.main()
