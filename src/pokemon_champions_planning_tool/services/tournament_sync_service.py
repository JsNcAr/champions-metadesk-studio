"""Tournament data sync service.

Orchestrates automated data ingestion from:
1. Play Limitless API (LimitlessProvider) — community VGC/Champions meta datasets
2. Victory Road Pro (VictoryRoadProvider, PokepastProvider, VRPasteProvider) — official premier events

Standardizes and normalizes all ingested data into SQLModel entities:
- TournamentRecord
- TournamentTeamRecord
- TournamentTeamMemberRecord
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from sqlmodel import Session

from ..config import (
    LIMITLESS_MAX_AGE_DAYS,
    VICTORY_ROAD_CALENDAR_MAX_AGE_HOURS,
    VICTORY_ROAD_MAX_PLACEMENT,
    VICTORY_ROAD_PAGES_PER_RUN,
    VICTORY_ROAD_GIVE_UP_DAYS,
    VICTORY_ROAD_RESULTS_GRACE_DAYS,
    VICTORY_ROAD_SLOW_RETRY_DAYS,
    LIMITLESS_STANDINGS_PER_RUN,
    RECENT_EVENT_GRACE_DAYS,
    STARTUP_SYNC_MIN_INTERVAL_HOURS,
)
from ..domain.event_tier import classify_event_tier
from ..domain.pokemon_identity import (
    base_canonical_id,
    clean_roster_field,
    format_api_name,
    infer_roster_regulation,
    normalize_format_regulation,
)
from ..domain.stat_calc import normalize_nature
from ..infrastructure.database.models import (
    TournamentRecord,
    TournamentTeamRecord,
    TournamentTeamMemberRecord,
)
from ..infrastructure.database.database import get_session
from ..infrastructure.database.repositories import TournamentRepository
from ..infrastructure.providers import (
    LimitlessProvider,
    PokepastProvider,
    VictoryRoadProvider,
    VRPasteProvider,
    LimitlessStanding,
)
from .showdown_service import parse_showdown_text
from .tournament_service import TournamentService
from ..infrastructure.providers.victory_road_provider import OFFICIAL_EVENT_SLUGS

log = logging.getLogger(__name__)

ProgressCallback = Callable[["SyncProgress"], None]


@dataclass(frozen=True)
class SyncProgress:
    """A snapshot of a running sync, for the UI.

    ``phase`` is one of listing / standings / official / pastes / done / error / busy.
    ``total`` is 0 when the step has no known length.
    """

    phase: str
    message: str
    done: int = 0
    total: int = 0
    teams_added: int = 0

    @property
    def fraction(self) -> float | None:
        if self.total <= 0:
            return None
        return max(0.0, min(1.0, self.done / self.total))

    @property
    def running(self) -> bool:
        return self.phase not in ("done", "error", "busy")


def _report(cb: ProgressCallback | None, phase: str, message: str, *, done: int = 0, total: int = 0, teams: int = 0) -> None:
    if cb is None:
        return
    try:
        cb(SyncProgress(phase=phase, message=message, done=done, total=total, teams_added=teams))
    except Exception:  # noqa: BLE001 - progress reporting must never break a sync
        pass


# Only one sync at a time per process: the launch sync and a "Sync now" pressed during
# it would otherwise both write the same tables and fight over the SQLite lock.
_SYNC_LOCK = threading.Lock()


def sync_in_progress() -> bool:
    return _SYNC_LOCK.locked()


# Standings requests issued per sync run. Limitless allows 50 requests per 5 minutes; the
# provider also stops on its own when the window's budget is nearly spent, so a run
# drains part of the backlog and the next run continues.
_MAX_STANDINGS_PER_RUN = LIMITLESS_STANDINGS_PER_RUN
# Pause between paste fetches for official events (Poképaste / VRPaste are separate
# hosts from Limitless, but they are still someone else's servers).
_PASTE_DELAY_S = 0.25
# Patchable in tests: event pages read per run.
_VR_PAGES_PER_RUN = VICTORY_ROAD_PAGES_PER_RUN
_VR_CALENDAR_STATE_KEY = "victory_road.calendar_checked_at"


def _assemble_showdown(members: Iterable[Any]) -> str:
    """Showdown text for a team's members, as Limitless standings or a VRPaste list them."""
    lines: list[str] = []
    for member in members:
        header = member.display_name
        if member.item:
            header += f" @ {member.item}"
        lines.append(header)

        if member.ability:
            lines.append(f"Ability: {member.ability}")

        lines.append("Level: 50")

        if member.nature:
            lines.append(f"{member.nature} Nature")

        for move in member.moves:
            if move:
                lines.append(f"- {move}")

        lines.append("")  # Blank line separator between mons

    return "\n".join(lines).strip()


