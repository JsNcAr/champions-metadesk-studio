"""Flet application entry point: theme, context, shell, views, startup sync."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import flet as ft

from .. import __version__, storage
from ..brand import WINDOW_ICON
from ..config import APP_NAME, DEFAULT_PREFERENCES_FILENAME
from ..infrastructure.database.database import get_session
from ..services.catalog_bootstrap import bootstrap_catalogues, catalogues_missing, refresh_catalogues
from ..services.tournament_service import TournamentService
from ..services import update_check
from ..services.tournament_sync_service import sync_tournaments_once_per_process
from . import events
from .catalogs import Catalogs
from .context import AppContext
from .preferences import Preferences
from .shell import AppShell
from .theme import apply_theme
from .views.box import BoxView
from .views.calc import CalcStore, CalcView
from .views.meta import MetaView
from .views.plans import PlanStore
from .views.plans.view import PlansView
from .views.settings import SettingsView
from .views.team import TeamStore
from .views.team.view import TeamView

log = logging.getLogger(__name__)

SEED_FILE_PATH = Path(__file__).parent.parent / "data" / "seed_tournaments.json"

# Headless smoke tests switch this off so construction never touches the network.
STARTUP_SYNC_ENABLED = True


def _seed_once() -> None:
    """Load the bundled tournament dataset the first time the app runs."""
    try:
        with get_session() as session:
            TournamentService(session, seed_file_path=SEED_FILE_PATH)
    except Exception as exc:  # noqa: BLE001 - seeding is best-effort
        log.warning(f"Tournament seed check skipped: {exc}", exc_info=exc)


def _start_catalogue_refresh(ctx: AppContext, shell: AppShell) -> None:
    """Download catalogues after the window is up, not before it.

    Nothing blocks ``ft.run`` any more: a first launch opens on an empty database with a
    banner and fills in as the data arrives, and a later launch only refreshes what has
    gone stale. Before this, a fresh install showed no window at all until four downloads
    had finished.
    """

    with get_session() as session:
        first_run = catalogues_missing(session)
    if first_run:
        shell.set_status("Setting up — downloading the Pokédex, moves and items. The app fills in as it arrives.", "info")

    def work() -> set[str]:
        with get_session() as session:
            if first_run:
                bootstrap_catalogues(session)
            return refresh_catalogues(session)

    def done(changed: set[str]) -> None:
        if first_run:
            with get_session() as session:
                missing = catalogues_missing(session)
            if missing:
                shell.set_status("Some Pokédex data could not be downloaded. Retry from Settings once you are online.", "warning",
                                 action_label="Settings", on_action=lambda: shell.navigate("settings"))
            else:
                shell.clear_status()
        # One event per kind, so a view reloads for the catalogue it actually reads.
        for kind in sorted(changed):
            ctx.bus.emit(events.CATALOGS_RELOADED, kind)

    def failed(exc: BaseException) -> None:
        log.warning(f"Startup catalogue refresh skipped: {exc}", exc_info=exc)
        if first_run:
            shell.set_status(f"Could not download the Pokédex data: {exc}", "error",
                             action_label="Settings", on_action=lambda: shell.navigate("settings"))

    ctx.run_in_background(work, on_done=done, on_error=failed)


def _start_sprite_prefetch(ctx: AppContext) -> None:
    """Cache the sprites the app draws (box, tournament rosters, Mega forms, held items) to
    disk quietly in the background.

    In ``asset`` mode (source / ``--web``) cached files are served from ``/sprites/`` on the
    next launch (required on web, where ``Cross-Origin-Embedder-Policy: require-corp`` blocks
    cross-origin Showdown sprites). In ``file`` mode (``flet build`` desktop apps) cached
    files are loaded directly from disk via Flutter's ``Image.file`` as soon as they finish
    downloading and on every offline launch thereafter.
    """

    def work() -> int:
        from ..domain.item_sprites import ITEM_SHEET_URL
        from ..services.sprite_cache_service import sprite_cache
        from .views.settings.store import item_sprite_urls, sprite_prefetch_targets

        with get_session() as session:
            species = sprite_prefetch_targets(session)
            item_urls = item_sprite_urls(session)
        # Showdown's item sheet covers items PokéAPI has no art for (Champions Mega Stones…);
        # item_urls covers both PokéAPI item PNGs and the sheet once items are synced.
        return sprite_cache.prefetch(species) + sprite_cache.prefetch_urls([*item_urls, ITEM_SHEET_URL])

    def failed(exc: BaseException) -> None:
        log.warning(f"Sprite prefetch skipped: {exc}", exc_info=exc)

    ctx.run_in_background(work, on_done=lambda _n: None, on_error=failed)


def _start_background_sync(ctx: AppContext) -> None:
    """Sync tournament data once per process without blocking the UI."""

    def work(relay):
        return sync_tournaments_once_per_process(max_age_days=365, include_official=True, on_progress=relay)

    def done(result) -> None:
        if result is None:  # another session already ran it
            return
        log.info(f"Startup tournament sync completed: {result}")
        ctx.bus.emit(events.META_SYNCED, result)

    def failed(exc: BaseException) -> None:
        log.warning(f"Startup tournament sync skipped/failed: {exc}", exc_info=exc)

    ctx.sync_tournaments(work, on_done=done, on_error=failed)


UPDATE_CHECK_DELAY_S = 5   # after the catalogue refresh and the sync have started


def _start_update_check(ctx: AppContext) -> None:
    """Ask GitHub, at most once a day, whether a newer release is out; tell the user once
    per version. Never downloads anything. Off when Settings' switch is off."""
    if ctx.prefs.get(update_check.PREF_ENABLED, True) is False:
        return

    def work():
        time.sleep(UPDATE_CHECK_DELAY_S)
        with get_session() as session:
            release = update_check.check_for_update(session)
            return release if release is not None and update_check.claim_notification(session, release) else None

    def done(release) -> None:
        ctx.bus.emit(events.UPDATE_CHECKED, release)
        if release is not None:
            show_update_toast(ctx, release)

    ctx.run_in_background(work, on_done=done, on_error=lambda exc: log.warning("Update check failed: %s", exc))


