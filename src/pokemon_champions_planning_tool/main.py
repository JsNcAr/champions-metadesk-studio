import logging
import os
import sys
from pathlib import Path

from pokemon_champions_planning_tool import flet_client
from pokemon_champions_planning_tool.brand import install_linux_desktop_entry, install_web_icons
from pokemon_champions_planning_tool.config import DEFAULT_ASSETS_DIR, DEFAULT_SPRITE_CACHE_DIR, EMBEDDED
from pokemon_champions_planning_tool.infrastructure.database.database import initialize_database, get_session
from pokemon_champions_planning_tool.services.catalog_bootstrap import bootstrap_catalogues, refresh_catalogues
from pokemon_champions_planning_tool.services.terminal_shell import TerminalShell
from pokemon_champions_planning_tool.logs import setup_logging
from pokemon_champions_planning_tool.storage import (
    apply_pending_restore,
    backup_before_upgrade,
    migrate_legacy_data,
    prepare_data_dir,
)

log = logging.getLogger(__name__)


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