def _moves_by_slot(showdown_text: str) -> list[list[str]]:
    """Move names per Pokémon block, in paste order."""
    out: list[list[str]] = []
    current: list[str] | None = None
    for raw in showdown_text.splitlines():
        line = raw.strip()
        if not line:
            current = None
            continue
        if current is None:
            current = []
            out.append(current)
        if line.startswith("-"):
            move = line[1:].strip()
            if move:
                current.append(move)
    return out


def _parse_showdown_members(showdown_text: str) -> list[tuple[str, str]]:
    """Extract (canonical_id, display_name) pairs from Showdown-format paste text.

    Showdown format: first non-blank line of each block is either
      "Species Name" or "Species Name @ Item" or "Nickname (Species) @ Item"

    Lines we skip: move lines (start with -), field lines (contain ':'),
    'Level N', 'EVs:', 'IVs:', 'Nature', 'Shiny:'.
    """
    members: list[tuple[str, str]] = []
    seen_blanks = True  # start in "fresh block" mode

    skip_prefixes = ("-", "ability:", "level:", "evs:", "ivs:", "shiny:", "tera type:")
    skip_suffixes = ("nature",)

    for raw_line in showdown_text.splitlines():
        line = raw_line.strip()

        if not line:
            seen_blanks = True
            continue

        # Skip lines that are move/field entries
        lower = line.lower()
        if any(lower.startswith(p) for p in skip_prefixes):
            seen_blanks = False
            continue
        if any(lower.endswith(s) for s in skip_suffixes):
            seen_blanks = False
            continue

        # First substantive line of a new block is the species line
        if seen_blanks:
            seen_blanks = False
            # Strip item: "Charizard @ Charizardite Y" -> "Charizard"
            species_part = line.split("@")[0].strip()
            # Handle nickname: "Nickname (Species)" -> "Species"
            import re as _re
            bracket = _re.search(r"\(([^)]+)\)", species_part)
            if bracket:
                species_part = bracket.group(1).strip()
            if species_part:
                canonical = format_api_name(species_part)
                members.append((canonical, species_part))

    return members


def _as_utc(moment: datetime | None) -> datetime | None:
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def _record_listed_tournaments(
    repo: TournamentRepository, tournaments: list, pending_ids: set[str], force: bool
) -> tuple[list[str], dict[str, datetime], int]:
    """Store the metadata of every listed tournament and say which still need standings.

    Returns (raw ids needing standings, raw id -> listed date, how many were skipped as
    already complete). Tournaments arrive newest first, so the backlog drains from the most
    recent events downwards.
    """
    needs_standings: list[str] = []
    listed_dates: dict[str, datetime] = {}
    skipped = 0
    for t_dto in tournaments:
        t_id = f"limitless-{t_dto.id}"
        existing = repo.get_tournament(t_id)
        listed_dates[t_dto.id] = t_dto.date

        if existing and existing.standings_synced and not force:
            skipped += 1
            continue

        repo.upsert_tournament(TournamentRecord(
            tournament_id=t_id,
            name=t_dto.name,
            event_date=t_dto.date,
            format_regulation=normalize_format_regulation(t_dto.format_code, tournament_name=t_dto.name),
            game_platform="Pokémon Champions",
            organizer=t_dto.organizer,
            location="Limitless Online",
            total_players=t_dto.player_count,
            source_url=f"https://play.limitlesstcg.com/tournament/{t_dto.id}",
            event_tier=classify_event_tier(t_dto.name, t_dto.organizer),
            battle_format=t_dto.battle_format,
        ))
        if existing is None or t_id in pending_ids or force:
            needs_standings.append(t_dto.id)

    # Tournaments listed by an earlier run whose standings are still pending are part
    # of the backlog even though the incremental listing no longer returns them.
    listed_now = set(needs_standings)
    for t_id in sorted(pending_ids):
        raw = t_id.removeprefix("limitless-")
        if raw not in listed_now:
            needs_standings.append(raw)
            listed_now.add(raw)
    return needs_standings, listed_dates, skipped


def _has_started(repo: TournamentRepository, raw_id: str, listed_dates: dict[str, datetime], now: datetime) -> bool:
    date = listed_dates.get(raw_id)
    if date is None:
        record = repo.get_tournament(f"limitless-{raw_id}")
        date = record.event_date if record else None
    return date is None or _as_utc(date) <= now


