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


_PREFIXES = ("ability:", "level:", "evs:", "stat points:", "sp:", "ivs:", "tera type:", "shiny:", "nature:")


@dataclass
class _Draft:
    """The slot being read: its header line, then whatever property and move lines follow.

    Properties met before any header stay on the draft and go to the first species after them.
    """

    header: str = ""
    species: Optional[str] = None
    nickname: Optional[str] = None
    gender: Optional[str] = None
    item: Optional[str] = None
    ability: Optional[str] = None
    level: int = 50
    shiny: bool = False
    tera: Optional[str] = None
    nature: Optional[str] = None
    evs: dict[str, int] = field(default_factory=dict)
    ivs: dict[str, int] = field(default_factory=dict)
    moves: list[str] = field(default_factory=list)

    def read(self, line: str, warnings: list[str]) -> bool:
        """Take a property or move line; False when it is neither (a header, then)."""
        if self.species and line.startswith("- "):    # before a species, a move reads as a header
            if line[2:].strip():
                self.moves.append(line[2:].strip())
            return True
        ll = line.lower().strip()
        words = ll.split()
        if len(words) == 2 and words[1] == "nature" and not ll.startswith(_PREFIXES):
            self._set_nature(words[0])
            return True
        prefix = next((p for p in _PREFIXES if ll.startswith(p)), None)
        if prefix is None:
            return False
        self._property(prefix, line.split(":", 1)[1], line, warnings)
        return True

    def _property(self, prefix: str, value: str, line: str, warnings: list[str]) -> None:
        if prefix == "ability:":
            self.ability = value.strip() or None
        elif prefix == "level:":
            try:
                self.level = int(value.strip())
            except ValueError:
                warnings.append(f"Could not parse level from: {line!r}")
        elif prefix in ("evs:", "stat points:", "sp:"):   # the last two: this app's own display label
            self.evs = _parse_spread_line(value)
        elif prefix == "ivs:":
            self.ivs = _parse_spread_line(value)
        elif prefix == "tera type:":
            self.tera = value.strip() or None
        elif prefix == "shiny:":
            self.shiny = value.strip().lower() == "yes"
        else:
            self._set_nature(value.strip())

    def _set_nature(self, value: str) -> None:
        canon = normalize_nature(value)
        self.nature = canon.capitalize() if canon else None

    def finish(self, warnings: list[str]) -> ParsedSlot:
        label = self.species.strip()
        points, converted = _points_from_paste(self.evs)
        if converted:
            warnings.append(f"{label}: EV spread converted to stat points ({format_points(points) or 'none'})")
        for problem in validate_points(points):
            warnings.append(f"{label}: {problem} — clamped")
        if any(v != 31 for v in self.ivs.values()):
            warnings.append(f"{label}: IVs ignored — Champions fixes IVs at 31")
        if self.level != 50:
            warnings.append(f"{label}: level {self.level} ignored — Champions is level 50")
        return ParsedSlot(
            raw_header=self.header,
            species_name=label,
            showdown_form_key=_normalize_showdown_key(self.species),
            nickname=self.nickname,
            item_name=self.item,
            ability_name=self.ability,
            level=self.level,
            gender=self.gender,
            shiny=self.shiny,
            tera_type=self.tera,
            moves=tuple(self.moves[:4]),
            points={k: min(MAX_POINTS_PER_STAT, v) for k, v in points.items() if k in STAT_KEYS and v > 0},
            points_converted=converted,
            nature=self.nature,
        )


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
    draft = _Draft()

    def commit() -> None:
        nonlocal draft
        if draft.species:
            slots.append(draft.finish(warnings))
            draft = _Draft()

    for raw_line in paste_text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            commit()
            continue
        if draft.read(line, warnings):
            continue
        commit()    # a header without a blank line before it
        draft.header = line
        species, draft.nickname, draft.gender, draft.item = _parse_header(line)
        draft.species = species or None
        if not species:
            warnings.append(f"Could not parse species from header: {line!r}")
    commit()

    return ParsedTeamResult(
        title=None,
        author=None,
        notes=None,
        slots=tuple(slots),
        warnings=tuple(warnings),
        is_valid=len(slots) > 0,
    )
