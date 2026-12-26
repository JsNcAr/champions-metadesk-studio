"""Tournaments, their teams and the usage statistics drawn from them."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import String, cast, or_, type_coerce
from sqlmodel import Session, func, select

from ....domain.event_tier import classify_event_tier
from ....domain.pokemon_identity import expand_canonical_aliases, format_api_name
from ....domain.search import parse_search_query
from ..models import (
    AppStateRecord,
    ChampionsSpeciesRecord,
    TournamentRecord,
    TournamentSeedMetaRecord,
    TournamentTeamMemberRecord,
    TournamentTeamRecord,
)
from .base import utc_now


class TournamentRepository:
    """Persistence operations for VGC Tournament metadata, teams, and seed datasets."""

    def __init__(self, session: Session):
        self.session = session

    def upsert_tournament(self, tournament: TournamentRecord) -> TournamentRecord:
        existing = self.session.get(TournamentRecord, tournament.tournament_id)
        if existing:
            existing.name = tournament.name
            existing.event_date = tournament.event_date
            existing.format_regulation = tournament.format_regulation
            existing.game_platform = tournament.game_platform
            existing.organizer = tournament.organizer
            existing.location = tournament.location
            existing.total_players = tournament.total_players
            existing.source_url = tournament.source_url
            existing.event_tier = tournament.event_tier
            existing.battle_format = tournament.battle_format
            # standings_synced is owned by the standings fetch, not by metadata
            # refreshes, so a re-listed tournament keeps its backlog state.
            existing.updated_at = utc_now()
            self.session.add(existing)
            target = existing
        else:
            self.session.add(tournament)
            target = tournament
        self.session.commit()
        self.session.refresh(target)
        return target

    def get_tournament(self, tournament_id: str) -> TournamentRecord | None:
        return self.session.get(TournamentRecord, tournament_id)

    def mark_standings_synced(self, tournament_id: str, synced: bool = True) -> None:
        """Record whether a standings fetch for this tournament has succeeded."""
        record = self.session.get(TournamentRecord, tournament_id)
        if record is None:
            return
        record.standings_synced = synced
        record.updated_at = utc_now()
        self.session.add(record)
        self.session.commit()

    def list_tournament_ids_pending_standings(
        self, source_prefix: str | None = None, *, since: datetime | None = None
    ) -> set[str]:
        """Tournament IDs whose standings have never been fetched successfully.

        ``since`` limits the backlog to events on or after that date, so tournaments
        that have aged out of the sync window are not fetched or counted.
        """
        stmt = select(TournamentRecord.tournament_id).where(
            TournamentRecord.standings_synced == False  # noqa: E712 - SQL boolean column
        )
        if source_prefix:
            stmt = stmt.where(TournamentRecord.tournament_id.startswith(source_prefix))
        if since is not None:
            stmt = stmt.where(TournamentRecord.event_date >= since)
        return set(self.session.exec(stmt).all())

    def list_tournament_ids(self, source_prefix: str | None = None) -> set[str]:
        """Every stored tournament ID, optionally limited to one source prefix."""
        stmt = select(TournamentRecord.tournament_id)
        if source_prefix:
            stmt = stmt.where(TournamentRecord.tournament_id.startswith(source_prefix))
        return set(self.session.exec(stmt).all())

    def list_paste_urls_for_tournament(self, tournament_id: str) -> set[str]:
        """Paste URLs already stored for an event, so a partial ingest can resume."""
        stmt = select(TournamentTeamRecord.pokepast_url).where(
            TournamentTeamRecord.tournament_id == tournament_id,
            TournamentTeamRecord.pokepast_url.is_not(None),
        )
        return {url for url in self.session.exec(stmt).all() if url}

    def repair_unknown_player_names(self, tournament_id: str, names_by_paste_url: dict[str, str]) -> int:
        """Backfill 'Unknown Player' rows in-place when an event page provides real player names."""
        if not names_by_paste_url:
            return 0
        stmt = select(TournamentTeamRecord).where(
            TournamentTeamRecord.tournament_id == tournament_id,
            TournamentTeamRecord.player_name.in_(("Unknown Player", "")),
        )
        updated = 0
        for team in self.session.exec(stmt).all():
            new_name = names_by_paste_url.get(team.pokepast_url or "")
            if new_name and new_name != "Unknown Player":
                team.player_name = new_name
                self.session.add(team)
                updated += 1
        if updated:
            self.session.commit()
        return updated

    def last_standings_sync_at(self) -> datetime | None:
        """When standings were last fetched successfully for any tournament."""
        return self.session.exec(
            select(func.max(TournamentRecord.updated_at)).where(TournamentRecord.standings_synced == True)  # noqa: E712
        ).one()

    # -- app state -------------------------------------------------------------------------

    def get_state(self, key: str) -> str | None:
        record = self.session.get(AppStateRecord, key)
        return record.value if record else None

    def set_state(self, key: str, value: str) -> None:
        record = self.session.get(AppStateRecord, key) or AppStateRecord(key=key)
        record.value = value
        record.updated_at = utc_now()
        self.session.add(record)
        self.session.commit()

    def get_cached_preset_builds(self, battle_format: str | None) -> dict[str, Any] | None:
        """Retrieve cached preset builds JSON from AppStateRecord if present."""
        bformat = battle_format or "doubles"
        val = self.get_state(f"cache_preset_builds_{bformat}")
        if val:
            try:
                import json
                return json.loads(val)
            except Exception:
                pass
        return None

    def set_cached_preset_builds(self, battle_format: str | None, builds_data: dict[str, Any]) -> None:
        """Cache preset builds JSON in AppStateRecord."""
        bformat = battle_format or "doubles"
        try:
            import json
            self.set_state(f"cache_preset_builds_{bformat}", json.dumps(builds_data))
        except Exception:
            pass

    def invalidate_preset_builds_cache(self, *, commit: bool = True) -> None:
        """Invalidate cached preset builds across all formats."""
        for bformat in ("doubles", "singles", "all"):
            record = self.session.get(AppStateRecord, f"cache_preset_builds_{bformat}")
            if record:
                self.session.delete(record)
        if commit:
            try:
                self.session.commit()
            except Exception:
                self.session.rollback()

    def add_tournament_if_missing(self, tournament: TournamentRecord) -> bool:
        """Insert a discovered event; an existing row (and its sync state) is left alone."""
        if self.session.get(TournamentRecord, tournament.tournament_id) is not None:
            return False
        self.session.add(tournament)
        self.session.commit()
        return True

    def list_official_events(self, *, ended_before: datetime, pending_only: bool = True) -> list[TournamentRecord]:
        """Victory Road events that have finished — the page-read queue.

        Pokémon Champions events come first (this app is about Champions), then the
        other games; newest first within each group."""
        from sqlalchemy import case

        stmt = select(TournamentRecord).where(
            TournamentRecord.tournament_id.startswith("vr-"),
            TournamentRecord.event_date <= ended_before,
        )
        if pending_only:
            stmt = stmt.where(TournamentRecord.standings_synced == False)  # noqa: E712
        champions_first = case((TournamentRecord.game_platform == "Pokémon Champions", 0), else_=1)
        records = list(self.session.exec(stmt.order_by(champions_first, TournamentRecord.event_date.desc())).all())
        for r in records:
            self.session.expunge(r)
        return records

    def delete_teams_for_tournament(self, tournament_id: str) -> int:
        """Delete a tournament's teams and their members. Returns teams removed.

        Re-ingesting an event replaces its teams rather than appending to them, so a
        forced re-sync cannot duplicate rosters.

        Two statements rather than loading every roster row as an ORM object and deleting
        it one at a time: a large event is a few hundred rows, the sync does this per
        event, and the write lock is held while the UI reads the same file.
        """
        connection = self.session.connection()
        connection.exec_driver_sql(
            "DELETE FROM tournament_team_members WHERE tournament_team_id IN "
            "(SELECT tournament_team_id FROM tournament_teams WHERE tournament_id = ?)",
            (tournament_id,),
        )
        removed = connection.exec_driver_sql(
            "DELETE FROM tournament_teams WHERE tournament_id = ?", (tournament_id,)
        ).rowcount
        if not removed:
            # Nothing matched, so nothing to undo — and no rollback, which would discard
            # whatever else the caller has pending in this session.
            return 0
        self.invalidate_preset_builds_cache(commit=False)
        # Commit expires the session's instances, so nothing keeps a deleted row alive.
        self.session.commit()
        return int(removed)

    def list_tournaments(self) -> list[TournamentRecord]:
        return list(self.session.exec(select(TournamentRecord).order_by(TournamentRecord.event_date.desc())).all())


    def save_teams(
        self, entries: list[tuple[TournamentTeamRecord, list[TournamentTeamMemberRecord]]]
    ) -> int:
        """Persist many teams with their members in one transaction.

        Team IDs are generated client-side, so members can reference them before the
        flush. One commit per tournament instead of two per team keeps the write lock
        short — the UI reads the same file while a sync runs.
        """
        for team, members in entries:
            team.member_count = len(members)
            self.session.add(team)
            for m in members:
                m.tournament_team_id = team.tournament_team_id
                self.session.add(m)
        self.invalidate_preset_builds_cache(commit=False)
        self.session.commit()
        return len(entries)

    def save_team(
        self, team: TournamentTeamRecord, members: list[TournamentTeamMemberRecord]
    ) -> TournamentTeamRecord:
        team.member_count = len(members)
        self.session.add(team)
        self.session.commit()
        self.session.refresh(team)

        for m in members:
            m.tournament_team_id = team.tournament_team_id
            self.session.add(m)
        self.invalidate_preset_builds_cache(commit=False)
        self.session.commit()
        return team

    def get_team(self, tournament_team_id: UUID) -> TournamentTeamRecord | None:
        return self.session.get(TournamentTeamRecord, tournament_team_id)

    def get_team_members(self, tournament_team_id: UUID) -> list[TournamentTeamMemberRecord]:
        stmt = (
            select(TournamentTeamMemberRecord)
            .where(TournamentTeamMemberRecord.tournament_team_id == tournament_team_id)
            .order_by(TournamentTeamMemberRecord.slot_position)
        )
        return list(self.session.exec(stmt).all())

    def _species_ids_matching(self, raw: str, canon: str) -> list[str]:
        """Champions species whose name or id contains the query (208 rows: cheap)."""
        needle = raw.strip().lower()
        if len(needle) < 2:
            return []
        stmt = select(ChampionsSpeciesRecord.species_name, ChampionsSpeciesRecord.display_name)
        ids: list[str] = []
        for species_name, display_name in self.session.exec(stmt).all():
            sid = (species_name or "").lower()
            if not sid:
                continue
            if needle in sid or needle in (display_name or "").lower() or (canon and canon in sid):
                ids.append(sid)
        return ids

    def _apply_search_filters(
        self,
        stmt,
        *,
        query: str | None,
        regulation_filter: str | None,
        placement_filter: int | None,
        species_filter: str | None,
        game_platform_filter: str | None,
        max_age_days: int | None,
        event_tiers: Sequence[str] | None = None,
        tournament_id_filter: str | None = None,
        owned_species: Sequence[str] | None = None,
        max_missing: int | None = None,
        battle_format_filter: str | None = "doubles",
    ):
        """Shared WHERE clauses for search_teams and count_teams."""

        if tournament_id_filter:
            stmt = stmt.where(TournamentTeamRecord.tournament_id == tournament_id_filter)

        if battle_format_filter and battle_format_filter != "all":
            stmt = stmt.where(TournamentRecord.battle_format == battle_format_filter)

        if max_missing is not None:
            # "At most N of the roster is missing from the box": roster size minus the
            # members whose base species is owned. An empty box matches nothing.
            owned = sorted(expand_canonical_aliases(owned_species or ()))
            if not owned:
                return stmt.where(False)
            # Counted per candidate team, not as one grouped pass over every roster row:
            # the other filters (placement, recency, format) have already narrowed the
            # teams, and each count reads only that team's six rows through
            # ix_tournament_team_members_team_species. Grouping the whole members table
            # first cost ~1 s on a year of data regardless of how few teams survived.
            hits = (
                select(func.count())
                .select_from(TournamentTeamMemberRecord)
                .where(
                    TournamentTeamMemberRecord.tournament_team_id
                    == TournamentTeamRecord.tournament_team_id,
                    TournamentTeamMemberRecord.base_canonical_id.in_(owned),
                )
                .correlate(TournamentTeamRecord)
                .scalar_subquery()
            )
            missing = TournamentTeamRecord.member_count - hits
            # Closest to the box first; search_teams appends date/placement/id after this,
            # so paging keeps a total order.
            stmt = stmt.where(missing <= max_missing).order_by(missing.asc())

        if regulation_filter and regulation_filter != "All":
            stmt = stmt.where(TournamentRecord.format_regulation == regulation_filter)

        if event_tiers:
            stmt = stmt.where(TournamentRecord.event_tier.in_(list(event_tiers)))

        if game_platform_filter and game_platform_filter != "All":
            stmt = stmt.where(TournamentRecord.game_platform == game_platform_filter)

        if max_age_days is not None and max_age_days > 0:
            cutoff = utc_now() - timedelta(days=max_age_days)
            stmt = stmt.where(TournamentRecord.event_date >= cutoff)

        if placement_filter:
            stmt = stmt.where(TournamentTeamRecord.placement <= placement_filter)

        if query:
            parsed = parse_search_query(query)

            # 1. Apply exclusions (teams containing the excluded species are omitted)
            for exc in parsed.excludes:
                exc_raw = exc.strip()
                exc_pattern = f"%{exc_raw}%"
                exc_canon = format_api_name(exc_raw)
                species_ids = self._species_ids_matching(exc_raw, exc_canon)
                if species_ids:
                    member_clause = or_(
                        TournamentTeamMemberRecord.canonical_id.in_(species_ids),
                        TournamentTeamMemberRecord.base_canonical_id.in_(species_ids),
                        *[TournamentTeamMemberRecord.canonical_id.op("GLOB")(f"{sid}-*") for sid in species_ids],
                    )
                else:
                    member_clause = (
                        (TournamentTeamMemberRecord.species_name.ilike(exc_pattern))
                        | (TournamentTeamMemberRecord.canonical_id.ilike(exc_pattern))
                        | (TournamentTeamMemberRecord.base_canonical_id.ilike(exc_pattern))
                    )
                subq_exc = select(TournamentTeamMemberRecord.tournament_team_id).where(member_clause)
                stmt = stmt.where(TournamentTeamRecord.tournament_team_id.not_in(subq_exc))
                if not species_ids:
                    stmt = stmt.where(
                        ~TournamentTeamRecord.player_name.ilike(exc_pattern),
                        ~TournamentRecord.name.ilike(exc_pattern),
                        ~TournamentTeamRecord.tournament_id.ilike(exc_pattern),
                    )

            # 2. Apply inclusions (each term must match a team member, player, event, or ID)
            for inc in parsed.includes:
                inc_raw = inc.strip()
                inc_pattern = f"%{inc_raw}%"
                inc_canon = format_api_name(inc_raw)
                c_pattern = f"%{inc_canon}%" if inc_canon else inc_pattern

                # Resolve against catalogue first: fast indexed ID lookup
                species_ids = self._species_ids_matching(inc_raw, inc_canon)
                if species_ids:
                    member_clause = or_(
                        TournamentTeamMemberRecord.canonical_id.in_(species_ids),
                        TournamentTeamMemberRecord.base_canonical_id.in_(species_ids),
                        *[TournamentTeamMemberRecord.canonical_id.op("GLOB")(f"{sid}-*") for sid in species_ids],
                    )
                else:
                    member_clause = (
                        (TournamentTeamMemberRecord.species_name.ilike(inc_pattern))
                        | (TournamentTeamMemberRecord.canonical_id.ilike(inc_pattern))
                        | (TournamentTeamMemberRecord.base_canonical_id.ilike(inc_pattern))
                        | (TournamentTeamMemberRecord.canonical_id.ilike(c_pattern))
                    )
                subq_member = select(TournamentTeamMemberRecord.tournament_team_id).where(member_clause)
                stmt = stmt.where(
                    (TournamentTeamRecord.player_name.ilike(inc_pattern))
                    | (TournamentRecord.name.ilike(inc_pattern))
                    | (TournamentTeamRecord.tournament_id.ilike(inc_pattern))
                    | (TournamentTeamRecord.tournament_team_id.in_(subq_member))
                )

        if species_filter:
            s_pattern = f"%{species_filter.strip()}%"
            subq_spec = select(TournamentTeamMemberRecord.tournament_team_id).where(
                (TournamentTeamMemberRecord.species_name.ilike(s_pattern))
                | (TournamentTeamMemberRecord.canonical_id.ilike(s_pattern))
            )
            stmt = stmt.where(TournamentTeamRecord.tournament_team_id.in_(subq_spec))

        return stmt

    def _joined_teams(self):
        # Always join the tournament: recency is part of the ordering, so the join is
        # needed on every query anyway and the conditional-join bookkeeping only
        # invited bugs.
        return select(TournamentTeamRecord).join(
            TournamentRecord,
            TournamentTeamRecord.tournament_id == TournamentRecord.tournament_id,
        )

    def search_teams(
        self,
        query: str | None = None,
        regulation_filter: str | None = None,
        placement_filter: int | None = None,
        species_filter: str | None = None,
        game_platform_filter: str | None = None,
        max_age_days: int | None = None,
        limit: int | None = None,
        offset: int = 0,
        event_tiers: Sequence[str] | None = None,
        tournament_id_filter: str | None = None,
        owned_species: Sequence[str] | None = None,
        max_missing: int | None = None,
        battle_format_filter: str | None = "doubles",
    ) -> list[TournamentTeamRecord]:
        stmt = self._apply_search_filters(
            self._joined_teams(),
            query=query,
            regulation_filter=regulation_filter,
            placement_filter=placement_filter,
            species_filter=species_filter,
            game_platform_filter=game_platform_filter,
            max_age_days=max_age_days,
            event_tiers=event_tiers,
            tournament_id_filter=tournament_id_filter,
            owned_species=owned_species,
            max_missing=max_missing,
            battle_format_filter=battle_format_filter,
        )

        # Newest event first, then best placement within that event. Ordering by
        # placement alone made a capped result set show only the top few finishes of
        # every event ever recorded, so recent tournaments could never surface.
        #
        # The team ID is a tiebreaker rather than decoration: bracket ties put several
        # teams on the same placement in the same event, and without a total order the
        # database may return equal rows in a different sequence per query, which makes
        # LIMIT/OFFSET paging skip and repeat rows.
        stmt = stmt.order_by(
            TournamentRecord.event_date.desc(),
            TournamentTeamRecord.placement.asc(),
            TournamentTeamRecord.tournament_team_id.asc(),
        )
        if offset > 0:
            stmt = stmt.offset(offset)
        if limit is not None:
            stmt = stmt.limit(limit)

        return list(self.session.exec(stmt).all())

    def count_teams(
        self,
        query: str | None = None,
        regulation_filter: str | None = None,
        placement_filter: int | None = None,
        species_filter: str | None = None,
        game_platform_filter: str | None = None,
        max_age_days: int | None = None,
        event_tiers: Sequence[str] | None = None,
        tournament_id_filter: str | None = None,
        owned_species: Sequence[str] | None = None,
        max_missing: int | None = None,
        battle_format_filter: str | None = "doubles",
    ) -> int:
        """Number of teams matching the same filters as search_teams."""
        stmt = self._apply_search_filters(
            self._joined_teams(),
            query=query,
            regulation_filter=regulation_filter,
            placement_filter=placement_filter,
            species_filter=species_filter,
            game_platform_filter=game_platform_filter,
            max_age_days=max_age_days,
            event_tiers=event_tiers,
            tournament_id_filter=tournament_id_filter,
            owned_species=owned_species,
            max_missing=max_missing,
            battle_format_filter=battle_format_filter,
        )
        return int(self.session.exec(select(func.count()).select_from(stmt.subquery())).one() or 0)

    def roster_rows_for_teams(self, team_ids: Sequence[str]) -> list[Any]:
        """One row per roster slot of the given teams (ids as
        ``lineup_rows_for_filters`` returns them), with their team and tournament."""
        member_team = type_coerce(TournamentTeamMemberRecord.tournament_team_id, String)
        rows: list[Any] = []
        for start in range(0, len(team_ids), 10_000):    # stay under SQLite's parameter limit
            stmt = self._roster_rows().where(member_team.in_(list(team_ids[start:start + 10_000])))
            rows.extend(self.session.exec(stmt).all())
        return rows

    def _filtered_team_ids(
        self,
        query: str | None = None,
        regulation_filter: str | None = None,
        placement_filter: int | None = None,
        species_filter: str | None = None,
        game_platform_filter: str | None = None,
        max_age_days: int | None = None,
        event_tiers: Sequence[str] | None = None,
        tournament_id_filter: str | None = None,
        owned_species: Sequence[str] | None = None,
        max_missing: int | None = None,
        battle_format_filter: str | None = "doubles",
    ) -> Any:
        """A subquery of the team ids matching these filters (those of ``search_teams``)."""
        return self._apply_search_filters(
            self._joined_teams(),
            query=query,
            regulation_filter=regulation_filter,
            placement_filter=placement_filter,
            species_filter=species_filter,
            game_platform_filter=game_platform_filter,
            max_age_days=max_age_days,
            event_tiers=event_tiers,
            tournament_id_filter=tournament_id_filter,
            owned_species=owned_species,
            max_missing=max_missing,
            battle_format_filter=battle_format_filter,
        ).with_only_columns(TournamentTeamRecord.tournament_team_id)

    def lineup_rows_for_filters(self, **filters: Any) -> list[Any]:
        """(team_id, tournament_id, placement, roster) per matching team: only what
        ranking lineups needs.

        ``roster`` packs the team's slots, ``slot␟species␟item`` joined by ``␞`` (the
        ASCII unit and record separators, in no particular order). One row per team and
        ids left as stored strings: building half a million member rows, their UUIDs and
        dates is most of the cost of the full rows.
        """
        member = TournamentTeamMemberRecord
        unit, record = func.char(31), func.char(30)
        packed = cast(member.slot_position, String) + unit + member.canonical_id + unit + func.coalesce(member.item, "")
        stmt = (
            select(
                type_coerce(TournamentTeamRecord.tournament_team_id, String).label("team_id"),
                TournamentTeamRecord.tournament_id.label("tournament_id"),
                TournamentTeamRecord.placement.label("placement"),
                func.group_concat(packed, record).label("roster"),
            )
            .select_from(member)
            .join(TournamentTeamRecord, member.tournament_team_id == TournamentTeamRecord.tournament_team_id)
            .where(member.tournament_team_id.in_(self._filtered_team_ids(**filters)))
            .group_by(member.tournament_team_id)
        )
        return list(self.session.exec(stmt).all())

    def tournament_dates(self) -> dict[str, datetime]:
        return dict(self.session.exec(select(TournamentRecord.tournament_id, TournamentRecord.event_date)).all())

    def team_headers(self, team_ids: Sequence[str]) -> list[Any]:
        """(team_id, player_name, standing_label, tournament_name) for the given teams."""
        team = type_coerce(TournamentTeamRecord.tournament_team_id, String)
        rows: list[Any] = []
        for start in range(0, len(team_ids), 10_000):
            stmt = (
                select(team.label("team_id"), TournamentTeamRecord.player_name, TournamentTeamRecord.standing_label,
                       TournamentRecord.name.label("tournament_name"), TournamentRecord.tournament_id)
                .join(TournamentRecord, TournamentTeamRecord.tournament_id == TournamentRecord.tournament_id)
                .where(team.in_(list(team_ids[start:start + 10_000])))
            )
            rows.extend(self.session.exec(stmt).all())
        return rows

    @staticmethod
    def _roster_rows() -> Any:
        return (
            select(
                TournamentTeamRecord.tournament_team_id,
                TournamentTeamRecord.tournament_id,
                TournamentRecord.name,
                TournamentRecord.event_date,
                TournamentTeamRecord.player_name,
                TournamentTeamRecord.placement,
                TournamentTeamRecord.standing_label,
                TournamentTeamRecord.pokepast_url,
                TournamentTeamRecord.showdown_text,
                TournamentTeamMemberRecord.slot_position,
                TournamentTeamMemberRecord.canonical_id,
                TournamentTeamMemberRecord.item,
                TournamentTeamMemberRecord.ability,
                TournamentTeamMemberRecord.nature,
                TournamentTeamMemberRecord.moves,
            )
            .select_from(TournamentTeamMemberRecord)
            .join(TournamentTeamRecord, TournamentTeamMemberRecord.tournament_team_id == TournamentTeamRecord.tournament_team_id)
            .join(TournamentRecord, TournamentTeamRecord.tournament_id == TournamentRecord.tournament_id)
            .order_by(TournamentTeamRecord.tournament_team_id, TournamentTeamMemberRecord.slot_position)
        )

    def move_usage(self, canonical_id: str, *, include_megas: bool = True, battle_format: str | None = "doubles") -> list[tuple[str, int]]:
        """(move name, rosters using it) for a species across every stored team, most used first.

        Mega forms share the base species' moves, so "charizard" counts "charizard-mega-y"
        rosters too when ``include_megas`` is set.
        """
        from sqlalchemy import text as _text

        base = canonical_id.lower()
        params: dict[str, Any] = {"cid": base}
        if include_megas:
            # A range rather than LIKE ':base-mega%': identical rows (ids are lowercase),
            # but SQLite can answer it from ix_tournament_team_members_canonical_id
            # instead of scanning every roster row. "megb" is "mega" with the last letter
            # bumped, so the range is exactly the "<base>-mega…" prefix.
            clause = "m.canonical_id = :cid OR (m.canonical_id >= :mega_lo AND m.canonical_id < :mega_hi)"
            params["mega_lo"] = f"{base}-mega"
            params["mega_hi"] = f"{base}-megb"
        else:
            clause = "m.canonical_id = :cid"
        joins = ""
        extra = ""
        if battle_format and battle_format != "all":
            # A positive join on the matched rows only. The old NOT IN (…) anti-join
            # materialised every team of the other formats before the species filter ran.
            joins = (
                "JOIN tournament_teams tt ON tt.tournament_team_id = m.tournament_team_id "
                "JOIN tournaments tr ON tr.tournament_id = tt.tournament_id "
            )
            extra = "AND tr.battle_format = :bformat "
            params["bformat"] = battle_format
        rows = self.session.exec(
            _text(
                f"SELECT j.value AS move, COUNT(*) AS n FROM tournament_team_members m {joins}, json_each(m.moves) j "
                f"WHERE ({clause}) {extra}GROUP BY j.value ORDER BY n DESC, move ASC"
            ).bindparams(**params)
        ).all()
        from ....domain.pokemon_identity import clean_roster_field
        return [(cleaned, int(n)) for move, n in rows if (cleaned := clean_roster_field(str(move) if move else None))]

    def item_usage(self, canonical_id: str, *, include_megas: bool = True, battle_format: str | None = "doubles") -> list[tuple[str, int]]:
        """(item name, rosters holding it) for a species, most held first; same filters as
        ``move_usage`` (megas count for their base species)."""
        from sqlalchemy import text as _text

        base = canonical_id.lower()
        params: dict[str, Any] = {"cid": base}
        if include_megas:
            clause = "m.canonical_id = :cid OR (m.canonical_id >= :mega_lo AND m.canonical_id < :mega_hi)"
            params["mega_lo"] = f"{base}-mega"
            params["mega_hi"] = f"{base}-megb"
        else:
            clause = "m.canonical_id = :cid"
        joins = ""
        extra = ""
        if battle_format and battle_format != "all":
            joins = (
                "JOIN tournament_teams tt ON tt.tournament_team_id = m.tournament_team_id "
                "JOIN tournaments tr ON tr.tournament_id = tt.tournament_id "
            )
            extra = "AND tr.battle_format = :bformat "
            params["bformat"] = battle_format
        rows = self.session.exec(
            _text(
                f"SELECT m.item AS item, COUNT(*) AS n FROM tournament_team_members m {joins}"
                f"WHERE ({clause}) AND m.item IS NOT NULL AND m.item != '' {extra}GROUP BY m.item ORDER BY n DESC, item ASC"
            ).bindparams(**params)
        ).all()
        from ....domain.pokemon_identity import clean_roster_field
        return [(cleaned, int(n)) for item, n in rows if (cleaned := clean_roster_field(str(item) if item else None))]

    def species_roster_count(self, canonical_id: str, *, include_megas: bool = True, battle_format: str | None = "doubles") -> int:
        """How many stored rosters carry this species (the denominator for usage shares)."""
        from sqlalchemy import text as _text

        base = canonical_id.lower()
        params: dict[str, Any] = {"cid": base, "mega_lo": f"{base}-mega", "mega_hi": f"{base}-megb"}
        clause = "m.canonical_id = :cid OR (m.canonical_id >= :mega_lo AND m.canonical_id < :mega_hi)" if include_megas else "m.canonical_id = :cid"
        joins = extra = ""
        if battle_format and battle_format != "all":
            joins = ("JOIN tournament_teams tt ON tt.tournament_team_id = m.tournament_team_id "
                     "JOIN tournaments tr ON tr.tournament_id = tt.tournament_id ")
            extra = "AND tr.battle_format = :bformat "
            params["bformat"] = battle_format
        row = self.session.exec(_text(f"SELECT COUNT(*) FROM tournament_team_members m {joins}WHERE ({clause}) {extra}").bindparams(**params)).first()
        return int(row[0] or 0) if row else 0

    def move_usage_all(self, *, battle_format: str | None = "doubles") -> dict[str, list[tuple[str, int]]]:
        """{base species id: [(move name, rosters using it), …] most used first} for every species
        in one query (megas fold into their base species)."""
        from sqlalchemy import text as _text

        where = ""
        params: dict[str, Any] = {}
        if battle_format and battle_format != "all":
            # The format-matching teams are collected once and probed, instead of looking
            # the team and its tournament up again for each of the ~400 k roster rows.
            where = (
                "AND m.tournament_team_id IN ("
                "SELECT tt.tournament_team_id FROM tournament_teams tt "
                "JOIN tournaments tr ON tt.tournament_id = tr.tournament_id "
                "WHERE tr.battle_format = :bformat) "
            )
            params["bformat"] = battle_format
        rows = self.session.exec(
            _text(
                "SELECT m.base_canonical_id AS cid, j.value AS move, COUNT(*) AS n "
                "FROM tournament_team_members m, json_each(m.moves) j "
                f"WHERE m.base_canonical_id != '' {where}GROUP BY cid, j.value ORDER BY cid, n DESC, move ASC"
            ).bindparams(**params)
        ).all()
        from ....domain.pokemon_identity import clean_roster_field

        out: dict[str, list[tuple[str, int]]] = {}
        for cid, move, n in rows:
            cleaned = clean_roster_field(str(move) if move else None)
            if cleaned:
                out.setdefault(str(cid), []).append((cleaned, int(n)))
        return out

    @staticmethod
    def _roster_source(battle_format: str | None) -> tuple[str, str, dict[str, Any]]:
        """(FROM clause, extra condition, parameters) for aggregating every roster row.

        The join order is written out (``CROSS JOIN``, ``NOT INDEXED``): without planner
        statistics SQLite walks an index over the member table instead, about three times slower.
        """
        if battle_format and battle_format != "all":
            return (
                "tournaments tr "
                "CROSS JOIN tournament_teams tt ON tt.tournament_id = tr.tournament_id "
                "CROSS JOIN tournament_team_members m ON m.tournament_team_id = tt.tournament_team_id",
                "AND tr.battle_format = :bformat ",
                {"bformat": battle_format},
            )
        return "tournament_team_members m NOT INDEXED", "", {}

    def nature_usage_all(self, *, battle_format: str | None = "doubles") -> dict[str, list[tuple[str, int]]]:
        """{base species id: [(nature, count), …] most used first} for every species."""
        from sqlalchemy import text as _text

        from ....domain.stat_calc import normalize_nature

        source, where, params = self._roster_source(battle_format)
        rows = self.session.exec(
            _text(
                "SELECT m.base_canonical_id AS base_cid, m.canonical_id AS cid, LOWER(m.nature) AS nature, COUNT(*) AS n "
                f"FROM {source} "
                f"WHERE (m.base_canonical_id != '' OR m.canonical_id != '') AND m.nature IS NOT NULL AND m.nature != '' {where}"
                "GROUP BY base_cid, cid, LOWER(m.nature) ORDER BY n DESC, base_cid, cid, LOWER(m.nature)"
            ).bindparams(**params)
        ).all()
        totals: dict[str, dict[str, int]] = {}
        for base_cid, cid, nat, n in rows:
            canon_nat = normalize_nature(str(nat) if nat else None)
            if canon_nat:
                target_keys = {str(base_cid), str(cid)} - {""}
                for k in target_keys:
                    bucket = totals.setdefault(k, {})
                    bucket[canon_nat] = bucket.get(canon_nat, 0) + int(n)
        return {
            k: sorted(bucket.items(), key=lambda kv: (-kv[1], kv[0]))
            for k, bucket in totals.items()
        }

    def item_usage_all(self, *, battle_format: str | None = "doubles") -> dict[str, list[tuple[str, int]]]:
        """{species id: [(item, count), …] most used first} for every species."""
        from sqlalchemy import text as _text

        from ....domain.pokemon_identity import clean_roster_field

        source, where, params = self._roster_source(battle_format)
        rows = self.session.exec(
            _text(
                "SELECT m.base_canonical_id AS base_cid, m.canonical_id AS cid, m.item AS item, COUNT(*) AS n "
                f"FROM {source} "
                f"WHERE (m.base_canonical_id != '' OR m.canonical_id != '') AND m.item IS NOT NULL AND m.item != '' {where}"
                "GROUP BY base_cid, cid, m.item ORDER BY n DESC, base_cid, cid, m.item"
            ).bindparams(**params)
        ).all()
        out: dict[str, list[tuple[str, int]]] = {}
        for base_cid, cid, itm, n in rows:
            cleaned = clean_roster_field(str(itm) if itm else None)
            if cleaned:
                target_keys = {str(base_cid), str(cid)} - {""}
                for k in target_keys:
                    out.setdefault(k, []).append((cleaned, int(n)))
        return out

    def ability_usage_all(self, *, battle_format: str | None = "doubles") -> dict[str, list[tuple[str, int]]]:
        """{species id: [(ability, count), …] most used first} for every species."""
        from sqlalchemy import text as _text

        from ....domain.pokemon_identity import clean_roster_field

        source, where, params = self._roster_source(battle_format)
        rows = self.session.exec(
            _text(
                "SELECT m.base_canonical_id AS base_cid, m.canonical_id AS cid, m.ability AS ability, COUNT(*) AS n "
                f"FROM {source} "
                f"WHERE (m.base_canonical_id != '' OR m.canonical_id != '') AND m.ability IS NOT NULL AND m.ability != '' {where}"
                "GROUP BY base_cid, cid, m.ability ORDER BY n DESC, base_cid, cid, m.ability"
            ).bindparams(**params)
        ).all()
        out: dict[str, list[tuple[str, int]]] = {}
        for base_cid, cid, ab, n in rows:
            cleaned = clean_roster_field(str(ab) if ab else None)
            if cleaned:
                target_keys = {str(base_cid), str(cid)} - {""}
                for k in target_keys:
                    out.setdefault(k, []).append((cleaned, int(n)))
        return out

    def list_regulations(self) -> list[str]:
        """Distinct regulation labels present in the data, most common first."""
        stmt = (
            select(TournamentRecord.format_regulation, func.count())
            .group_by(TournamentRecord.format_regulation)
            .order_by(func.count().desc())
        )
        return [reg for reg, _n in self.session.exec(stmt).all() if reg]

    def get_latest_regulation(self, game_platform: str | None = None) -> str:
        """The most recent regulation label based on the newest tournament event date."""
        from sqlalchemy import text as _text

        from ....domain.formats import DEFAULT_REGULATION

        extra = "AND game_platform = :platform" if game_platform else ""
        params = {"platform": game_platform} if game_platform else {}
        stmt = _text(
            "SELECT format_regulation FROM tournaments "
            f"WHERE format_regulation IS NOT NULL AND format_regulation != '' AND format_regulation != 'CUSTOM' {extra} "
            "GROUP BY format_regulation ORDER BY MAX(event_date) DESC LIMIT 1"
        ).bindparams(**params)
        row = self.session.exec(stmt).first()
        return str(row[0]) if row and row[0] else DEFAULT_REGULATION

    def list_regulations_by_date(self, game_platform: str | None = None) -> list[str]:
        """Distinct regulation labels ordered chronologically from newest event date to oldest."""
        from sqlalchemy import text as _text

        extra = "AND game_platform = :platform" if game_platform else ""
        params = {"platform": game_platform} if game_platform else {}
        stmt = _text(
            "SELECT format_regulation FROM tournaments "
            f"WHERE format_regulation IS NOT NULL AND format_regulation != '' AND format_regulation != 'CUSTOM' {extra} "
            "GROUP BY format_regulation ORDER BY MAX(event_date) DESC"
        ).bindparams(**params)
        rows = self.session.exec(stmt).all()
        return [str(r[0]) for r in rows if r and r[0]]

    def species_usage_by_regulation(
        self, regulation: str | None = None, battle_format: str | None = "doubles"
    ) -> dict[str, int]:
        """{canonical_id / base_species_id: team_count} for the given regulation and battle format.

        Returns distinct team counts per species. Mega forms fold into their base species
        so that e.g. 'charizard' counts both Charizard and Mega Charizards, while also
        recording form-specific keys.
        """
        from sqlalchemy import text as _text

        extra = []
        params: dict[str, Any] = {}
        if regulation and regulation != "All":
            extra.append("t.format_regulation = :reg")
            params["reg"] = regulation
        if battle_format and battle_format != "all":
            extra.append("t.battle_format = :bformat")
            params["bformat"] = battle_format
        where_clause = f"WHERE {' AND '.join(extra)}" if extra else ""

        stmt = _text(
            "SELECT m.base_canonical_id AS base_cid, m.canonical_id AS cid, "
            "       COUNT(*) AS n "
            "FROM tournament_team_members m "
            "JOIN tournament_teams tt ON m.tournament_team_id = tt.tournament_team_id "
            "JOIN tournaments t ON tt.tournament_id = t.tournament_id "
            f"{where_clause} "
            "GROUP BY base_cid, cid"
        ).bindparams(**params)
        rows = self.session.exec(stmt).all()
        out: dict[str, int] = {}
        for base_cid, cid, n in rows:
            count = int(n or 0)
            b_key = str(base_cid or "").lower()
            c_key = str(cid or "").lower()
            if b_key:
                out[b_key] = out.get(b_key, 0) + count
            if c_key and c_key != b_key:
                out[c_key] = out.get(c_key, 0) + count
        return out

    def is_seeded(self, seed_version: str) -> bool:
        meta = self.session.get(TournamentSeedMetaRecord, 1)
        return meta is not None and meta.seed_version == seed_version

    def seed_from_file(self, json_file_path: Path, force: bool = False) -> dict[str, Any]:
        if not json_file_path.exists():
            return {"status": "file_not_found", "teams_added": 0}

        try:
            with open(json_file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as err:
            return {"status": "read_error", "error": str(err), "teams_added": 0}

        version = data.get("seed_version", "seed_v1")
        if not force and self.is_seeded(version):
            return {"status": "skipped", "reason": "already_seeded", "teams_added": 0}

        tournaments_data = data.get("tournaments", [])
        total_tourneys = 0
        total_teams = 0

        for t_dict in tournaments_data:
            dt_str = t_dict.get("event_date")
            parsed_dt = utc_now()
            if dt_str:
                try:
                    parsed_dt = datetime.fromisoformat(dt_str)
                except ValueError:
                    pass

            t_rec = TournamentRecord(
                tournament_id=t_dict["tournament_id"],
                name=t_dict["name"],
                event_date=parsed_dt,
                format_regulation=t_dict.get("format_regulation", "VGC"),
                game_platform=t_dict.get("game_platform", "Scarlet & Violet"),
                organizer=t_dict.get("organizer", "Official VGC"),
                location=t_dict.get("location", "Online"),
                total_players=t_dict.get("total_players", 0),
                event_tier=classify_event_tier(t_dict.get("name"), t_dict.get("organizer", "Official VGC")),
            )
            self.upsert_tournament(t_rec)
            total_tourneys += 1

            teams_data = t_dict.get("teams", [])
            for team_dict in teams_data:
                team_rec = TournamentTeamRecord(
                    tournament_id=t_rec.tournament_id,
                    player_name=team_dict["player_name"],
                    placement=team_dict["placement"],
                    standing_label=team_dict.get("standing_label", f"{team_dict['placement']}th Place"),
                    pokepast_url=team_dict.get("pokepast_url"),
                    showdown_text=team_dict.get("showdown_text", ""),
                    source_dataset=version,
                )
                showdown_text = team_dict.get("showdown_text", "")
                try:
                    from pokemon_champions_planning_tool.services.showdown_service import (
                        parse_showdown_text,
                    )
                    parsed_slots = list(parse_showdown_text(showdown_text).slots)
                except Exception:
                    parsed_slots = []
                from pokemon_champions_planning_tool.domain.pokemon_identity import (
                    base_canonical_id,
                    clean_roster_field,
                )
                from pokemon_champions_planning_tool.domain.stat_calc import (
                    normalize_nature,
                )
                members = []
                for idx, mem in enumerate(team_dict.get("members", []), start=1):
                    slot = parsed_slots[idx - 1] if idx - 1 < len(parsed_slots) else None
                    cid = mem["canonical_id"]
                    members.append(
                        TournamentTeamMemberRecord(
                            slot_position=idx,
                            canonical_id=cid,
                            species_name=mem["species_name"],
                            base_canonical_id=base_canonical_id(cid),
                            moves=[mc for mv in (slot.moves if slot and slot.moves else ()) if (mc := clean_roster_field(mv))],
                            nature=normalize_nature(slot.nature) if slot else None,
                            item=clean_roster_field(slot.item_name) if slot else None,
                            ability=clean_roster_field(slot.ability_name) if slot else None,
                        )
                    )
                self.save_team(team_rec, members)
                total_teams += 1

        meta = self.session.get(TournamentSeedMetaRecord, 1)
        if meta is None:
            meta = TournamentSeedMetaRecord(
                id=1,
                seed_version=version,
                total_tournaments=total_tourneys,
                total_teams=total_teams,
            )
            self.session.add(meta)
        else:
            meta.seed_version = version
            meta.total_tournaments = total_tourneys
            meta.total_teams = total_teams
            meta.loaded_at = utc_now()
            self.session.add(meta)
        self.session.commit()

        return {"status": "success", "tournaments_added": total_tourneys, "teams_added": total_teams}