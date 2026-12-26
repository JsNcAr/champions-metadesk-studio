"""The helpers behind every background load: newest result wins, one load at a time."""

import unittest

from pokemon_champions_planning_tool.ui.loading import Latest, SingleLoad


class TestLatest(unittest.TestCase):
    def test_a_newer_request_overtakes_the_older_ones(self):
        latest = Latest()
        first = latest.start()
        follow_up = latest.watch()
        self.assertTrue(first() and follow_up())
        second = latest.start()
        self.assertFalse(first() or follow_up())
        self.assertTrue(second())


class TestSingleLoad(unittest.TestCase):
    def test_a_second_request_waits_for_the_first(self):
        load, reloads = SingleLoad(), []
        self.assertTrue(load.start(again=lambda: reloads.append(1)))
        self.assertFalse(load.finish())
        self.assertEqual(reloads, [], "nothing was asked for meanwhile")

    def test_requests_made_during_a_load_run_it_once_more(self):
        load, reloads = SingleLoad(), []
        again = lambda: reloads.append(load.start())
        self.assertTrue(load.start(again=again))
        self.assertFalse(load.start(again=again))
        self.assertFalse(load.start(again=again))
        self.assertTrue(load.finish())
        self.assertEqual(reloads, [True], "once, and free to load")

    def test_without_again_the_request_is_dropped(self):
        load = SingleLoad()
        load.start()
        self.assertFalse(load.start())
        self.assertFalse(load.finish())
        self.assertTrue(load.start())


if __name__ == "__main__":
    unittest.main()
