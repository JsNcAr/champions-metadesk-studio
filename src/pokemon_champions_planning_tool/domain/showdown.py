"""Reading a Showdown paste: text in, one ``ParsedSlot`` per Pokémon out. Pure."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .stat_calc import MAX_POINTS_PER_STAT, MAX_POINTS_TOTAL, STAT_KEYS, format_points, normalize_nature, points_from_evs, validate_points


_SHOWDOWN_STAT_ALIASES: dict[str, str] = {
    "hp": "hp",
    "atk": "attack",
    "def": "defense",
    "spa": "special_attack",
    "spd": "special_defense",
    "spe": "speed",
    "attack": "attack",
    "defense": "defense",
    "special_attack": "special_attack",
    "special_defense": "special_defense",
    "speed": "speed",
}


@dataclass(frozen=True)
class ParsedSlot:
    """A single Pokémon slot parsed from Showdown format text."""

    raw_header: str
    species_name: str           # e.g. "Iron Hands"
    showdown_form_key: str      # e.g. "iron-hands" (normalised Showdown key)
    nickname: Optional[str] = None
    resolved_canonical_id: Optional[str] = None  # Set after catalog resolution
    item_name: Optional[str] = None
    ability_name: Optional[str] = None
    level: int = 50
    gender: Optional[str] = None   # "M", "F", or None
    shiny: bool = False
    tera_type: Optional[str] = None
    moves: tuple[str, ...] = field(default_factory=tuple)
    # Champions stat points. A paste's "EVs:" line carries points in Champions format; a
    # mainline 252-style spread is converted (and flagged) so its stats stay the same.
    points: dict[str, int] = field(default_factory=dict)
    points_converted: bool = False
    nature: Optional[str] = None


@dataclass(frozen=True)
class ParsedTeamResult:
    """Result returned by the Showdown parser."""

    title: Optional[str]
    author: Optional[str]
    notes: Optional[str]
    slots: tuple[ParsedSlot, ...]
    warnings: tuple[str, ...]
    is_valid: bool   # True if at least one slot was parsed without fatal error

_EV_IV_PART_RE = re.compile(r"(\d+)\s+([A-Za-z/]+)")

_GENDER_RE = re.compile(r"\s+\(([MF])\)\s*$", re.IGNORECASE)


def _points_from_paste(values: dict[str, int]) -> tuple[dict[str, int], bool]:
    """Stat points from an "EVs:" line: verbatim when it already fits Champions' limits,
    otherwise converted from mainline EVs. Returns (points, converted)."""
    if not values:
        return {}, False
    # 33–35 in one stat is a typo in a points line, not an EV spread; anything larger is EVs.
    if any(v > MAX_POINTS_PER_STAT + 3 for v in values.values()) or sum(values.values()) > MAX_POINTS_TOTAL:
        return points_from_evs(values), True
    return {k: int(v) for k, v in values.items() if int(v) > 0}, False


def _parse_spread_line(line: str) -> dict[str, int]:
    """Parse ``252 HP / 4 Def / 252 Spe`` into ``{hp: 252, defense: 4, speed: 252}``."""
    result: dict[str, int] = {}
    for m in _EV_IV_PART_RE.finditer(line):
        value = int(m.group(1))
        raw_key = m.group(2).strip().lower().rstrip("/").strip()
        canonical = _SHOWDOWN_STAT_ALIASES.get(raw_key)
        if canonical:
            result[canonical] = value
    return result


def _parse_header(raw_line: str) -> tuple[str, Optional[str], Optional[str], Optional[str]]:
    """Right-to-Left step-based header parser.

    Handles all formats including:
    - ``Nickname (Species-Form) (M) @ Item Name``
    - ``Species-Form (F) @ Item Name``
    - ``Iron Hands @ Booster Energy``
    - ``Type: Null``
    - ``Ho-Oh``

    Returns:
        (species_raw, nickname, gender, item)
    """
    line = raw_line.strip()

    # Step 1: Split on last " @ " to extract item
    item: Optional[str] = None
    if " @ " in line:
        at_idx = line.rfind(" @ ")
        item = line[at_idx + 3:].strip() or None
        line = line[:at_idx].strip()

    # Step 2: Extract gender suffix "(M)" or "(F)"
    gender: Optional[str] = None
    m = _GENDER_RE.search(line)
    if m:
        gender = m.group(1).upper()
        line = line[:m.start()].strip()

    # Step 3: Check for "(Species)" pattern at end → indicates a nickname precedes it
    nickname: Optional[str] = None
    species_raw: str = line

    if line.endswith(")"):
        # Find the matching opening paren
        open_idx = line.rfind("(")
        if open_idx > 0:
            candidate_species = line[open_idx + 1:-1].strip()
            candidate_nickname = line[:open_idx].strip()
            # Only treat as nickname+species if the "nickname" is non-empty
            if candidate_nickname:
                nickname = candidate_nickname
                species_raw = candidate_species

    return species_raw, nickname, gender, item


def _normalize_showdown_key(raw: str) -> str:
    """Convert a species/form string to the normalised Showdown key format."""
    return raw.strip().lower().replace(" ", "-").replace("'", "")


def parse_showdown_text(paste_text: str) -> ParsedTeamResult:
    """Parse raw Showdown-format text into a :class:`ParsedTeamResult`.

    The parser is line-based and uses a deterministic state machine:
    - A **header line** starts a new slot (not beginning with ``-``, not a
      key-value property, and not blank).
    - **Property lines** (``Ability:``, ``Level:``, ``EVs:``, ``IVs:``,
      ``Tera Type:``, ``Shiny:``, ``<Nature> Nature``) populate the current slot.
    - **Move lines** start with ``- ``.
    - **Blank lines** commit the current slot and start a new one.

    Non-fatal issues are collected in :attr:`ParsedTeamResult.warnings` rather
    than raising exceptions.
    """
    slots: list[ParsedSlot] = []
    warnings: list[str] = []

    # State for the current slot being built
    _header: Optional[str] = None
    _species_raw: Optional[str] = None
    _nickname: Optional[str] = None
    _gender: Optional[str] = None
    _item: Optional[str] = None
    _ability: Optional[str] = None
    _level: int = 50
    _shiny: bool = False
    _tera: Optional[str] = None
    _nature: Optional[str] = None
    _evs: dict[str, int] = {}
    _ivs: dict[str, int] = {}
    _moves: list[str] = []

    _NATURE_NAMES = {
        "hardy", "lonely", "brave", "adamant", "naughty", "bold", "docile",
        "relaxed", "impish", "lax", "timid", "hasty", "serious", "jolly",
        "naive", "modest", "mild", "quiet", "bashful", "rash", "calm",
        "gentle", "sassy", "careful", "quirky",
    }

    def _is_nature_line(line: str) -> bool:
        parts = line.strip().lower().split()
        return len(parts) == 2 and parts[1] == "nature"

    def _is_move_line(line: str) -> bool:
        return line.startswith("- ")

    def _commit_slot():
        nonlocal _header, _species_raw, _nickname, _gender, _item
        nonlocal _ability, _level, _shiny, _tera, _nature, _evs, _ivs, _moves
        if _species_raw is None:
            return
        key = _normalize_showdown_key(_species_raw)
        species_label = _species_raw.strip()
        points, converted = _points_from_paste(_evs)
        if converted:
            warnings.append(f"{species_label}: EV spread converted to stat points ({format_points(points) or 'none'})")
        for problem in validate_points(points):
            warnings.append(f"{species_label}: {problem} — clamped")
        points = {k: min(MAX_POINTS_PER_STAT, v) for k, v in points.items() if k in STAT_KEYS and v > 0}
        if any(v != 31 for v in _ivs.values()):
            warnings.append(f"{species_label}: IVs ignored — Champions fixes IVs at 31")
        if _level != 50:
            warnings.append(f"{species_label}: level {_level} ignored — Champions is level 50")
        slots.append(ParsedSlot(
            raw_header=_header or "",
            species_name=_species_raw.strip(),
            showdown_form_key=key,
            nickname=_nickname,
            item_name=_item,
            ability_name=_ability,
            level=_level,
            gender=_gender,
            shiny=_shiny,
            tera_type=_tera,
            moves=tuple(_moves[:4]),
            points=points,
            points_converted=converted,
            nature=_nature,
        ))
        # Reset state
        _header = _species_raw = _nickname = _gender = _item = None
        _ability = _tera = _nature = None
        _level = 50
        _shiny = False
        _evs = {}
        _ivs = {}
        _moves = []

    lines = paste_text.splitlines()
    for raw_line in lines:
        line = raw_line.rstrip()

        # Blank line → commit current slot
        if not line.strip():
            _commit_slot()
            continue

        # Move line
        if _is_move_line(line) and _species_raw is not None:
            move_name = line[2:].strip()
            if move_name:
                _moves.append(move_name)
            continue

        # Property lines
        ll = line.lower().strip()
        if ll.startswith("ability:"):
            _ability = line.split(":", 1)[1].strip() or None
            continue
        if ll.startswith("level:"):
            try:
                _level = int(line.split(":", 1)[1].strip())
            except ValueError:
                warnings.append(f"Could not parse level from: {line!r}")
            continue
        if ll.startswith(("evs:", "stat points:", "sp:")):   # the last two: this app's own display label
            _evs = _parse_spread_line(line.split(":", 1)[1])
            continue
        if ll.startswith("ivs:"):
            _ivs = _parse_spread_line(line.split(":", 1)[1])
            continue
        if ll.startswith("tera type:"):
            _tera = line.split(":", 1)[1].strip() or None
            continue
        if ll.startswith("shiny:"):
            _shiny = line.split(":", 1)[1].strip().lower() == "yes"
            continue
        if ll.startswith("nature:"):
            canon = normalize_nature(line.split(":", 1)[1].strip())
            _nature = canon.capitalize() if canon else None
            continue
        if _is_nature_line(line):
            canon = normalize_nature(line.strip().split()[0])
            _nature = canon.capitalize() if canon else None
            continue

        # If it is not a known property/move, treat it as a header for a new slot
        if _species_raw is not None:
            # A new slot starts before a blank line — commit the previous one
            _commit_slot()

        _header = line
        _species_raw, _nickname, _gender, _item = _parse_header(line)
        if not _species_raw:
            warnings.append(f"Could not parse species from header: {line!r}")
            _species_raw = None

    # Commit any trailing slot not followed by a blank line
    _commit_slot()

    return ParsedTeamResult(
        title=None,
        author=None,
        notes=None,
        slots=tuple(slots),
        warnings=tuple(warnings),
        is_valid=len(slots) > 0,
    )
