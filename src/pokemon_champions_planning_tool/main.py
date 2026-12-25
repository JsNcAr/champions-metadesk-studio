import logging
import os
import sys
from pathlib import Path

from pokemon_champions_planning_tool import flet_client
from pokemon_champions_planning_tool.brand import install_linux_desktop_entry, install_web_icons
from pokemon_champions_planning_tool.config import DEFAULT_ASSETS_DIR, DEFAULT_SPRITE_CACHE_DIR, EMBEDDED
from pokemon_champions_planning_tool.infrastructure.database.database import initialize_database, get_session
from pokemon_champions_planning_tool.services.champions_catalog_service import sync_champions_catalog_on_startup
from pokemon_champions_planning_tool.services.items_catalog_service import sync_items_catalog
from pokemon_champions_planning_tool.services.move_catalog_service import sync_move_catalog_on_startup
from pokemon_champions_planning_tool.services.species_catalog_service import sync_species_catalog_on_startup
from pokemon_champions_planning_tool.services.pokemon_import_service import refresh_stub_pokemon
from pokemon_champions_planning_tool.services.app_state import check_due
from pokemon_champions_planning_tool.services.terminal_shell import TerminalShell
from pokemon_champions_planning_tool.logs import setup_logging
from pokemon_champions_planning_tool.storage import (
    apply_pending_restore,
    backup_before_upgrade,
    migrate_legacy_data,
    prepare_data_dir,
)

log = logging.getLogger(__name__)


# Kept under its old name: the startup checks below and older tests import it from here.
_startup_check_due = check_due


def _empty_table(session, table: str) -> bool:
    """Is there anything at all in this table? Not a count — it stops at the first row."""
    from sqlalchemy import text

    return session.exec(text(f"SELECT 1 FROM {table} LIMIT 1")).first() is None


CATALOGUE_TABLES = ("champions_species", "item_records", "moves", "species_catalog")


def catalogues_missing(session) -> bool:
    """True on a first launch: at least one catalogue has never been downloaded."""
    return any(_empty_table(session, table) for table in CATALOGUE_TABLES)


def bootstrap_catalogues(session) -> None:
    """Fetch the catalogues that have never been downloaded (the very first launch).

    A catalogue that is merely stale is left to ``refresh_catalogues``. Both run on a
    worker once the window is up; the GUI opens on whatever is already stored, so a slow
    or unreachable PokéAPI/Showdown delays data rather than the window.
    """
    def _empty(table: str) -> bool:
        return _empty_table(session, table)

    if _empty("champions_species"):
        if _startup_check_due(session, "startup.champions_checked_at"):
            sync_champions_catalog_on_startup(session)
    if _empty("item_records"):
        if _startup_check_due(session, "startup.items_checked_at"):
            sync_items_catalog(session)
    if _empty("moves"):
        sync_move_catalog_on_startup(session)
    if _empty("species_catalog"):
        sync_species_catalog_on_startup(session)


def refresh_catalogues(session) -> set[str]:
    """The daily PokéAPI/Showdown refresh and the placeholder repair.

    Safe to run on a worker thread. Returns the catalogue kinds that actually changed
    (the ``CATALOGS_RELOADED`` vocabulary), so the caller can tell the views what to
    reload; an unchanged catalogue returns nothing and no view is disturbed.
    """
    changed: set[str] = set()
    # PokéAPI and Showdown are only asked once a day; Settings can force a refresh any
    # time. Without the gate an offline start waited on both timeouts.
    if _startup_check_due(session, "startup.champions_checked_at"):
        if sync_champions_catalog_on_startup(session).get("added"):
            changed.add("champions")
            from pokemon_champions_planning_tool.services.mega_evolution_service import sync_all_champions_megas_on_startup

            if sync_all_champions_megas_on_startup(session).get("added"):
                changed.add("megas")
    if _startup_check_due(session, "startup.items_checked_at"):
        if sync_items_catalog(session).get("status") == "synced":
            changed.add("items")
    if sync_move_catalog_on_startup(session).get("status") == "synced":
        changed.add("moves")
    if sync_species_catalog_on_startup(session).get("status") == "synced":
        changed.add("species")
    try:
        refresh_stub_pokemon(session)
    except Exception as exc:  # noqa: BLE001 - repair is best-effort
        log.warning(f"Box data repair skipped: {exc}")
    return changed


def prepare_sprite_cache_dir(path: str | Path = DEFAULT_SPRITE_CACHE_DIR) -> bool:
    """Create the sprite cache directory; False if it cannot be created.

    Flet drops assets_dir when the directory is missing, and then serves nothing from
    it, the sprite cache included, so it must exist before ``ft.run``. The path is
    relative to the working directory by default, which a packaged app does not choose:
    a macOS .app opened from Finder starts in the read-only ``/``. That must not stop
    the app from opening. Without the directory, sprites simply load from the CDN.
    """
    try:
        Path(path).mkdir(parents=True, exist_ok=True)
        return True
    except OSError as exc:
        log.warning(f"Sprite cache disabled: cannot create {path} ({exc}).")
        return False


def run():
    # The data folder first (a packaged build's per-user folder), then the log in it. Then,
    # before anything opens the database: a restore staged in Settings, an older packaged
    # build's data copied in, and a backup if this version is about to upgrade the schema.
    prepare_data_dir()
    setup_logging()
    apply_pending_restore()
    migrate_legacy_data()
    backup_before_upgrade()
    initialize_database()

    if EMBEDDED:   # a `flet build` app: the Flutter host already is the window
        run_embedded()
        return

    if "--cli" in sys.argv:
        with get_session() as session:
            bootstrap_catalogues(session)
            refresh_catalogues(session)
        TerminalShell().run()
        return

    import flet as ft
    from pokemon_champions_planning_tool.ui.app import main as gui_main

    if prepare_sprite_cache_dir():
        install_web_icons(DEFAULT_ASSETS_DIR)   # the browser tab and web-app icons: the app's logo, not Flet's

    view_mode = ft.AppView.WEB_BROWSER if "--web" in sys.argv else ft.AppView.FLET_APP
    if view_mode == ft.AppView.FLET_APP:
        # Linux: run Flet's client under the app's own ID, and give that ID the app's icon, before the
        # window opens (the dock matches the window to its .desktop entry by app ID).
        own_client = flet_client.prepare()
        if own_client:
            os.environ["FLET_VIEW_PATH"] = own_client
            install_linux_desktop_entry(flet_client.APP_ID)
    ft.run(gui_main, view=view_mode, port=8550, assets_dir=DEFAULT_ASSETS_DIR)


def run_embedded() -> None:
    """A native app made by `flet build`. Its host shows the window and serves its bundled assets,
    so there is no view to choose, no Flet client to prepare and no web icons to install; --cli and
    --web need a run from source or a pip install."""
    import flet as ft
    from pokemon_champions_planning_tool.ui.app import main as gui_main

    ignored = [a for a in ("--cli", "--web") if a in sys.argv]
    if ignored:
        log.warning("%s isn't available in the desktop app; run it from source or a pip install", " and ".join(ignored))
    prepare_sprite_cache_dir()
    if sys.platform.startswith("linux"):
        install_linux_desktop_entry(flet_client.APP_ID)   # flet build gives Linux no desktop entry or icon
    ft.run(gui_main, assets_dir=DEFAULT_ASSETS_DIR)


if __name__ == "__main__":
    run()
