"""Reference catalogues: species, moves, items, Megas and the Champions list."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, delete, func, select

from ....config import MOVE_CATALOG_SCHEMA_VERSION, SPECIES_CATALOG_SCHEMA_VERSION
from ..models import (
    ChampionsSpeciesRecord,
    ItemCatalogMetaRecord,
    ItemRecord,
    LearnsetRecord,
    MegaCheckedSpeciesRecord,
    MegaEvolutionRecord,
    MoveCatalogMetaRecord,
    MoveRecord,
    SpeciesCatalogMetaRecord,
    SpeciesRecord,
)
from .base import utc_now


class ChampionsCatalogRepository:
    """Repository for managing the Champions Pokédex species catalog."""

    def __init__(self, session: Session):
        self.session = session

    def list_all(self) -> list[ChampionsSpeciesRecord]:
        records = list(self.session.exec(select(ChampionsSpeciesRecord)))
        for r in records:
            self.session.expunge(r)
        return sorted(records, key=lambda r: r.entry_number)

    def list_species_names(self) -> list[str]:
        """Catalogue species names in entry order — one column, no ORM objects.

        Every Meta page load asks for these to judge legality, so building and expunging
        two hundred records for the name alone was not worth it.
        """
        return [
            name
            for (name,) in self.session.connection().exec_driver_sql(
                "SELECT species_name FROM champions_species ORDER BY entry_number"
            )
        ]

    def sync_species_entries(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        """Saves any species entries from PokéAPI that are missing from the local catalog."""
        existing_names = set(self.list_species_names())
        added_count = 0

        for entry in entries:
            name = entry["species_name"]
            if name not in existing_names:
                record = ChampionsSpeciesRecord(
                    entry_number=entry["entry_number"],
                    species_name=name,
                    display_name=entry.get("display_name", name.title()),
                )
                self.session.add(record)
                added_count += 1

        if added_count > 0:
            self.session.commit()

        return {
            "total_remote": len(entries),
            "added": added_count,
            "existing": len(existing_names),
        }


class MegaEvolutionRepository:
    """Repository for managing Mega Evolution records in SQLite."""

    def __init__(self, session: Session):
        self.session = session

    def get(self, canonical_id: str) -> MegaEvolutionRecord | None:
        rec = self.session.get(MegaEvolutionRecord, canonical_id)
        if rec is not None:
            self.session.expunge(rec)
        return rec

    def list_by_species(self, species_name: str) -> list[MegaEvolutionRecord]:
        records = list(
            self.session.exec(
                select(MegaEvolutionRecord).where(
                    func.lower(MegaEvolutionRecord.species_name) == species_name.strip().lower()
                )
            )
        )
        for r in records:
            self.session.expunge(r)
        return sorted(records, key=lambda r: r.canonical_id)

    def list_all(self) -> list[MegaEvolutionRecord]:
        records = list(self.session.exec(select(MegaEvolutionRecord)))
        for r in records:
            self.session.expunge(r)
        return sorted(records, key=lambda r: r.canonical_id)

    def is_species_checked(self, species_name: str) -> bool:
        normalized = species_name.strip().lower()
        return self.session.get(MegaCheckedSpeciesRecord, normalized) is not None

    def mark_species_checked(self, species_name: str) -> None:
        normalized = species_name.strip().lower()
        if not self.is_species_checked(normalized):
            record = MegaCheckedSpeciesRecord(species_name=normalized)
            self.session.add(record)
            self.session.commit()

    def upsert(self, record: MegaEvolutionRecord) -> MegaEvolutionRecord:
        existing = self.get(record.canonical_id)
        if existing is None:
            self.session.add(record)
            self.session.commit()
            self.session.refresh(record)
            return record

        existing.species_name = record.species_name
        existing.display_name = record.display_name
        existing.form_name = record.form_name
        existing.types = record.types
        existing.sprite_url = record.sprite_url
        existing.hp = record.hp
        existing.attack = record.attack
        existing.defense = record.defense
        existing.special_attack = record.special_attack
        existing.special_defense = record.special_defense
        existing.speed = record.speed
        self.session.add(existing)
        self.session.commit()
        self.session.refresh(existing)
        return existing


class ItemRepository:
    """CRUD helpers for item catalog records and sync metadata."""

    def __init__(self, session: Session):
        self.session = session

    # ------------------------------------------------------------------
    # Item CRUD
    # ------------------------------------------------------------------

    def get(self, canonical_id: str) -> ItemRecord | None:
        rec = self.session.get(ItemRecord, canonical_id)
        if rec is not None:
            self.session.expunge(rec)
        return rec

    def upsert(self, record: ItemRecord) -> ItemRecord:
        """Insert or update an item record. Returns the persisted record."""
        existing = self.session.get(ItemRecord, record.canonical_id)
        if existing is None:
            self.session.add(record)
            self.session.commit()
            self.session.refresh(record)
            self.session.expunge(record)
            return record

        # Update mutable fields
        existing.display_name = record.display_name
        existing.category = record.category
        existing.is_champions_legal = record.is_champions_legal
        existing.sprite_url = record.sprite_url
        existing.short_effect = record.short_effect
        existing.target_species = record.target_species
        existing.target_form = record.target_form
        existing.stat_modifiers = record.stat_modifiers
        existing.updated_at = utc_now()
        self.session.add(existing)
        self.session.commit()
        self.session.refresh(existing)
        self.session.expunge(existing)
        return existing

    def delete(self, canonical_id: str) -> None:
        """Deletes an item record by canonical_id."""
        rec = self.session.get(ItemRecord, canonical_id)
        if rec is not None:
            self.session.delete(rec)
            self.session.commit()

    def list_all(self) -> list[ItemRecord]:
        records = list(self.session.exec(select(ItemRecord)))
        for r in records:
            self.session.expunge(r)
        return sorted(records, key=lambda r: r.canonical_id)

    def list_champions_legal(self) -> list[ItemRecord]:
        """Returns only items flagged as legal in the Champions format."""
        records = list(
            self.session.exec(
                select(ItemRecord).where(ItemRecord.is_champions_legal == True)  # noqa: E712
            )
        )
        for r in records:
            self.session.expunge(r)
        return sorted(records, key=lambda r: r.canonical_id)

    def list_mega_stones(self) -> list[ItemRecord]:
        """Returns all Mega Stone items (those with a target_species set)."""
        records = list(
            self.session.exec(
                select(ItemRecord).where(ItemRecord.target_species != None)  # noqa: E711
            )
        )
        for r in records:
            self.session.expunge(r)
        return sorted(records, key=lambda r: r.canonical_id)

    def count(self) -> int:
        return len(self.session.exec(select(ItemRecord)).all())

    # ------------------------------------------------------------------
    # Staleness sentinel (ItemCatalogMetaRecord singleton)
    # ------------------------------------------------------------------

    def get_meta(self) -> ItemCatalogMetaRecord | None:
        return self.session.get(ItemCatalogMetaRecord, 1)

    def update_meta(self, total_holdable_items: int) -> None:
        """Upsert the singleton meta row with the current known item count."""
        meta = self.session.get(ItemCatalogMetaRecord, 1)
        if meta is None:
            meta = ItemCatalogMetaRecord(
                id=1, total_holdable_items=total_holdable_items
            )
            self.session.add(meta)
        else:
            meta.total_holdable_items = total_holdable_items
            meta.last_synced_at = utc_now()
            self.session.add(meta)
        self.session.commit()


class MoveRepository:
    """Move catalogue: moves, Champions learnsets and the sync sentinel."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def count_learnsets(self) -> int:
        return int(self.session.exec(select(func.count()).select_from(LearnsetRecord)).one() or 0)

    def get_meta(self) -> MoveCatalogMetaRecord | None:
        return self.session.get(MoveCatalogMetaRecord, 1)

    # The catalogue readers below go through the driver cursor rather than the ORM: the
    # rows are turned into immutable value objects straight away and never written back,
    # so identity-mapping and expunging ~1 k moves and ~16 k learnset pairs at every
    # launch was pure overhead (roughly half the catalogue load time).

    MOVE_COLUMNS = (
        "move_id", "name", "type", "category", "power", "accuracy", "pp", "priority",
        "target", "short_desc", "is_legal", "mechanics",
    )

    def move_rows(self) -> list[tuple]:
        """Raw move rows in ``MOVE_COLUMNS`` order; ``mechanics`` is still JSON text."""
        return list(
            self.session.connection().exec_driver_sql(
                f"SELECT {', '.join(self.MOVE_COLUMNS)} FROM moves"
            )
        )

    def list_learnsets(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for species_key, move_id in self.session.connection().exec_driver_sql(
            "SELECT species_key, move_id FROM learnsets"
        ):
            out.setdefault(species_key, []).append(move_id)
        return out

    def replace_all(self, moves: list[MoveRecord], learnsets: dict[str, list[str]]) -> tuple[int, int]:
        """Swap the whole catalogue in one transaction (it is small: ~950 moves, ~16k pairs)."""
        self.session.exec(delete(LearnsetRecord))
        self.session.exec(delete(MoveRecord))
        for m in moves:
            self.session.add(m)
        pairs = 0
        for species_key, move_ids in learnsets.items():
            for move_id in dict.fromkeys(move_ids):
                self.session.add(LearnsetRecord(species_key=species_key, move_id=move_id))
                pairs += 1
        meta = self.get_meta() or MoveCatalogMetaRecord(id=1)
        meta.move_count = len(moves)
        meta.learnset_count = pairs
        meta.species_count = len(learnsets)
        meta.last_synced_at = utc_now()
        meta.schema_version = MOVE_CATALOG_SCHEMA_VERSION
        self.session.add(meta)
        self.session.commit()
        return len(moves), pairs


class SpeciesRepository:
    """Species catalogue from Showdown's pokedex and the sync sentinel."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_meta(self) -> SpeciesCatalogMetaRecord | None:
        return self.session.get(SpeciesCatalogMetaRecord, 1)

    def count(self) -> int:
        return int(self.session.exec(select(func.count()).select_from(SpeciesRecord)).one() or 0)

    def get(self, showdown_id: str) -> SpeciesRecord | None:
        record = self.session.get(SpeciesRecord, showdown_id)
        if record is not None:
            self.session.expunge(record)
        return record

    def list_all(self) -> list[SpeciesRecord]:
        records = list(self.session.exec(select(SpeciesRecord)).all())
        for r in records:
            self.session.expunge(r)
        return records

    COLUMNS = (
        "showdown_id", "canonical_id", "name", "dex_number", "base_species_id", "forme",
        "types", "hp", "attack", "defense", "special_attack", "special_defense", "speed",
        "abilities", "hidden_ability", "weightkg", "gender", "required_item",
        "battle_only", "is_mega", "is_legal",
    )

    def rows(self) -> list[tuple]:
        """Raw catalogue rows in ``COLUMNS`` order; the JSON columns are still text.

        See the note on ``MoveRepository``: the UI catalogue turns these straight into
        frozen values, so the ORM round-trip only costs time at launch.
        """
        return list(
            self.session.connection().exec_driver_sql(
                f"SELECT {', '.join(self.COLUMNS)} FROM species_catalog"
            )
        )

    def replace_all(self, records: list[SpeciesRecord]) -> tuple[int, int]:
        """Swap the whole catalogue (~1.5k rows) in one transaction; returns (count, legal)."""
        self.session.exec(delete(SpeciesRecord))
        legal = 0
        for r in records:
            self.session.add(r)
            legal += 1 if r.is_legal else 0
        meta = self.get_meta() or SpeciesCatalogMetaRecord(id=1)
        meta.species_count = len(records)
        meta.legal_count = legal
        meta.last_synced_at = utc_now()
        meta.schema_version = SPECIES_CATALOG_SCHEMA_VERSION
        self.session.add(meta)
        self.session.commit()
        return len(records), legal