def _limitless_team(t_id: str, standing: LimitlessStanding) -> tuple[TournamentTeamRecord, list[TournamentTeamMemberRecord]] | None:
    """The records for one standing, or None when it published no decklist."""
    showdown_text = _assemble_showdown(standing.members)
    if not showdown_text:
        return None
    team = TournamentTeamRecord(
        tournament_id=t_id,
        player_name=standing.player_handle,
        placement=standing.placement,
        standing_label=f"Place #{standing.placement}",
        showdown_text=showdown_text,
        source_dataset="limitless_api",
        sync_source="limitless",
    )
    members: list[TournamentTeamMemberRecord] = []
    for slot, member in enumerate(standing.members, start=1):
        # The API's canonical_id is already the PokéAPI slug; fall back to the display name.
        canonical_id = member.canonical_id if member.canonical_id else format_api_name(member.display_name)
        members.append(TournamentTeamMemberRecord(
            slot_position=slot,
            canonical_id=canonical_id,
            species_name=member.display_name,
            base_canonical_id=base_canonical_id(canonical_id),
            moves=[move for raw in member.moves if (move := clean_roster_field(raw))],
            nature=normalize_nature(member.nature),
            item=clean_roster_field(member.item),
            ability=clean_roster_field(member.ability),
        ))
    return team, members


def _promote_regulation(repo: TournamentRepository, t_id: str, entries: list) -> None:
    """Move a tournament to the later regulation its rosters show it was played under."""
    tourney = repo.get_tournament(t_id)
    if tourney is None:
        return
    roster_species = [
        species
        for _, members in entries
        for member in members
        for species in (member.canonical_id, member.base_canonical_id)
        if species
    ]
    promoted = infer_roster_regulation(tourney.format_regulation, tourney.name, roster_species)
    if promoted and promoted != tourney.format_regulation:
        tourney.format_regulation = promoted
        repo.upsert_tournament(tourney)


def _sync_limitless(
    session: Session,
    repo: TournamentRepository,
    force: bool,
    max_age_days: int,
    limitless_provider: LimitlessProvider | None = None,
    on_progress: ProgressCallback | None = None,
) -> dict:
    """Ingests Limitless community tournaments and team decklists.

    Standings requests are capped per run to respect the API rate limit, so the
    tournaments left over form a backlog. Every tournament row is written with
    ``standings_synced=False`` and only flipped to True once its standings request
    actually succeeds, which is what lets later runs drain the backlog instead of
    skipping those tournaments forever as "already known".
    """
    provider = limitless_provider or LimitlessProvider()
    known_ids = {t_id.removeprefix("limitless-") for t_id in repo.list_tournament_ids(source_prefix="limitless-")}
    _report(on_progress, "listing", "Listing Limitless tournaments…")
    # The listing stops at the first page of already-known tournaments (unless forced,
    # when metadata such as player counts is refreshed all the way back).
    tournaments = provider.fetch_champions_tournaments(
        max_age_days=max_age_days, known_ids=None if force else known_ids
    )

    fetched_count = len(tournaments)
    now = datetime.now(timezone.utc)
    grace = timedelta(days=RECENT_EVENT_GRACE_DAYS)
    window_start = now - timedelta(days=max_age_days)

    # Only tournaments inside the sync window are worth standings requests; a pending
    # event that has aged past the window is simply left alone.
    pending_ids = repo.list_tournament_ids_pending_standings(source_prefix="limitless-", since=window_start)
    needs_standings, listed_dates, skipped_count = _record_listed_tournaments(repo, tournaments, pending_ids, force)

    # An event that has not started has no standings to fetch; requesting them only
    # spends the rate budget. It stays pending and is fetched once its date has passed.
    not_started = [raw for raw in needs_standings if not _has_started(repo, raw, listed_dates, now)]
    needs_standings = [raw for raw in needs_standings if raw not in set(not_started)]

    planned = min(len(needs_standings), _MAX_STANDINGS_PER_RUN)
    _report(on_progress, "standings", f"{fetched_count:,} tournaments listed · {len(needs_standings):,} awaiting standings", done=0, total=planned)

    # Batch-fetch standings with rate-limiting. Tournaments not reached this run keep
    # standings_synced=False and are retried by the next run.
    standings_batch = provider.fetch_standings_batch(
        tournament_ids=needs_standings,
        max_placement=None,  # All placements
        max_requests=_MAX_STANDINGS_PER_RUN,
        on_progress=lambda i, n, _tid: _report(on_progress, "standings", f"Fetching standings {i} of {n}", done=i - 1, total=n),
    )

    backlog_remaining = len(needs_standings) - len(standings_batch) + len(not_started)
    retry_recent = 0

    teams_added = 0
    for index, (raw_id, standings_list) in enumerate(standings_batch.items(), start=1):
        t_id = f"limitless-{raw_id}"
        # Replace rather than append, so a forced re-sync cannot duplicate rosters.
        repo.delete_teams_for_tournament(t_id)
        entries = [team for standing in standings_list if (team := _limitless_team(t_id, standing)) is not None]
        teams_added += repo.save_teams(entries)
        _promote_regulation(repo, t_id, entries)
        _report(on_progress, "standings", f"Saved standings {index} of {len(standings_batch)}", done=index, total=len(standings_batch), teams=teams_added)

        # The request succeeded, so this tournament leaves the backlog even when the
        # event published no decklists at all — otherwise it would be retried forever.
        # The one exception is an event that ran in the last few days: decklists are
        # published when it finishes, so an empty answer that soon is "not yet".
        date = _as_utc(listed_dates.get(raw_id))
        if not standings_list and date is not None and now - date < grace:
            retry_recent += 1
            backlog_remaining += 1
            continue
        repo.mark_standings_synced(t_id, True)

    return {
        "fetched": fetched_count,
        "added": teams_added,
        "skipped": skipped_count,
        "standings_synced": len(standings_batch) - retry_recent,
        "backlog_remaining": backlog_remaining,
        "not_started": len(not_started),
        "requests": getattr(provider, "requests_made", None),
        "rate_remaining": getattr(provider, "rate_remaining", None),
    }



