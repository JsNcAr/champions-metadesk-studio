"""Pokémon records."""

from __future__ import annotations

from sqlmodel import Session, select

from ....domain.entities.pokemon import Pokemon
from ..models import (
    PokemonRecord,
)
from .base import utc_now


class PlaceholderPokemonError(ValueError):
    """A Pokémon without PokéAPI data was about to be stored as if it were real."""


class PokemonRepository:
    """CRUD helpers for Pokemon records."""

    def __init__(self, session: Session):
        self.session = session

    def upsert(self, pokemon: Pokemon) -> PokemonRecord:
        existing_record = self.session.get(PokemonRecord, pokemon.canonical_id)
        # A placeholder never overwrites real data: the worst that can happen is that
        # a stale placeholder is stored beside nothing, and the repair pass fixes that.
        if existing_record is not None and pokemon.is_stub and not existing_record.to_domain().is_stub:
            return existing_record
        new_record = PokemonRecord.from_domain(pokemon)

        if existing_record is None:
            self.session.add(new_record)
            self.session.commit()
            self.session.refresh(new_record)
            return new_record

        for field_name in (
            "display_name",
            "species_name",
            "form_name",
            "dex_number",
            "types",
            "sprite_url",
            "hp",
            "attack",
            "defense",
            "special_attack",
            "special_defense",
            "speed",
            "abilities",
            "moves",
            "available_forms",
            "is_placeholder",
        ):
            setattr(existing_record, field_name, getattr(new_record, field_name))

        existing_record.updated_at = utc_now()
        self.session.add(existing_record)
        self.session.commit()
        self.session.refresh(existing_record)
        return existing_record

    def get(self, canonical_id: str) -> PokemonRecord | None:
        return self.session.get(PokemonRecord, canonical_id)

    def list_all(self) -> list[PokemonRecord]:
        return list(self.session.exec(select(PokemonRecord).order_by(PokemonRecord.display_name)))
