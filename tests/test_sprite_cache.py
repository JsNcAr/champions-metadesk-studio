"""Unit tests for SpriteCacheService."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from pokemon_champions_planning_tool.services.sprite_cache_service import _DaemonPool, SpriteCacheService


class TestSpriteCacheService(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cache_path = Path(self.tmpdir.name) / "sprites"
        self.service = SpriteCacheService(cache_dir=self.cache_path, assets_dir=self.tmpdir.name)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_filename_for_url(self) -> None:
        showdown_url = "https://play.pokemonshowdown.com/sprites/gen5/flutter-mane.png"
        self.assertEqual(self.service.filename_for_url(showdown_url), "flutter-mane.png")

        item_url = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/items/poke-ball.png"
        self.assertEqual(self.service.filename_for_url(item_url), "item-poke-ball.png")

        self.assertIsNone(self.service.filename_for_url(""))
        self.assertIsNone(self.service.filename_for_url(None))

    def test_filename_for_url_keeps_a_gif_extension(self) -> None:
        # A Champions Mega with no gen5 icon falls back to the ani (.gif) sprite; the cache
        # must not force a .png suffix onto it (that would save the wrong bytes under the
        # wrong name and break matching it back up on the next launch).
        ani_url = "https://play.pokemonshowdown.com/sprites/ani/staraptor-mega.gif"
        self.assertEqual(self.service.filename_for_url(ani_url), "staraptor-mega.gif")

    def test_resolve_sprite_src_uncached_returns_url_and_enqueues(self) -> None:
        url = "https://play.pokemonshowdown.com/sprites/gen5/pikachu.png"
        with patch.object(self.service, "enqueue_download") as mock_enqueue:
            resolved = self.service.resolve_sprite_src(url, background_download=True)
            self.assertEqual(resolved, url)
            mock_enqueue.assert_called_once_with(url, "pikachu.png")

    def test_a_sprite_on_disk_at_startup_is_served_locally(self) -> None:
        """The second launch onwards: the file was there before the app opened."""
        self.cache_path.mkdir(parents=True, exist_ok=True)
        (self.cache_path / "pikachu.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        service = SpriteCacheService(cache_dir=self.cache_path, assets_dir=self.tmpdir.name)

        url = "https://play.pokemonshowdown.com/sprites/gen5/pikachu.png"
        with patch.object(service, "enqueue_download") as mock_enqueue:
            self.assertEqual(service.resolve_sprite_src(url), "/sprites/pikachu.png")
            mock_enqueue.assert_not_called()

    def test_a_sprite_that_lands_mid_session_keeps_showing_the_cdn_copy(self) -> None:
        """It is already on screen from the CDN, and it will be served locally next launch."""
        url = "https://play.pokemonshowdown.com/sprites/gen5/pikachu.png"
        self.service.ensure_cache_dir()
        (self.cache_path / "pikachu.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        self.service._known_local.add("pikachu.png")   # as a finished download would

        with patch.object(self.service, "enqueue_download") as mock_enqueue:
            self.assertEqual(self.service.resolve_sprite_src(url), url)
            mock_enqueue.assert_not_called()
        self.assertFalse(self.service.is_servable("pikachu.png"))
        # A service starting now — the next launch — does serve it.
        self.assertTrue(
            SpriteCacheService(cache_dir=self.cache_path, assets_dir=self.tmpdir.name).is_servable("pikachu.png")
        )

    def test_resolve_sprite_src_handles_non_urls_and_local_paths(self) -> None:
        self.assertIsNone(self.service.resolve_sprite_src(None))
        self.assertEqual(self.service.resolve_sprite_src(""), "")
        self.assertEqual(self.service.resolve_sprite_src("/sprites/custom.png"), "/sprites/custom.png")

    def test_download_sprite_sync(self) -> None:
        url = "https://play.pokemonshowdown.com/sprites/gen5/mew.png"
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b"fake-png-content"

        with patch("requests.get", return_value=mock_response):
            success = self.service.download_sprite_sync(url, "mew.png")
            self.assertTrue(success)
            dest = self.cache_path / "mew.png"
            self.assertTrue(dest.exists())
            self.assertEqual(dest.read_bytes(), b"fake-png-content")
            self.assertTrue(self.service.is_cached("mew.png"))

    def test_prefetch_and_cache_stats(self) -> None:
        with patch.object(self.service, "enqueue_download") as mock_enqueue:
            count = self.service.prefetch(["pikachu", "charizard"])
            self.assertEqual(count, 2)
            self.assertEqual(mock_enqueue.call_count, 2)

        # Cache stats
        self.service.ensure_cache_dir()
        (self.cache_path / "a.png").write_bytes(b"1234")
        (self.cache_path / "b.png").write_bytes(b"123456")
        files, total_bytes = self.service.cache_stats()
        self.assertEqual(files, 2)
        self.assertEqual(total_bytes, 10)

        # Clear cache
        cleared = self.service.clear_cache()
        self.assertEqual(cleared, 2)
        files_after, bytes_after = self.service.cache_stats()
        self.assertEqual(files_after, 0)
        self.assertEqual(bytes_after, 0)

    def test_prefetch_urls_strips_sheet_fragments_and_deduplicates(self) -> None:
        urls = [
            "https://play.pokemonshowdown.com/sprites/itemicons-sheet.png#553",
            "https://play.pokemonshowdown.com/sprites/itemicons-sheet.png#101",
            "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/items/choice-scarf.png",
        ]
        with patch.object(self.service, "enqueue_download") as mock_enqueue:
            count = self.service.prefetch_urls(urls)
        self.assertEqual(count, 2)
        mock_enqueue.assert_any_call(
            "https://play.pokemonshowdown.com/sprites/itemicons-sheet.png", "itemicons-sheet.png"
        )
        mock_enqueue.assert_any_call(
            "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/items/choice-scarf.png",
            "item-choice-scarf.png",
        )

    def test_a_404ing_gen5_icon_self_heals_via_the_ani_fallback(self) -> None:
        # No hard-coded species list: any gen5 URL that 404s automatically retries the
        # ani directory in the background and, if that works, caches it under its own
        # filename — ready to be served starting the *next* launch.
        gen5_resp = MagicMock(status_code=404, content=b"")
        ani_resp = MagicMock(status_code=200, content=b"gif-bytes")

        def fake_get(url, **kwargs):
            return ani_resp if "/sprites/ani/" in url else gen5_resp

        with patch("requests.get", side_effect=fake_get):
            self.service._download_worker(
                "https://play.pokemonshowdown.com/sprites/gen5/staraptor-mega.png",
                "staraptor-mega.png",
            )

        self.assertFalse((self.cache_path / "staraptor-mega.png").exists())
        dest = self.cache_path / "staraptor-mega.gif"
        self.assertTrue(dest.exists())
        self.assertEqual(dest.read_bytes(), b"gif-bytes")
        self.assertTrue(self.service.is_cached("staraptor-mega.gif"))

    def test_a_sprite_found_nowhere_is_not_requeued_this_session(self) -> None:
        missing = MagicMock(status_code=404, content=b"")
        url = "https://play.pokemonshowdown.com/sprites/gen5/zeraora-mega.png"
        with patch("requests.get", return_value=missing):
            self.service._download_worker(url, "zeraora-mega.png")
        self.assertEqual(self.service.unavailable_count(), 1)

        with patch.object(self.service._executor, "submit") as submit:
            self.service.enqueue_download(url, "zeraora-mega.png")
            self.assertEqual(self.service.prefetch(["zeraora-mega"]), 0)
            submit.assert_not_called()

        # A new launch (a fresh service) gets to try again.
        fresh = SpriteCacheService(cache_dir=self.cache_path, assets_dir=self.tmpdir.name)
        self.assertEqual(fresh.unavailable_count(), 0)

    def test_a_network_error_on_the_primary_still_tries_the_fallback(self) -> None:
        import requests as _requests

        def fake_get(url, **kwargs):
            if "/sprites/gen5/" in url:
                raise _requests.ConnectionError("flaky")
            return MagicMock(status_code=200, content=b"gif-bytes")

        with patch("requests.get", side_effect=fake_get):
            self.service._download_worker(
                "https://play.pokemonshowdown.com/sprites/gen5/raichu-megay.png", "raichu-megay.png",
            )
        self.assertTrue((self.cache_path / "raichu-megay.gif").exists())
        self.assertEqual(self.service.unavailable_count(), 0)

    def test_a_healed_sprite_is_not_queued_again_on_later_launches(self) -> None:
        self.cache_path.mkdir(parents=True, exist_ok=True)
        (self.cache_path / "staraptor-mega.gif").write_bytes(b"gif-bytes")
        service = SpriteCacheService(cache_dir=self.cache_path, assets_dir=self.tmpdir.name)
        with patch.object(service, "enqueue_download") as mock_enqueue:
            self.assertEqual(service.prefetch(["staraptor-mega"]), 0)
            mock_enqueue.assert_not_called()

    def test_a_self_healed_fallback_is_served_from_the_next_launch(self) -> None:
        self.cache_path.mkdir(parents=True, exist_ok=True)
        (self.cache_path / "staraptor-mega.gif").write_bytes(b"gif-bytes")
        service = SpriteCacheService(cache_dir=self.cache_path, assets_dir=self.tmpdir.name)

        url = "https://play.pokemonshowdown.com/sprites/gen5/staraptor-mega.png"
        with patch.object(service, "enqueue_download") as mock_enqueue:
            self.assertEqual(service.resolve_sprite_src(url), "/sprites/staraptor-mega.gif")
            mock_enqueue.assert_not_called()

    def test_only_sprites_count_and_get_cleared(self) -> None:
        # A fresh checkout has only the tracked .gitkeep: Settings showed "1 sprite (0 KB)".
        self.service.ensure_cache_dir()
        (self.cache_path / ".gitkeep").write_text("")
        (self.cache_path / "mew.png.1234.tmp").write_bytes(b"partial")
        (self.cache_path / "empty.png").write_bytes(b"")
        self.assertEqual(self.service.cache_stats(), (0, 0))

        (self.cache_path / "mew.png").write_bytes(b"1234")
        self.assertEqual(self.service.cache_stats(), (1, 4))
        self.assertEqual(self.service.clear_cache(), 1)
        self.assertEqual(sorted(p.name for p in self.cache_path.iterdir()), [".gitkeep", "empty.png"])


class TestDaemonPool(unittest.TestCase):
    def test_jobs_run_on_daemon_threads_and_a_failing_one_does_not_stop_them(self):
        pool = _DaemonPool(max_workers=1, thread_name_prefix="t")
        self.addCleanup(pool.shutdown)
        done, seen = threading.Event(), []
        with self.assertLogs(level="WARNING"):
            pool.submit(int, "not a number")
            pool.submit(lambda: (seen.append(threading.current_thread().daemon), done.set()))
            self.assertTrue(done.wait(5))
        self.assertEqual(seen, [True])

    def test_shutdown_drops_what_is_waiting_and_refuses_more(self):
        pool = _DaemonPool(max_workers=1, thread_name_prefix="t")
        started, release, ran = threading.Event(), threading.Event(), []
        pool.submit(lambda: (started.set(), release.wait(5)))
        self.assertTrue(started.wait(5))
        pool.submit(ran.append, 1)
        pool.shutdown()
        release.set()
        pool._threads[0].join(5)
        self.assertEqual((ran, pool._threads[0].is_alive()), ([], False))
        with self.assertRaises(RuntimeError):
            pool.submit(ran.append, 2)


if __name__ == "__main__":
    unittest.main()


class TestAssetsDirIsServable(unittest.TestCase):
    """The assets path must be absolute or Flet quietly serves nothing from it.

    ``ft.run(assets_dir=...)`` resolves a *relative* path against the directory of
    ``sys.argv[0]``, not the working directory. "assets" therefore became
    ``src/pokemon_champions_planning_tool/assets``, which does not exist, so Flet
    discarded it and every ``/sprites/...`` request 404'd — while the cache wrote to
    ``./assets/sprites``. Nothing the cache downloaded was ever reachable.
    """

    def test_configured_paths_are_absolute(self):
        from pokemon_champions_planning_tool.config import DEFAULT_ASSETS_DIR, DEFAULT_SPRITE_CACHE_DIR

        self.assertTrue(Path(DEFAULT_ASSETS_DIR).is_absolute(), DEFAULT_ASSETS_DIR)
        self.assertTrue(Path(DEFAULT_SPRITE_CACHE_DIR).is_absolute(), DEFAULT_SPRITE_CACHE_DIR)

    def test_the_cache_lives_under_the_directory_flet_serves(self):
        """The served root and the write target must be the same tree, or they never meet."""
        import os

        if os.environ.get("PCPT_SPRITE_CACHE_DIR"):
            self.skipTest("cache directory overridden for this run")
        from pokemon_champions_planning_tool.config import DEFAULT_ASSETS_DIR, DEFAULT_SPRITE_CACHE_DIR

        self.assertEqual(Path(DEFAULT_SPRITE_CACHE_DIR).parent, Path(DEFAULT_ASSETS_DIR))
        self.assertEqual(Path(DEFAULT_SPRITE_CACHE_DIR).name, "sprites",
                         "the served URL prefix is /sprites/, set by get_local_src")


class TestSpriteControlUsesTheCache(unittest.TestCase):
    """The Sprite control is where the cache pays off; assert the wiring, not just the service."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cache_path = Path(self.tmpdir.name) / "sprites"
        self.cache_path.mkdir(parents=True)
        (self.cache_path / "pikachu.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        self.service = SpriteCacheService(cache_dir=self.cache_path, assets_dir=self.tmpdir.name)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_sprite_src_points_at_the_local_copy(self):
        from pokemon_champions_planning_tool.ui.components.sprite import Sprite

        url = "https://play.pokemonshowdown.com/sprites/gen5/pikachu.png"
        with patch("pokemon_champions_planning_tool.ui.components.sprite.resolve_sprite_src",
                   self.service.resolve_sprite_src):
            cached = Sprite(url, size=40)
            self.assertEqual(cached._image.src, "/sprites/pikachu.png")
            self.assertTrue(cached._image.visible)

            uncached = Sprite("https://play.pokemonshowdown.com/sprites/gen5/mew.png", size=40)
            self.assertEqual(uncached._image.src, "https://play.pokemonshowdown.com/sprites/gen5/mew.png")

            cached.set_src("https://play.pokemonshowdown.com/sprites/gen5/pikachu.png")
            self.assertEqual(cached._image.src, "/sprites/pikachu.png", "set_src resolves too")

    def test_no_url_still_falls_back_to_the_icon(self):
        from pokemon_champions_planning_tool.ui.components.sprite import Sprite

        blank = Sprite(None, size=40)
        self.assertEqual(blank._image.src, "")
        self.assertFalse(blank._image.visible)
        self.assertTrue(blank._fallback.visible)


class TestPrepareSpriteCacheDir(unittest.TestCase):
    def test_creates_the_directory(self):
        import tempfile

        from pokemon_champions_planning_tool.main import prepare_sprite_cache_dir

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "assets" / "sprites"
            self.assertTrue(prepare_sprite_cache_dir(target))
            self.assertTrue(target.is_dir())

    def test_an_unwritable_location_does_not_stop_the_app(self):
        # A macOS .app opened from Finder runs in the read-only "/".
        from unittest import mock

        from pokemon_champions_planning_tool.main import prepare_sprite_cache_dir

        with mock.patch.object(Path, "mkdir", side_effect=PermissionError(13, "Read-only file system")), \
                self.assertLogs("pokemon_champions_planning_tool.main", "WARNING") as logs:
            self.assertFalse(prepare_sprite_cache_dir("/assets/sprites"))
        self.assertIn("Sprite cache disabled", logs.output[0])
