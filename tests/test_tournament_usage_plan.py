"""The all-species usage aggregations must not walk a member-table index (3x slower)."""

import unittest

from sqlalchemy import event

from test_ui_meta import _TempDb, _seed
from pokemon_champions_planning_tool.infrastructure.database.repositories import TournamentRepository


class TestUsageQueryPlans(unittest.TestCase):
    def setUp(self):
        self.db = _TempDb()
        self.addCleanup(self.db.close)
        _seed(self.db)
        self.statements = []
        event.listen(self.db.engine, "before_cursor_execute",
                     lambda _c, _cur, sql, params, _ctx, _many: self.statements.append((sql, params)))

    def _plan(self, method, battle_format):
        with self.db.session() as s:
            self.statements.clear()
            getattr(TournamentRepository(s), method)(battle_format=battle_format)
            sql, params = self.statements[-1]
            return [row[3] for row in s.connection().exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params)]

    def test_members_are_reached_through_their_team_or_scanned(self):
        for method in ("nature_usage_all", "item_usage_all", "ability_usage_all"):
            with self.subTest(method=method, battle_format="doubles"):
                members = [line for line in self._plan(method, "doubles") if line.split()[1] == "m"]
                self.assertIn("tournament_team_id=?", members[0])
            with self.subTest(method=method, battle_format="all"):
                self.assertIn("SCAN m", self._plan(method, "all"))