def _vr_meta_from_record(record: TournamentRecord) -> dict:
    slug = record.tournament_id.removeprefix("vr-")
    registry = next((m for m in OFFICIAL_EVENT_SLUGS if m["slug"] == slug), {})
    date = record.event_date
    return {
        "slug": slug,
        "name": record.name,
        "date": registry.get("date") or (date.strftime("%Y-%m-%d") if date else ""),
        "game": record.game_platform or registry.get("game", "Pokémon Champions"),
        "format": registry.get("format") or record.format_regulation or "Regulation M-A",
        "location": record.location or registry.get("location", ""),
    }


def _register_official_event(repo: TournamentRepository, meta: dict, *, event_date: datetime | None = None) -> bool:
    """Store a discovered or registry event as pending; never touches an existing row."""
    date = event_date
    if date is None and meta.get("date"):
        try:
            date = datetime.fromisoformat(f"{meta['date']}T00:00:00+00:00")
        except ValueError:
            date = None
    return repo.add_tournament_if_missing(
        TournamentRecord(
            tournament_id=f"vr-{meta['slug']}",
            name=meta["name"],
            event_date=date or datetime.now(timezone.utc),
            format_regulation=normalize_format_regulation(meta.get("format", "Regulation M-A"), tournament_name=meta.get("name")),
            game_platform=meta.get("game", "Pokémon Champions"),
            organizer="Play! Pokémon Premier Events",
            location=meta.get("location", ""),
            total_players=0,
            source_url=f"https://victoryroad.pro/{meta['slug']}/",
            standings_synced=False,
            event_tier=classify_event_tier(meta["name"], "Play! Pokémon Premier Events"),
        )
    )


def _vr_retry_key(tournament_id: str) -> str:
    return f"victory_road.no_sheets_checked_at.{tournament_id}"


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _vr_read_is_due(repo: TournamentRepository, record: TournamentRecord, now: datetime) -> bool:
    """Should a pending official event's page be read on this run?

    Every run while the event is recent; afterwards at most once per
    VICTORY_ROAD_SLOW_RETRY_DAYS, counted from the last read that found no team list.
    Past the give-up age it is due once more, so the read that closes it happens.
    """
    age = now - _aware(record.event_date)
    if age <= timedelta(days=VICTORY_ROAD_RESULTS_GRACE_DAYS) or age > timedelta(days=VICTORY_ROAD_GIVE_UP_DAYS):
        return True
    stamp = repo.get_state(_vr_retry_key(record.tournament_id))
    if not stamp:
        return True
    try:
        last = _aware(datetime.fromisoformat(stamp))
    except ValueError:
        return True
    return now - last >= timedelta(days=VICTORY_ROAD_SLOW_RETRY_DAYS)


def _vr_no_sheets_message(record: TournamentRecord, now: datetime, network_error: bool) -> tuple[str, bool]:
    """(what to print, whether to stop asking) for a page read that produced no teams."""
    event_date = _aware(record.event_date)
    age_days = (now - event_date).days
    fast_until = event_date + timedelta(days=VICTORY_ROAD_RESULTS_GRACE_DAYS)
    give_up_on = event_date + timedelta(days=VICTORY_ROAD_GIVE_UP_DAYS)
    if network_error:
        return (f"⚠️ Victory Road: couldn't read the page for {record.name}; it stays queued and is retried.", False)
    if now >= give_up_on:
        return (
            f"⚠️ Victory Road: {record.name} still has no team list {age_days} days after the event — "
            "no longer checking. A forced sync from Settings will look again.",
            True,
        )
    if now < fast_until:
        plan = (f"checking on every sync until {fast_until:%d %b}, then every {VICTORY_ROAD_SLOW_RETRY_DAYS} days "
                f"until {give_up_on:%d %b}")
    else:
        plan = f"checking every {VICTORY_ROAD_SLOW_RETRY_DAYS} days until {give_up_on:%d %b}"
    return (f"ℹ️ Victory Road: {record.name} has no team list published yet — {plan}.", False)


def _calendar_is_stale(repo: TournamentRepository, now: datetime) -> bool:
    stamp = repo.get_state(_VR_CALENDAR_STATE_KEY)
    if not stamp:
        return True
    try:
        checked = datetime.fromisoformat(stamp)
    except ValueError:
        return True
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=timezone.utc)
    return now - checked > timedelta(hours=VICTORY_ROAD_CALENDAR_MAX_AGE_HOURS)


