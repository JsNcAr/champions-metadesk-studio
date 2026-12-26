"""A team slot or a parsed paste slot as a ``PokemonState``, so the entry points (Teams,
Meta, Box, Plans) never touch the damage engine directly."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from ..domain.calc_state import PokemonState
from .damage_calc_service import build_from_roster_member, build_from_slot


def _points_app_keys(points: Any) -> dict[str, int]:
    return {str(k): int(v) for k, v in dict(points or {}).items() if int(v) > 0}


def pokemon_from_slot(slot: Any, catalogs: Any, *, source: str = "") -> PokemonState | None:
    """From a team ``SlotModel``: mega form, item, ability, moves, points and nature."""
    built = build_from_slot(slot, catalogs)
    if built is None:
        return None
    member = slot.member
    moves = [m.name for m in (member.moveset or []) if getattr(m, "name", None)][:4]
    moves += [None] * (4 - len(moves))
    item = slot.item.display_name if getattr(slot, "item", None) is not None else (built.pokemon.item or None)
    return PokemonState(
        species=built.species.canonical_id, nature=(member.nature or "hardy").lower(), points=_points_app_keys(getattr(member, "points", None)),
        ability=built.pokemon.ability, item=built.pokemon.item or item, moves=moves, source=source, assumptions=list(built.assumptions),
    )


def pokemon_from_parsed(parsed_slot: Any, canonical_id: str, catalogs: Any, *, source: str = "") -> PokemonState | None:
    """From a roster member and, when present, its paste slot (``ParsedSlot``)."""
    built = build_from_roster_member(SimpleNamespace(canonical_id=canonical_id, species_name=""), parsed_slot, catalogs)
    if built is None:
        return None
    moves = [m for m in (getattr(parsed_slot, "moves", ()) or ()) if m][:4] if parsed_slot is not None else []
    moves += [None] * (4 - len(moves))
    nature = (getattr(parsed_slot, "nature", None) or "hardy").lower() if parsed_slot is not None else "hardy"
    return PokemonState(
        species=built.species.canonical_id, nature=nature, points=_points_app_keys(getattr(parsed_slot, "points", None) if parsed_slot is not None else None),
        ability=built.pokemon.ability, item=built.pokemon.item, moves=moves, source=source, assumptions=list(built.assumptions),
    )
