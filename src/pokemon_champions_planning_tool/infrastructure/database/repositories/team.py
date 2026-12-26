"""Saved teams and rival presets."""

from __future__ import annotations

from uuid import UUID

from sqlmodel import Session, func, select

from ....domain.entities.team import Team
from ....domain.entities.team_member import TeamMember
from ..models import (
    BoxEntryRecord,
    PokemonRecord,
    RivalTeamRecord,
    TeamMemberRecord,
    TeamRecord,
)
from .base import utc_now


class TeamRepository:
    """CRUD helpers for teams and team members."""

    def __init__(self, session: Session):
        self.session = session

    def create(self, team: Team) -> TeamRecord:
        record = TeamRecord.from_domain(team)
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def get_by_name(self, name: str) -> TeamRecord | None:
        normalized_name = name.strip().lower()
        if not normalized_name:
            return None

        return self.session.exec(
            select(TeamRecord).where(func.lower(TeamRecord.name) == normalized_name)
        ).first()

    def resolve(self, identifier: str) -> TeamRecord | None:
        normalized_identifier = identifier.strip()
        if not normalized_identifier:
            return None

        try:
            team_id = UUID(normalized_identifier)
        except ValueError:
            team_id = None

        if team_id is not None:
            record = self.get(team_id)
            if record is not None:
                return record

        return self.get_by_name(normalized_identifier)

    def get(self, team_id: UUID) -> TeamRecord | None:
        return self.session.get(TeamRecord, team_id)

    def list_all(self) -> list[TeamRecord]:
        records = list(self.session.exec(select(TeamRecord)))
        return sorted(records, key=lambda record: record.name.lower())

    def delete(self, team_id: UUID) -> bool:
        record = self.get(team_id)
        if record is None:
            return False

        self.session.delete(record)
        self.session.commit()
        return True

    def set_format(self, team_id: UUID, format_id: str | None) -> TeamRecord | None:
        record = self.get(team_id)
        if record is None:
            return None
        record.format_id = format_id
        record.updated_at = utc_now()
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def rename(self, team_id: UUID, new_name: str) -> TeamRecord | None:
        record = self.get(team_id)
        if record is None:
            return None

        record.name = new_name
        record.updated_at = utc_now()
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def upsert_member(self, team_id: UUID, member: TeamMember) -> TeamMemberRecord:
        existing_record = self.session.exec(
            select(TeamMemberRecord).where(
                TeamMemberRecord.team_id == team_id,
                TeamMemberRecord.slot_position == member.slot_position,
            )
        ).first()
        new_record = TeamMemberRecord.from_domain(team_id, member)

        if existing_record is None:
            self.session.add(new_record)
            self._touch(team_id)
            self.session.commit()
            self.session.refresh(new_record)
            return new_record

        existing_record.box_entry_id = new_record.box_entry_id
        existing_record.selected_form = new_record.selected_form
        existing_record.item = new_record.item
        existing_record.moveset = new_record.moveset
        existing_record.ability = new_record.ability
        existing_record.notes = new_record.notes
        existing_record.points = new_record.points
        existing_record.evs = new_record.evs
        existing_record.ivs = new_record.ivs
        existing_record.nature = new_record.nature
        existing_record.level = new_record.level
        existing_record.tera_type = new_record.tera_type
        self.session.add(existing_record)
        self._touch(team_id)
        self.session.commit()
        self.session.refresh(existing_record)
        return existing_record

    def _member_at(self, team_id: UUID, slot_position: int) -> TeamMemberRecord | None:
        return self.session.exec(
            select(TeamMemberRecord).where(
                TeamMemberRecord.team_id == team_id,
                TeamMemberRecord.slot_position == slot_position,
            )
        ).first()

    def swap_slots(self, team_id: UUID, slot_a: int, slot_b: int) -> bool:
        """Exchange the members of two slots in one transaction.

        A naive two-write swap violates ``uq_team_slot`` mid-way, so the first member
        is parked on a temporary negative slot until the other has moved. Swapping
        with an empty slot moves the member; two empty slots is a no-op. Returns
        whether anything changed.
        """
        if slot_a == slot_b:
            return False
        member_a = self._member_at(team_id, slot_a)
        member_b = self._member_at(team_id, slot_b)
        if member_a is None and member_b is None:
            return False

        if member_a is not None and member_b is not None:
            member_a.slot_position = -slot_a
            self.session.add(member_a)
            self.session.flush()
            member_b.slot_position = slot_a
            self.session.add(member_b)
            self.session.flush()
            member_a.slot_position = slot_b
            self.session.add(member_a)
        elif member_a is not None:
            member_a.slot_position = slot_b
            self.session.add(member_a)
        else:
            member_b.slot_position = slot_a
            self.session.add(member_b)
        self._touch(team_id)
        self.session.commit()
        return True

    def move_member(self, team_id: UUID, from_slot: int, to_slot: int) -> bool:
        """Move a member to another slot, swapping if the target is occupied."""
        return self.swap_slots(team_id, from_slot, to_slot)

    def delete_member(self, team_id: UUID, slot_position: int) -> bool:
        record = self.session.exec(
            select(TeamMemberRecord).where(
                TeamMemberRecord.team_id == team_id,
                TeamMemberRecord.slot_position == slot_position,
            )
        ).first()
        if record is None:
            return False

        self.session.delete(record)
        self._touch(team_id)
        self.session.commit()
        return True

    def teams_containing(self, box_entry_id: UUID) -> list[tuple[str, int]]:
        """(team name, slot) for every team slot holding this box entry."""
        stmt = (
            select(TeamRecord.name, TeamMemberRecord.slot_position)
            .join(TeamMemberRecord, TeamMemberRecord.team_id == TeamRecord.team_id)
            .where(TeamMemberRecord.box_entry_id == box_entry_id)
            .order_by(TeamRecord.name, TeamMemberRecord.slot_position)
        )
        return [(name, slot) for name, slot in self.session.exec(stmt).all()]

    def delete_members_by_box_entry_id(self, box_entry_id: UUID) -> int:
        records = list(
            self.session.exec(
                select(TeamMemberRecord).where(TeamMemberRecord.box_entry_id == box_entry_id)
            )
        )
        for record in records:
            self.session.delete(record)
        if records:
            self.session.commit()
        return len(records)

    def _touch(self, team_id: UUID) -> None:
        """Mark a team edited (the library sorts by it); committed with the caller's change."""
        record = self.get(team_id)
        if record is not None:
            record.updated_at = utc_now()
            self.session.add(record)

    def list_with_species(self) -> list[tuple[TeamRecord, list[tuple[int, str, str | None, str | None]]]]:
        """Every team with its members as (slot, display name, canonical id, form), in one
        joined query: the team library draws six sprites per team without loading slots."""
        teams = self.list_all()
        stmt = (
            select(TeamMemberRecord.team_id, TeamMemberRecord.slot_position, PokemonRecord.display_name,
                   PokemonRecord.canonical_id, TeamMemberRecord.selected_form)
            .join(BoxEntryRecord, BoxEntryRecord.box_entry_id == TeamMemberRecord.box_entry_id)
            .join(PokemonRecord, PokemonRecord.canonical_id == BoxEntryRecord.pokemon_canonical_id)
        )
        members: dict[UUID, list[tuple[int, str, str | None, str | None]]] = {}
        for team_id, slot, name, canonical_id, form in self.session.exec(stmt).all():
            members.setdefault(team_id, []).append((int(slot), name, canonical_id, form))
        return [(t, sorted(members.get(t.team_id, []))) for t in teams]

    def member_counts(self) -> dict[UUID, int]:
        """{team id: filled slots} for every team in one grouped query.

        The team pickers ask for this whenever they are drawn — the Box redraws its
        "Add to team" menu on every card click — so it must not be a query per team.
        """
        stmt = select(TeamMemberRecord.team_id, func.count()).group_by(TeamMemberRecord.team_id)
        return {team_id: int(n or 0) for team_id, n in self.session.exec(stmt).all()}

    def list_members(self, team_id: UUID) -> list[TeamMemberRecord]:
        records = list(self.session.exec(select(TeamMemberRecord).where(TeamMemberRecord.team_id == team_id)))
        return sorted(records, key=lambda record: record.slot_position)

    def get_members(self, team_id: UUID) -> list[TeamMember]:
        """Return hydrated domain TeamMember instances for a team."""
        return [record.to_domain() for record in self.list_members(team_id)]

    def load_team(self, team_id: UUID) -> Team | None:
        record = self.get(team_id)
        if record is None:
            return None

        members = self.get_members(team_id)
        return record.to_domain(members)