def _discover_official_events(
    repo: TournamentRepository, vr: VictoryRoadProvider, force: bool, now: datetime, on_progress: ProgressCallback | None
) -> int:
    """Store new events from the season calendars and the built-in registry; how many."""
    discovered = 0
    if force or _calendar_is_stale(repo, now):
        calendar_checked = False
        _report(on_progress, "official", "Checking Victory Road's season calendar…")
        for season in (now.year, now.year + 1):
            try:
                events = vr.fetch_season_calendar(season)
            except Exception as exc:  # noqa: BLE001 - discovery is best-effort
                log.warning(f"Victory Road calendar {season} unavailable: {exc}")
                continue
            calendar_checked = True
            for ev in events or []:
                if _register_official_event(repo, ev.to_meta(), event_date=ev.date):
                    discovered += 1
        if calendar_checked:
            repo.set_state(_VR_CALENDAR_STATE_KEY, now.isoformat())
    for meta in OFFICIAL_EVENT_SLUGS:
        if _register_official_event(repo, meta):
            discovered += 1
    return discovered


def _record_missing_results(repo: TournamentRepository, record: TournamentRecord, now: datetime, network_error: bool) -> bool:
    """Note an event page without a team list. True if it will be tried again later
    because no list has been published (not because the request failed)."""
    message, give_up = _vr_no_sheets_message(record, now, network_error)
    # The message keeps its ⚠️/ℹ️ prefix for the sync report; the log has the level.
    log.log(logging.WARNING if message.startswith("⚠️") else logging.INFO, message.split(" ", 1)[1])
    t_id = record.tournament_id
    if give_up:
        repo.mark_standings_synced(t_id, True)
        repo.set_state(_vr_retry_key(t_id), "")
    elif not network_error:
        repo.set_state(_vr_retry_key(t_id), now.isoformat())
        return True
    return False


def _upsert_official_event(repo: TournamentRepository, record: TournamentRecord, ev) -> None:
    """Fill in a pending event from what its results page says."""
    regulation = normalize_format_regulation(ev.format_regulation, tournament_name=record.name)
    repo.upsert_tournament(TournamentRecord(
        tournament_id=record.tournament_id,
        name=record.name,
        event_date=record.event_date,
        format_regulation=regulation if regulation != "Unknown" else record.format_regulation,
        game_platform=ev.game_platform or record.game_platform,
        organizer="Play! Pokémon Premier Events",
        location=record.location or ev.location,
        total_players=ev.total_players,
        source_url=f"https://victoryroad.pro/{ev.slug}/",
        event_tier=classify_event_tier(record.name, "Play! Pokémon Premier Events"),
    ))


def _sheets_to_fetch(repo: TournamentRepository, t_id: str, ev, force: bool) -> list:
    """The standings whose paste still has to be read."""
    if force:
        # Replace rather than append, so a forced re-sync cannot duplicate rosters.
        repo.delete_teams_for_tournament(t_id)
        already_stored: set[str] = set()
    else:
        # Resume: keep the teams a previous run managed to fetch, and repair any
        # placeholder 'Unknown Player' names now that plain-name scraping is supported.
        already_stored = repo.list_paste_urls_for_tournament(t_id)
        names_by_url = {
            st.paste_url: st.player_name
            for st in ev.standings
            if st.paste_url and st.player_name and st.player_name != "Unknown Player"
        }
        repo.repair_unknown_player_names(t_id, names_by_url)
    return [st for st in ev.standings
            if st.paste_id and st.placement <= VICTORY_ROAD_MAX_PLACEMENT and not (st.paste_url and st.paste_url in already_stored)]


def _fetch_paste(st, pokepast: PokepastProvider, vrpaste: VRPasteProvider) -> tuple[str, list[tuple[str, str]]]:
    """(Showdown text, [(canonical_id, species_name)]) of one sheet; raises if unreadable."""
    if st.paste_provider == "pokepast":
        text = _with_one_retry(lambda: pokepast.fetch_by_id(st.paste_id)).get("paste", "")
        return text, _parse_showdown_members(text)
    if st.paste_provider == "vrpaste":
        data = _with_one_retry(lambda: vrpaste.fetch_by_id(st.paste_id))
        return _assemble_showdown(data.members), [(format_api_name(m.display_name), m.display_name) for m in data.members]
    return "", []


