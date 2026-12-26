"""A sync leaves the tournament sets computed, so the first screen that needs them doesn't wait."""

import unittest
from unittest import mock

from test_ui_meta import _TempDb, _seed
from pokemon_champions_planning_tool.infrastructure.database.repositories import TournamentRepository
from pokemon_champions_planning_tool.services import tournament_sync_service as sync

_NOTHING = {"fetched": 0, "added": 0, "skipped": 0, "standings_synced": 0, "backlog_remaining": 0}


class TestBuildsWarmUp(unittest.TestCase):
    def setUp(self):
        self.db = _TempDb()
        self.addCleanup(self.db.close)
        _seed(self.db)
        with self.db.session() as s:
            s.connection().exec_driver_sql("UPDATE tournament_team_members SET item = 'Sitrus Berry'")
            s.commit()

    def _cached(self, battle_format="doubles"):
        with self.db.session() as s:
            return TournamentRepository(s).get_cached_preset_builds(battle_format)

    def test_a_sync_computes_the_missing_sets(self):
        self.assertIsNone(self._cached())
        with mock.patch.object(sync, "_sync_limitless", return_value=dict(_NOTHING)), self.db.session() as s:
            sync.sync_tournaments(s, include_official=False)
        self.assertIn("incineroar", self._cached())

    def test_the_chosen_battle_format_is_computed_as_well(self):
        with self.db.session() as s:
            TournamentRepository(s).set_state("pref_battle_format", "all")
        with mock.patch.object(sync, "_sync_limitless", return_value=dict(_NOTHING)), self.db.session() as s:
            sync.sync_tournaments(s, include_official=False)
        self.assertIsNotNone(self._cached("all"))
        self.assertIsNotNone(self._cached("doubles"), "the Teams view reads this one")

    def test_a_launch_that_skips_the_sync_still_computes_them(self):
        sync.reset_startup_sync_guard()
        self.addCleanup(sync.reset_startup_sync_guard)
        with mock.patch.object(sync, "get_session", self.db.session), \
                mock.patch.object(sync, "startup_sync_due", return_value=False):
            self.assertEqual(sync.sync_tournaments_once_per_process()["status"], "recent")
        self.assertIn("incineroar", self._cached())
