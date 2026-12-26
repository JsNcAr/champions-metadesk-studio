"""Results that arrive late: a slower, older load must never replace a newer one."""

import contextlib
import threading
import unittest
from dataclasses import replace
from unittest import mock

from _ui_stubs import StubPage
from test_ui_meta import _TempDb, _seed
from pokemon_champions_planning_tool.services.tournament_service import TournamentService
from pokemon_champions_planning_tool.ui.catalogs import Catalogs
from pokemon_champions_planning_tool.ui.context import AppContext
from pokemon_champions_planning_tool.ui.views.calc.store import CalcStore
from pokemon_champions_planning_tool.ui.views.meta import MetaStore, MetaView


@contextlib.contextmanager
def _during(method: str, action):
    """Run ``action`` once, right after the next ``TournamentService.<method>`` query."""
    real = getattr(TournamentService, method)
    pending = [action]

    def wrapped(self, *args, **kwargs):
        result = real(self, *args, **kwargs)
        if pending:
            pending.pop()()
        return result

    with mock.patch.object(TournamentService, method, wrapped):
        yield


class _Jobs:
    """Stands in for ``ctx.run_in_background``: the test decides when each job finishes."""

    def __init__(self):
        self.jobs = []

    def __call__(self, work, *, on_done=None, on_error=None, **_kwargs):
        self.jobs.append((work, on_done))

    def start(self, index):
        """Run the worker part now; return the callback that would follow on the UI loop."""
        work, on_done = self.jobs[index]
        result = work()
        return lambda: on_done(result)


class TestMetaStoreStaleLoads(unittest.TestCase):
    def setUp(self):
        self.db = _TempDb()
        _seed(self.db)
        self.store = MetaStore(self.db.session)

    def tearDown(self):
        self.db.close()

    def test_a_filter_change_during_a_load_leaves_the_store_needing_a_load(self):
        change = lambda: self.store.set_filters(replace(self.store.filters, placement="1"))
        with _during("search_team_rows", change):
            self.store.load_first_page()
        self.assertTrue(self.store.needs_load)

    def test_new_data_during_a_load_leaves_the_store_needing_a_load(self):
        with _during("search_team_rows", self.store.invalidate):
            self.store.load_first_page()
        self.assertTrue(self.store.needs_load)

    def test_an_older_load_finishing_last_is_discarded(self):
        def newer():
            self.store.set_filters(replace(self.store.filters, placement="1"))
            self.store.load_first_page()

        with _during("search_team_rows", newer):
            self.store.load_first_page()
        self.assertEqual({r.placement for r in self.store.rows}, {1})
        self.assertFalse(self.store.needs_load)

    def test_a_page_requested_under_old_filters_is_not_appended(self):
        self.store.set_filters(replace(self.store.filters, placement="all"))
        self.store.load_first_page()

        def newer():
            self.store.set_filters(replace(self.store.filters, placement="1"))
            self.store.load_first_page()

        with _during("search_team_rows", newer):
            self.assertEqual(self.store.load_more(), [])
        self.assertEqual({r.placement for r in self.store.rows}, {1})


class TestMetaViewStaleLoads(unittest.TestCase):
    def setUp(self):
        self.db = _TempDb()
        _seed(self.db)
        self.ctx = AppContext(StubPage())
        self.view = MetaView(self.ctx, MetaStore(self.db.session))
        self.jobs = _Jobs()
        self.ctx.run_in_background = self.jobs

    def tearDown(self):
        self.db.close()

    def test_a_superseded_reload_does_not_end_the_newer_one(self):
        self.view._apply(placement="4")
        self.view._apply(placement="1")
        self.jobs.start(0)()
        self.assertTrue(self.view._loading, "the newest load is still running")
        self.jobs.start(1)()
        self.assertFalse(self.view._loading)
        self.assertEqual({r.placement for r in self.view.store.rows}, {1})


class TestTopTeamsStaleLoads(unittest.TestCase):
    def setUp(self):
        self.db = _TempDb()
        _seed(self.db)
        self.ctx = AppContext(StubPage())
        self.ctx.catalogs = Catalogs.load(self.db.session)
        self.view = MetaView(self.ctx, MetaStore(self.db.session))
        self.store = self.view.store
        self.panel = self.view.top_teams_panel
        self.jobs = _Jobs()
        self.ctx.run_in_background = self.jobs

    def tearDown(self):
        self.db.close()

    def test_a_reload_requested_during_a_load_runs_afterwards(self):
        self.panel.reload()
        first_done = self.jobs.start(0)
        self.store.set_filters(replace(self.store.filters, placement="1"))
        self.panel.reload()
        first_done()
        self.assertFalse(self.panel.has_result, "the outdated result is not shown")
        self.assertEqual(len(self.jobs.jobs), 2)
        self.jobs.start(1)()
        self.assertTrue(self.panel.has_result)
        self.assertFalse(self.panel._load.running)

    def test_a_result_overtaken_by_new_data_is_not_cached(self):
        with _during("lineup_rows_for_filters", self.store.invalidate):
            first = self.store.top_teams(catalogs=self.ctx.catalogs)
        self.assertIsNot(self.store.top_teams(catalogs=self.ctx.catalogs), first)

    def test_a_result_is_cached_under_the_filters_it_was_queried_with(self):
        before = self.store.filters
        change = lambda: self.store.set_filters(replace(before, placement="1"))
        with _during("lineup_rows_for_filters", change):
            first = self.store.top_teams(catalogs=self.ctx.catalogs)
        self.store.set_filters(before)
        self.assertIs(self.store.top_teams(catalogs=self.ctx.catalogs), first)
        change()
        self.assertIsNot(self.store.top_teams(catalogs=self.ctx.catalogs), first)


class TestCalcPresetsStillBeingComputed(unittest.TestCase):
    def setUp(self):
        self.db = _TempDb()
        _seed(self.db)
        self.store = CalcStore(Catalogs.load(self.db.session), session_factory=self.db.session)
        self.started, self.release = threading.Event(), threading.Event()
        self.calls = 0

        def slow(_service, **_kwargs):
            self.calls += 1
            self.started.set()
            self.release.wait(5)
            return {"incineroar": "build"}

        patcher = mock.patch.object(TournamentService, "common_builds_by_species", slow)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.db.close)

    def _start(self):
        results = []
        thread = threading.Thread(target=lambda: results.append(self.store.preset_builds()))
        thread.start()
        return thread, results

    def test_presets_are_not_ready_until_they_are_complete(self):
        first, _ = self._start()
        self.assertTrue(self.started.wait(5))
        self.assertFalse(self.store.presets_ready)
        second, results = self._start()
        second.join(0.2)
        self.assertTrue(second.is_alive(), "it waits instead of getting an empty answer")
        self.release.set()
        first.join(5)
        second.join(5)
        self.assertEqual(results, [{"incineroar": "build"}])
        self.assertEqual(self.calls, 1)
        self.assertTrue(self.store.presets_ready)

    def test_presets_invalidated_while_being_computed_are_not_kept(self):
        thread, _ = self._start()
        self.assertTrue(self.started.wait(5))
        self.store.invalidate_presets()
        self.release.set()
        thread.join(5)
        self.assertFalse(self.store.presets_ready)