def _victory_road_team(
    t_id: str, st, showdown_text: str, members_raw: list[tuple[str, str]]
) -> tuple[TournamentTeamRecord, list[TournamentTeamMemberRecord]]:
    team = TournamentTeamRecord(
        tournament_id=t_id,
        player_name=st.player_name,
        placement=st.placement,
        standing_label=f"Place #{st.placement}" if st.placement > 0 else "Participant",
        pokepast_url=st.paste_url,
        showdown_text=showdown_text,
        source_dataset="victory_road_pro",
        sync_source="victory_road",
        division=st.division,
    )
    try:
        parsed_slots = list(parse_showdown_text(showdown_text).slots)
    except Exception:
        parsed_slots = []
    member_moves = _moves_by_slot(showdown_text)
    members: list[TournamentTeamMemberRecord] = []
    for pos, (canonical_id, species_name) in enumerate(members_raw[:6], start=1):
        slot = parsed_slots[pos - 1] if pos - 1 < len(parsed_slots) else None
        raw_moves = list(slot.moves) if (slot and slot.moves) else (member_moves[pos - 1] if pos - 1 < len(member_moves) else [])
        members.append(TournamentTeamMemberRecord(
            slot_position=pos,
            canonical_id=canonical_id,
            species_name=species_name,
            base_canonical_id=base_canonical_id(canonical_id),
            moves=[move for raw in raw_moves if (move := clean_roster_field(raw))],
            nature=normalize_nature(slot.nature) if slot else None,
            item=clean_roster_field(slot.item_name) if slot else None,
            ability=clean_roster_field(slot.ability_name) if slot else None,
        ))
    return team, members


def _read_sheets(
    t_id: str, event_name: str, sheets: list, pokepast: PokepastProvider, vrpaste: VRPasteProvider,
    on_progress: ProgressCallback | None, teams_so_far: int,
) -> tuple[list, int]:
    """Fetch each sheet's paste; (team entries to save, how many could not be fetched)."""
    entries: list[tuple[TournamentTeamRecord, list[TournamentTeamMemberRecord]]] = []
    errors = 0
    for st in sheets:
        _report(on_progress, "pastes", f"{event_name}: fetching team {len(entries) + errors + 1} of {len(sheets)}", done=len(entries) + errors, total=len(sheets), teams=teams_so_far)
        try:
            showdown_text, members_raw = _fetch_paste(st, pokepast, vrpaste)
        except Exception as exc:  # noqa: BLE001 - one bad paste must not lose the event
            host = "Pokepast" if st.paste_provider == "pokepast" else "VRPaste"
            log.warning(f"Could not fetch {host} '{st.paste_id}' for {st.player_name}: {exc}")
            errors += 1
            continue
        if _PASTE_DELAY_S:
            time.sleep(_PASTE_DELAY_S)
        if showdown_text:
            entries.append(_victory_road_team(t_id, st, showdown_text, members_raw))
    return entries, errors


def _sync_victory_road(
    session: Session,
    repo: TournamentRepository,
    force: bool,
    vr_provider: VictoryRoadProvider | None = None,
    pokepast_provider: PokepastProvider | None = None,
    vrpaste_provider: VRPasteProvider | None = None,
    on_progress: ProgressCallback | None = None,
) -> dict:
    """Ingests official Play! Pokémon events from Victory Road.

    Discovery: the season calendar pages (this season and the next) list every event
    with its date, name, city and format; new ones are stored as pending. The static
    registry seeds the same way, so the app works before the first calendar read.
    Reading: at most VICTORY_ROAD_PAGES_PER_RUN finished, pending events are read per
    run, newest first, and the top VICTORY_ROAD_MAX_PLACEMENT sheets ingested. A page
    without a team list is retried on every run for VICTORY_ROAD_RESULTS_GRACE_DAYS after
    the event, then every VICTORY_ROAD_SLOW_RETRY_DAYS until VICTORY_ROAD_GIVE_UP_DAYS,
    then closed; events waiting out a slow retry do not use the page budget. A partly
    ingested event stays pending and only its missing sheets are fetched.
    """
    vr = vr_provider or VictoryRoadProvider()
    pokepast = pokepast_provider or PokepastProvider()
    vrpaste = vrpaste_provider or VRPasteProvider()
    now = datetime.now(timezone.utc)

    discovered = _discover_official_events(repo, vr, force, now, on_progress)

    # -- queue -------------------------------------------------------------------------------
    queue = repo.list_official_events(ended_before=now, pending_only=not force)
    # Events in their slow-retry phase that are not due yet must not use up this run's
    # page budget — filtered before the cut, so a due event behind them still gets read.
    due = queue if force else [r for r in queue if _vr_read_is_due(repo, r, now)]
    waiting = len(queue) - len(due)
    candidates = due[:_VR_PAGES_PER_RUN]
    skipped_count = len(due) - len(candidates)
    fetched_count = 0
    added_count = 0
    teams_added = 0
    paste_errors = 0
    no_results = 0
    awaiting_lists = 0

    for index, record in enumerate(candidates, start=1):
        t_id = record.tournament_id
        _report(on_progress, "official", f"Reading {record.name} ({index} of {len(candidates)})…", done=index - 1, total=len(candidates), teams=teams_added)
        ev = vr.fetch_event(_vr_meta_from_record(record), masters_only=True)
        if ev is None:
            # ``is True``: providers without the flag (and test doubles) mean "no team list".
            network_error = getattr(vr, "last_fetch_failed", False) is True
            awaiting_lists += _record_missing_results(repo, record, now, network_error)
            no_results += 1
            continue
        fetched_count += 1
        repo.set_state(_vr_retry_key(t_id), "")

        _upsert_official_event(repo, record, ev)
        sheets = _sheets_to_fetch(repo, t_id, ev, force)
        entries, event_errors = _read_sheets(t_id, record.name, sheets, pokepast, vrpaste, on_progress, teams_added)
        paste_errors += event_errors
        teams_added += repo.save_teams(entries)
        added_count += 1
        # Only a complete event leaves the backlog; a partial one is re-read next run
        # and just the missing pastes are fetched.
        repo.mark_standings_synced(t_id, event_errors == 0)

    return {
        "fetched": fetched_count,
        "added": teams_added,
        "events_ingested": added_count,
        "skipped": skipped_count,
        "paste_errors": paste_errors,
        "discovered": discovered,
        "no_results": no_results,
        "waiting": waiting,
        "awaiting_lists": awaiting_lists + waiting,
        # Pages that answered, with or without a team list: proof the source is reachable.
        "pages_read": fetched_count + awaiting_lists,
        "queued": max(0, len(queue) - added_count - no_results),
    }


