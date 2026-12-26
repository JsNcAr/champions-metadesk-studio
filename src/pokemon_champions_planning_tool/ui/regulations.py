"""The regulations to offer in a picker: the stored tournaments', or the built-in list."""

from __future__ import annotations

from collections.abc import Callable

from sqlmodel import Session

from ..domain.formats import CHAMPIONS_REGULATIONS, DEFAULT_REGULATION
from ..infrastructure.database.repositories import TournamentRepository

SessionFactory = Callable[[], Session]


def latest_regulation(session_factory: SessionFactory | None) -> str:
    if session_factory is not None:
        try:
            with session_factory() as session:
                return TournamentRepository(session).get_latest_regulation()
        except Exception:  # noqa: BLE001 - a picker still opens without the database
            pass
    return DEFAULT_REGULATION


def available_regulations(session_factory: SessionFactory | None) -> list[str]:
    """Newest first."""
    if session_factory is not None:
        try:
            with session_factory() as session:
                return TournamentRepository(session).list_regulations_by_date()
        except Exception:  # noqa: BLE001
            pass
    return list(reversed(CHAMPIONS_REGULATIONS))
