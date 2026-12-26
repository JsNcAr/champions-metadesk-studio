"""The reference catalogues at startup: what a first launch downloads, and the daily refresh."""

from __future__ import annotations

import logging

from .app_state import check_due
from .champions_catalog_service import sync_champions_catalog_on_startup
from .items_catalog_service import sync_items_catalog
from .move_catalog_service import sync_move_catalog_on_startup
from .pokemon_import_service import refresh_stub_pokemon
from .species_catalog_service import sync_species_catalog_on_startup

log = logging.getLogger(__name__)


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
        if check_due(session, "startup.champions_checked_at"):
            sync_champions_catalog_on_startup(session)
    if _empty("item_records"):
        if check_due(session, "startup.items_checked_at"):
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
    if check_due(session, "startup.champions_checked_at"):
        if sync_champions_catalog_on_startup(session).get("added"):
            changed.add("champions")
            from .mega_evolution_service import sync_all_champions_megas_on_startup

            if sync_all_champions_megas_on_startup(session).get("added"):
                changed.add("megas")
    if check_due(session, "startup.items_checked_at"):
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