def _with_one_retry(call, pause_s: float = 1.0):
    """Run ``call``; on failure wait briefly and try once more (paste hosts hiccup)."""
    try:
        return call()
    except Exception:  # noqa: BLE001 - retried once, then surfaced by the caller
        time.sleep(pause_s)
        return call()


def sync_tournaments(
    session: Session,
    force: bool = False,
    max_age_days: int = LIMITLESS_MAX_AGE_DAYS,
    include_official: bool = True,
    limitless_provider: LimitlessProvider | None = None,
    vr_provider: VictoryRoadProvider | None = None,
    pokepast_provider: PokepastProvider | None = None,
    vrpaste_provider: VRPasteProvider | None = None,
    on_progress: ProgressCallback | None = None,
) -> dict:
    """Master sync function ingesting tournament data into local SQLite DB.

    Flow:
      1. Fetch Limitless community datasets.
      2. Fetch Victory Road official premier event datasets.
      3. Return execution metrics summary dict.

    Only one sync runs per process; a second call while one is running returns a zero
    result with status "busy". ``on_progress`` receives SyncProgress snapshots.
    """
    if not _SYNC_LOCK.acquire(blocking=False):
        _report(on_progress, "busy", "A sync is already running")
        return _skipped_result("busy")
    try:
        return _sync_tournaments_locked(
            session, force=force, max_age_days=max_age_days, include_official=include_official,
            limitless_provider=limitless_provider, vr_provider=vr_provider,
            pokepast_provider=pokepast_provider, vrpaste_provider=vrpaste_provider, on_progress=on_progress,
        )
    except BaseException as exc:
        _report(on_progress, "error", f"Sync failed: {exc}")
        raise
    finally:
        _SYNC_LOCK.release()


def _sync_tournaments_locked(
    session: Session,
    *,
    force: bool,
    max_age_days: int,
    include_official: bool,
    limitless_provider: LimitlessProvider | None,
    vr_provider: VictoryRoadProvider | None,
    pokepast_provider: PokepastProvider | None,
    vrpaste_provider: VRPasteProvider | None,
    on_progress: ProgressCallback | None,
) -> dict:
    repo = TournamentRepository(session)

    res_limitless = _sync_limitless(
        session=session,
        repo=repo,
        force=force,
        max_age_days=max_age_days,
        limitless_provider=limitless_provider,
        on_progress=on_progress,
    )

    res_official = {
        "fetched": 0,
        "added": 0,
        "events_ingested": 0,
        "skipped": 0,
        "paste_errors": 0,
    }
    if include_official:
        res_official = _sync_victory_road(
            session=session,
            repo=repo,
            force=force,
            vr_provider=vr_provider,
            pokepast_provider=pokepast_provider,
            vrpaste_provider=vrpaste_provider,
            on_progress=on_progress,
        )

    status = "synced"
    # "Offline" only when nothing answered. A Victory Road page read that found no team
    # list yet is not an outage, and must not be reported as one.
    reached_official = res_official.get("pages_read", res_official["fetched"])
    if res_limitless["fetched"] == 0 and reached_official == 0 and res_limitless.get("standings_synced", 0) == 0:
        status = "offline"
    elif res_official.get("paste_errors", 0) > 0:
        status = "partial"

    result = {
        "limitless": res_limitless,
        "victory_road": res_official,
        "status": status,
    }
    _warm_preset_builds(session)
    _report(on_progress, "done", summarize_sync_result(result), teams=res_limitless["added"] + res_official["added"])
    return result