class RivalTeamRepository:
    """Rival teams for the calculator: saved plans and the one "Current battle" team."""

    def __init__(self, session: Session):
        self.session = session

    def list_saved(self) -> list[RivalTeamRecord]:
        """Saved rival teams, most recently used first."""
        stmt = select(RivalTeamRecord).where(RivalTeamRecord.kind == "saved").order_by(RivalTeamRecord.last_used_at.desc())
        return list(self.session.exec(stmt).all())

    def get(self, rival_team_id: UUID) -> RivalTeamRecord | None:
        return self.session.get(RivalTeamRecord, rival_team_id)

    def battle(self) -> RivalTeamRecord | None:
        return self.session.exec(select(RivalTeamRecord).where(RivalTeamRecord.kind == "battle")).first()

    def upsert(self, record: RivalTeamRecord) -> RivalTeamRecord:
        """Insert or update; a new battle team replaces the previous one (there is only one)."""
        if record.kind == "battle":
            for old in self.session.exec(select(RivalTeamRecord).where(RivalTeamRecord.kind == "battle")).all():
                if old.rival_team_id != record.rival_team_id:
                    self.session.delete(old)
        record.updated_at = utc_now()
        merged = self.session.merge(record)
        self.session.commit()
        self.session.refresh(merged)
        return merged

    def delete(self, rival_team_id: UUID) -> bool:
        record = self.session.get(RivalTeamRecord, rival_team_id)
        if record is None:
            return False
        self.session.delete(record)
        self.session.commit()
        return True
