"""The box."""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from sqlmodel import Session, select

from ....domain.entities.box_entry import BoxEntry
from ....domain.pokemon_identity import format_api_name
from ..models import (
    BoxEntryRecord,
    PokemonRecord,
    TeamMemberRecord,
)
from .base import utc_now
from .pokemon import PlaceholderPokemonError, PokemonRepository


class BoxRepository:
    """CRUD helpers for the user's box entries.

    Uniqueness rule (enforced here, not at DB level):
    - At most ONE non-planned entry per ``pokemon_canonical_id``.
    - Planned (ghost) entries are not subject to this constraint.
    """

    def __init__(self, session: Session):
        self.session = session
        self.pokemon_repository = PokemonRepository(session)

    def upsert_box_entry(self, box_entry: BoxEntry, *, allow_placeholder: bool = False) -> BoxEntryRecord:
        """Store an owned entry. A placeholder Pokémon is refused unless the caller says the
        gap is intentional (an import while PokéAPI is unreachable) — that is how a
        zero-stat "Pokémon" once ended up in the box unnoticed."""
        if box_entry.pokemon.is_stub and not allow_placeholder:
            raise PlaceholderPokemonError(f"{box_entry.pokemon.display_name} has no PokéAPI data; fetch it before storing it in the box")
        self.pokemon_repository.upsert(box_entry.pokemon)
        # Enforce uniqueness only for real (non-planned) entries
        if not box_entry.is_planned:
            existing_record = self.session.exec(
                select(BoxEntryRecord).where(
                    BoxEntryRecord.pokemon_canonical_id == box_entry.pokemon.canonical_id,
                    BoxEntryRecord.is_planned == False,  # noqa: E712
                )
            ).first()
        else:
            existing_record = None

        new_record = BoxEntryRecord.from_domain(box_entry)

        if existing_record is None:
            self.session.add(new_record)
            self.session.commit()
            self.session.refresh(new_record)
            return new_record

        existing_record.pokemon_canonical_id = new_record.pokemon_canonical_id
        existing_record.notes = new_record.notes
        existing_record.tags = new_record.tags
        existing_record.is_favorite = new_record.is_favorite
        existing_record.is_planned = new_record.is_planned
        existing_record.updated_at = utc_now()
        self.session.add(existing_record)
        self.session.commit()
        self.session.refresh(existing_record)
        return existing_record

    def create_planned_entry(self, box_entry: BoxEntry, *, allow_placeholder: bool = False) -> BoxEntryRecord:
        """Insert a ghost/template entry (is_planned=True) without uniqueness checks."""
        if box_entry.pokemon.is_stub and not allow_placeholder:
            raise PlaceholderPokemonError(f"{box_entry.pokemon.display_name} has no PokéAPI data; fetch it before storing it in the box")
        self.pokemon_repository.upsert(box_entry.pokemon)
        record = BoxEntryRecord.from_domain(box_entry)
        record.is_planned = True
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def get_by_canonical_id(self, canonical_id: str) -> BoxEntryRecord | None:
        """Returns the real (non-planned) entry for a canonical ID, if any."""
        return self.session.exec(
            select(BoxEntryRecord).where(
                BoxEntryRecord.pokemon_canonical_id == canonical_id,
                BoxEntryRecord.is_planned == False,  # noqa: E712
            )
        ).first()

    def resolve(self, identifier: str) -> BoxEntryRecord | None:
        normalized_identifier = identifier.strip()
        if not normalized_identifier:
            return None

        try:
            val_uuid = UUID(normalized_identifier)
            record = self.session.get(BoxEntryRecord, val_uuid)
            if record is not None:
                return record
        except ValueError:
            pass

        canonical_id = format_api_name(normalized_identifier) or normalized_identifier
        record = self.get_by_canonical_id(canonical_id)
        if record is not None:
            return record

        lowered_identifier = normalized_identifier.lower()
        for box_entry in self.list_all():
            pokemon_record = self.pokemon_repository.get(box_entry.pokemon_canonical_id)
            if pokemon_record is not None and pokemon_record.display_name.lower() == lowered_identifier:
                return box_entry

        return None

    def list_all(self, include_planned: bool = False) -> list[BoxEntryRecord]:
        """Returns all real box entries sorted by creation date.

        Set ``include_planned=True`` to also return ghost/template entries.
        """
        stmt = select(BoxEntryRecord)
        if not include_planned:
            stmt = stmt.where(BoxEntryRecord.is_planned == False)  # noqa: E712
        records = list(self.session.exec(stmt))
        return sorted(records, key=lambda r: r.created_at)

    def load_entry(self, identifier: str) -> BoxEntry | None:
        record = self.resolve(identifier)
        if record is None:
            return None

        pokemon_record = self.pokemon_repository.get(record.pokemon_canonical_id)
        if pokemon_record is None:
            return None

        return record.to_domain(pokemon_record.to_domain())

    get = load_entry

    def list_entries(self, include_planned: bool = False) -> list[BoxEntry]:
        """Returns hydrated BoxEntry domain objects in creation order, in one query.

        ``include_planned=False`` (default) mirrors the main box grid behaviour —
        ghost entries are hidden unless explicitly requested.
        """
        stmt = select(BoxEntryRecord, PokemonRecord).join(
            PokemonRecord, BoxEntryRecord.pokemon_canonical_id == PokemonRecord.canonical_id
        )
        if not include_planned:
            stmt = stmt.where(BoxEntryRecord.is_planned == False)  # noqa: E712
        rows = sorted(self.session.exec(stmt).all(), key=lambda pair: pair[0].created_at)
        return [record.to_domain(pokemon.to_domain()) for record, pokemon in rows]

    def list_entries_by_ids(self, box_entry_ids: Iterable[UUID]) -> dict[UUID, BoxEntry]:
        """Hydrate just these entries, keyed by id, in one query.

        A team has at most six slots; reading and validating the whole box to look them
        up cost the same whether the box held six Pokémon or six hundred. Planned entries
        are included — a slot may hold one.
        """
        ids = list(dict.fromkeys(box_entry_ids))
        if not ids:
            return {}
        stmt = (
            select(BoxEntryRecord, PokemonRecord)
            .join(PokemonRecord, BoxEntryRecord.pokemon_canonical_id == PokemonRecord.canonical_id)
            .where(BoxEntryRecord.box_entry_id.in_(ids))
        )
        return {
            record.box_entry_id: record.to_domain(pokemon.to_domain())
            for record, pokemon in self.session.exec(stmt).all()
        }

    def update_many(
        self,
        box_entry_ids: Iterable[UUID],
        *,
        add_tags: Iterable[str] = (),
        remove_tags: Iterable[str] = (),
        is_favorite: bool | None = None,
        is_planned: bool | None = None,
        notes: str | None = None,
    ) -> int:
        """Apply the same metadata change to several entries in one commit."""
        ids = list(box_entry_ids)
        if not ids:
            return 0
        add = [t.strip() for t in add_tags if t and t.strip()]
        remove = {t.strip().lower() for t in remove_tags if t and t.strip()}
        records = self.session.exec(
            select(BoxEntryRecord).where(BoxEntryRecord.box_entry_id.in_(ids))
        ).all()
        for record in records:
            tags = [t for t in (record.tags or []) if t.lower() not in remove]
            for tag in add:
                if tag.lower() not in {t.lower() for t in tags}:
                    tags.append(tag)
            record.tags = tags
            if is_favorite is not None:
                record.is_favorite = is_favorite
            if is_planned is not None:
                record.is_planned = is_planned
            if notes is not None:
                record.notes = notes
            record.updated_at = utc_now()
            self.session.add(record)
        self.session.commit()
        return len(records)

    def delete_many(self, box_entry_ids: Iterable[UUID]) -> int:
        """Delete entries and every team member referencing them, in one commit."""
        ids = list(box_entry_ids)
        if not ids:
            return 0
        members = self.session.exec(
            select(TeamMemberRecord).where(TeamMemberRecord.box_entry_id.in_(ids))
        ).all()
        for member in members:
            self.session.delete(member)
        records = self.session.exec(
            select(BoxEntryRecord).where(BoxEntryRecord.box_entry_id.in_(ids))
        ).all()
        for record in records:
            self.session.delete(record)
        self.session.commit()
        return len(records)

    def update_metadata(
        self,
        identifier: str,
        *,
        notes: str | None = None,
        tags: list[str] | None = None,
        is_favorite: bool | None = None,
        is_planned: bool | None = None,
    ) -> BoxEntryRecord | None:
        record = self.resolve(identifier)
        if record is None:
            return None

        if notes is not None:
            record.notes = notes
        if tags is not None:
            record.tags = tags
        if is_favorite is not None:
            record.is_favorite = is_favorite
        if is_planned is not None:
            record.is_planned = is_planned

        record.updated_at = utc_now()
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def delete_by_canonical_id(self, canonical_id: str) -> bool:
        record = self.get_by_canonical_id(canonical_id)
        if record is None:
            return False

        self.session.delete(record)
        self.session.commit()
        return True