def _warm_preset_builds(session: Session) -> None:
    """Compute the tournament sets if a sync (or a migration) dropped them.

    It takes seconds on a large database: better here, on the sync's worker, than when
    a team slot or the calculator first asks.
    """
    try:
        repo = TournamentRepository(session)
        preferred = repo.get_state("pref_battle_format") or "doubles"
        for battle_format in dict.fromkeys((preferred, "doubles")):    # the Teams view reads doubles
            if repo.get_cached_preset_builds(battle_format) is None:
                TournamentService(session).common_builds_by_species(battle_format=battle_format)
    except Exception as exc:  # noqa: BLE001 - the sets are computed on demand otherwise
        log.warning("Could not prepare the tournament sets: %s", exc, exc_info=exc)


def summarize_sync_result(result: dict) -> str:
    """One line for a toast or caption: what a sync did and what is left."""
    lim = result.get("limitless") or {}
    vr = result.get("victory_road") or {}
    status = result.get("status")
    if status == "busy":
        return "A sync is already running"
    if status == "recent":
        return "Already synced recently"
    if status == "offline":
        return "Tournament sources unreachable"
    added = int(lim.get("added", 0) or 0) + int(vr.get("added", 0) or 0)
    events = int(lim.get("standings_synced", 0) or 0) + int(vr.get("events_ingested", 0) or 0)
    bits = [f"{added:,} new team{'s' if added != 1 else ''}", f"{events:,} event{'s' if events != 1 else ''}"]
    backlog = int(lim.get("backlog_remaining", 0) or 0) + int(vr.get("queued", 0) or 0)
    if backlog:
        bits.append(f"{backlog:,} still queued")
    if vr.get("discovered"):
        bits.append(f"{vr['discovered']} official event{'s' if vr['discovered'] != 1 else ''} discovered")
    if vr.get("awaiting_lists"):
        n = int(vr["awaiting_lists"])
        bits.append(f"{n} official event{'s' if n != 1 else ''} awaiting team lists")
    if vr.get("paste_errors"):
        bits.append(f"{vr['paste_errors']} paste{'s' if vr['paste_errors'] != 1 else ''} failed")
    return "Synced · " + " · ".join(bits)


# ---------------------------------------------------------------------------
# Startup sync guard
# ---------------------------------------------------------------------------
# The GUI syncs on launch. In web mode main(page) runs once per browser tab, so the
# guard is process-wide: the first session syncs, later ones get None.
_STARTUP_SYNC_LOCK = threading.Lock()
_STARTUP_SYNC_DONE = False


def startup_sync_due(session: Session, min_interval_hours: float = STARTUP_SYNC_MIN_INTERVAL_HOURS) -> bool:
    """Whether the launch-time sync should run.

    It runs when nothing has ever synced, when the last successful sync is older than
    the interval, or when standings are still pending from an earlier run (the backlog
    drains a slice per run and the provider's rate budget keeps that safe).
    """
    repo = TournamentRepository(session)
    last = repo.last_standings_sync_at()
    if last is None:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - last >= timedelta(hours=min_interval_hours):
        return True
    window_start = datetime.now(timezone.utc) - timedelta(days=LIMITLESS_MAX_AGE_DAYS)
    return bool(repo.list_tournament_ids_pending_standings(since=window_start))


def _skipped_result(reason: str) -> dict:
    zero_l = {"fetched": 0, "added": 0, "skipped": 0, "standings_synced": 0, "backlog_remaining": 0}
    zero_v = {"fetched": 0, "added": 0, "events_ingested": 0, "skipped": 0, "paste_errors": 0}
    return {"limitless": zero_l, "victory_road": zero_v, "status": reason}


def sync_tournaments_once_per_process(
    *, min_interval_hours: float = STARTUP_SYNC_MIN_INTERVAL_HOURS, **kwargs
) -> dict | None:
    """Run ``sync_tournaments`` in a fresh session, at most once per process.

    Returns the sync result, ``None`` if a sync has already been started by this
    process, or a zero result with status "recent" when the last sync is fresh and
    no backlog is waiting. Safe to call from a worker thread.
    """
    global _STARTUP_SYNC_DONE
    with _STARTUP_SYNC_LOCK:
        if _STARTUP_SYNC_DONE:
            return None
        _STARTUP_SYNC_DONE = True
    with get_session() as session:
        if not startup_sync_due(session, min_interval_hours):
            _warm_preset_builds(session)
            return _skipped_result("recent")
        return sync_tournaments(session, **kwargs)


def reset_startup_sync_guard() -> None:
    """Test hook: allow ``sync_tournaments_once_per_process`` to run again."""
    global _STARTUP_SYNC_DONE
    with _STARTUP_SYNC_LOCK:
        _STARTUP_SYNC_DONE = False