def show_update_toast(ctx: AppContext, release: update_check.Release) -> None:
    from .tasks import open_url

    ctx.toast(f"Version {release.version} is available (you have {__version__})", "info",
              action="Download", on_action=lambda: open_url(ctx.page, release.url))


def _install_shutdown_hooks(page: ft.Page, ctx: AppContext) -> None:
    """Flush pending writes however the session ends.

    Some saves are deliberately delayed (the calculator writes 500 ms after the last edit).
    A web session ends with disconnect/close events; a desktop window may take the process
    down before those arrive, so the interpreter's exit runs the hooks as well. Being sent to
    the background (minimised, phone app switched) flushes too, since the OS may end it there.
    """
    import atexit

    page.on_disconnect = lambda _e: ctx.run_shutdown_hooks()
    page.on_close = lambda _e: ctx.run_shutdown_hooks()
    page.on_app_lifecycle_state_change = lambda _e: ctx.run_shutdown_hooks()
    atexit.register(ctx.run_shutdown_hooks)


def main(page: ft.Page) -> None:
    page.title = APP_NAME
    if not getattr(page, "web", False) and WINDOW_ICON.is_file():   # stand-in pages (smoke test) have no `web`
        page.window.icon = str(WINDOW_ICON)   # the taskbar and title-bar icon (Flet applies it on Windows)
    page.on_error = lambda e: log.error("UI error: %s", e.data)
    apply_theme(page)
    page.padding = 0

    _seed_once()
    ctx = AppContext(page)
    ctx.prefs = Preferences(Path(DEFAULT_PREFERENCES_FILENAME))
    _install_shutdown_hooks(page, ctx)
    ctx.catalogs = Catalogs.load()
    # Subscribed before any view so a reloaded catalogue is in place when views react.
    ctx.bus.on(events.CATALOGS_RELOADED, lambda _kind: setattr(ctx, "catalogs", Catalogs.load()))
    shell = AppShell(ctx)

    box_view = BoxView(ctx)
    shell.register_view("box", label="Box", icon=ft.Icons.INVENTORY_2_OUTLINED, selected_icon=ft.Icons.INVENTORY_2,
                        control=box_view, on_activate=box_view.ensure_loaded)
    team_store = TeamStore(ctx.catalogs, formats=ctx.formats)
    shell.register_view("team", label="Teams", icon=ft.Icons.GROUPS_OUTLINED, selected_icon=ft.Icons.GROUPS,
                        factory=lambda: TeamView(ctx, team_store),
                        on_activate=lambda: getattr(shell.get_view("team"), "ensure_loaded", lambda: None)())
    shell.register_view("meta", label="Meta", icon=ft.Icons.EMOJI_EVENTS_OUTLINED, selected_icon=ft.Icons.EMOJI_EVENTS,
                        factory=lambda: MetaView(ctx),
                        on_activate=lambda: getattr(shell.get_view("meta"), "ensure_loaded", lambda: None)())
    shell.register_view("calc", label="Calc", icon=ft.Icons.CALCULATE_OUTLINED, selected_icon=ft.Icons.CALCULATE,
                        factory=lambda: CalcView(ctx, CalcStore(ctx.catalogs, prefs=ctx.prefs, team_store=team_store, formats=ctx.formats)),
                        on_activate=lambda: getattr(shell.get_view("calc"), "ensure_loaded", lambda: None)())
    shell.register_view("plans", label="Plans", icon=ft.Icons.ASSIGNMENT_OUTLINED, selected_icon=ft.Icons.ASSIGNMENT,
                        factory=lambda: PlansView(ctx, PlanStore(ctx.catalogs, team_store=team_store), team_store),
                        on_activate=lambda: getattr(shell.get_view("plans"), "ensure_loaded", lambda: None)())
    shell.register_view("settings", label="Settings", icon=ft.Icons.SETTINGS_OUTLINED, selected_icon=ft.Icons.SETTINGS,
                        factory=lambda: SettingsView(ctx),
                        on_activate=lambda: getattr(shell.get_view("settings"), "refresh", lambda: None)(), in_rail=False)
    shell.register_settings(lambda: shell.navigate("settings"))

    # The frame goes up first: mounting the shell paints the rail and the empty content
    # host straight away, so navigating (which builds and fills the Box) happens against a
    # window the user can already see rather than a blank one.
    page.add(shell)
    shell.navigate("box")
    if storage.LAST_MIGRATION is not None:   # once: the first launch after the data folder moved
        ctx.toast(f"Your data now lives in {Path(DEFAULT_PREFERENCES_FILENAME).resolve().parent} "
                  f"(copied from {storage.LAST_MIGRATION}; the old files were left in place)", "info")
        storage.LAST_MIGRATION = None   # one notice, not one per window (the web build opens many)
    if storage.LAST_RESTORE is not None:
        restored = storage.LAST_RESTORE
        made = f" from {restored.created_at.astimezone():%d %b %Y %H:%M}" if restored.created_at else ""
        saved = f"; your previous data was saved to {restored.saved_to}" if restored.saved_to else ""
        ctx.toast(f"Restored the backup{made}{saved}", "success")
        storage.LAST_RESTORE = None

    async def _prewarm_views() -> None:
        """Build the other views while the app is idle, so switching to them is instant.

        Yields between each: built back to back they blocked the loop for a quarter of a
        second right when the Box is still drawing and the user may already be clicking.
        """
        import asyncio
        await asyncio.sleep(0.25)
        for k in ("team", "meta", "calc", "plans", "settings"):
            try:
                # Built, mounted hidden and loaded, so the first visit costs a later one.
                shell.preload(k, activate=True)
            except Exception:  # noqa: BLE001 - a view that fails here is built again on its first visit
                log.debug("Prewarming the %s view failed", k, exc_info=True)
            await asyncio.sleep(0)

    page.run_task(_prewarm_views)

    if STARTUP_SYNC_ENABLED:
        # Re-warm the disk sprite cache when first-launch catalogues land, new tournament
        # teams arrive, or the user adds Pokémon to their box.
        ctx.bus.on(events.CATALOGS_RELOADED,
                   lambda kind: _start_sprite_prefetch(ctx) if kind in ("champions", "items", "species") else None)
        ctx.bus.on(events.META_SYNCED, lambda _res: _start_sprite_prefetch(ctx))
        ctx.bus.on(events.BOX_CHANGED, lambda _payload: _start_sprite_prefetch(ctx))
        _start_catalogue_refresh(ctx, shell)
        _start_sprite_prefetch(ctx)
        _start_background_sync(ctx)
        _start_update_check(ctx)
