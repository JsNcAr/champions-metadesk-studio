from collections.abc import Iterable
from functools import lru_cache
import re
"""Canonical Pokemon naming helpers."""


_FORM_MEGA_DISPLAY_NAMES: dict[str, str] = {
    "tatsugiri-curly-mega": "Mega Tatsugiri (Curly)",
    "tatsugiri-droopy-mega": "Mega Tatsugiri (Droopy)",
    "tatsugiri-stretchy-mega": "Mega Tatsugiri (Stretchy)",
    "meowstic-m-mega": "Mega Meowstic (Male)",
    "meowstic-f-mega": "Mega Meowstic (Female)",
    "magearna-original-mega": "Mega Magearna (Original)",
}

_FORM_DISPLAY_NAMES: dict[str, str] = {
    "tatsugiri-curly": "Tatsugiri (Curly)",
    "tatsugiri-droopy": "Tatsugiri (Droopy)",
    "tatsugiri-stretchy": "Tatsugiri (Stretchy)",
    "greninja-bond": "Greninja (Battle Bond)",
}


def format_display_name(api_name):
    """Converts a PokéAPI identifier into a consistent display name."""
    if not api_name:
        return ""

    lowered = api_name.strip().lower()
    if lowered in _FORM_MEGA_DISPLAY_NAMES:
        return _FORM_MEGA_DISPLAY_NAMES[lowered]
    if lowered in _FORM_DISPLAY_NAMES:
        return _FORM_DISPLAY_NAMES[lowered]

    if lowered.endswith("-mega-x"):
        return f"Mega {lowered.removesuffix('-mega-x').title()} X"
    if lowered.endswith("-mega-y"):
        return f"Mega {lowered.removesuffix('-mega-y').title()} Y"
    if lowered.endswith("-mega-z"):   # Champions' Z Megas (Garchomp, Absol…)
        return f"Mega {lowered.removesuffix('-mega-z').title()} Z"
    if lowered.endswith("-mega"):
        return f"Mega {lowered.removesuffix('-mega').title()}"

    regional_labels = {
        "alola": "Alolan",
        "galar": "Galarian",
        "hisui": "Hisuian",
        "paldea": "Paldean",
    }
    for region, label in regional_labels.items():
        suffix = f"-{region}"
        if api_name.endswith(suffix):
            return f"{label} {api_name.removesuffix(suffix).title()}"

    return api_name.title()


# Species whose plain id names a specific default form. PokéAPI and Showdown both file
# these under the bare species id, so the name alone hides which form it is; the label is
# shown next to the name wherever a Pokémon is rendered. Maushold is left out on purpose:
# Showdown's default is Family of Three while PokéAPI's is Family of Four.
DEFAULT_FORM_LABELS: dict[str, str] = {
    "basculegion": "Male",
    "meowstic": "Male",
    "pyroar": "Male",
    "indeedee": "Male",
    "oinkologne": "Male",
    "aegislash": "Shield",
    "lycanroc": "Midday",
    "mimikyu": "Disguised",
    "morpeko": "Full Belly",
    "palafin": "Zero",
    "gourgeist": "Average",
    "urshifu": "Single Strike",
    "ogerpon": "Teal Mask",
    "tatsugiri": "Curly",
    "toxtricity": "Amped",
}


def default_form_label(canonical_id: str | None) -> str | None:
    """The implicit form behind a bare species id ("basculegion" → "Male"), else None."""
    return DEFAULT_FORM_LABELS.get((canonical_id or "").strip().lower())


def qualified_name(display_name: str, canonical_id: str | None) -> str:
    """``display_name`` with the implicit default form appended: "Basculegion (Male)"."""
    label = default_form_label(canonical_id)
    return f"{display_name} ({label})" if label and label.lower() not in display_name.lower() else display_name


# Explicit canonical overrides for common VGC / Showdown display names
_SPECIES_ALIAS_MAP: dict[str, str] = {
    "rapid strike urshifu": "urshifu-rapid-strike",
    "urshifu rapid strike": "urshifu-rapid-strike",
    "urshifu-rapid-strike": "urshifu-rapid-strike",
    "single strike urshifu": "urshifu-single-strike",
    "urshifu single strike": "urshifu-single-strike",
    "urshifu-single-strike": "urshifu-single-strike",
    "hearthflame mask ogerpon": "ogerpon-hearthflame",
    "ogerpon hearthflame": "ogerpon-hearthflame",
    "ogerpon-hearthflame": "ogerpon-hearthflame",
    "cornerstone mask ogerpon": "ogerpon-cornerstone",
    "ogerpon cornerstone": "ogerpon-cornerstone",
    "ogerpon-cornerstone": "ogerpon-cornerstone",
    "wellspring mask ogerpon": "ogerpon-wellspring",
    "ogerpon wellspring": "ogerpon-wellspring",
    "ogerpon-wellspring": "ogerpon-wellspring",
    "bloodmoon ursaluna": "ursaluna-bloodmoon",
    "ursaluna bloodmoon": "ursaluna-bloodmoon",
    "ursaluna-bloodmoon": "ursaluna-bloodmoon",
    "eternal flower floette": "floette-eternal",
    "floette eternal": "floette-eternal",
    "floette-eternal": "floette-eternal",
    "floette eternal flower": "floette-eternal",
    "hisuian arcanine": "arcanine-hisui",
    "arcanine hisuian": "arcanine-hisui",
    "arcanine hisui": "arcanine-hisui",
    "arcanine-hisui": "arcanine-hisui",
    "hisuian-arcanine": "arcanine-hisui",
    "hisuian samurott": "samurott-hisui",
    "samurott-hisui": "samurott-hisui",
    "hisuian zoroark": "zoroark-hisui",
    "zoroark-hisui": "zoroark-hisui",
    "hisuian goodra": "goodra-hisui",
    "goodra-hisui": "goodra-hisui",
    "hisuian decidueye": "decidueye-hisui",
    "decidueye-hisui": "decidueye-hisui",
    "hisuian typhlosion": "typhlosion-hisui",
    "typhlosion-hisui": "typhlosion-hisui",
    "shadow rider calyrex": "calyrex-shadow",
    "calyrex shadow": "calyrex-shadow",
    "ice rider calyrex": "calyrex-ice",
    "calyrex ice": "calyrex-ice",
    "landorus therian": "landorus-therian",
    "thundurus therian": "thundurus-therian",
    "tornadus therian": "tornadus-therian",
    "enamorus therian": "enamorus-therian",
    # Gender-differentiated forms
    "indeedee-f": "indeedee-f",
    "indeedee f": "indeedee-f",
    "indeedee female": "indeedee-f",
    "indeedee-female": "indeedee-f",
    "indeedee (female)": "indeedee-f",
    "indeedee ♀": "indeedee-f",
    "indeedee m": "indeedee",
    "indeedee male": "indeedee",
    "indeedee-male": "indeedee",
    "indeedee (male)": "indeedee",
    "indeedee ♂": "indeedee",
    "basculegion-f": "basculegion-f",
    "basculegion f": "basculegion-f",
    "basculegion female": "basculegion-f",
    "basculegion-female": "basculegion-f",
    "basculegion (female)": "basculegion-f",
    "basculegion ♀": "basculegion-f",
    "basculegion m": "basculegion",
    "basculegion male": "basculegion",
    "basculegion-male": "basculegion",
    "basculegion (male)": "basculegion",
    "basculegion ♂": "basculegion",
    "meowstic-f": "meowstic-f",
    "meowstic f": "meowstic-f",
    "meowstic female": "meowstic-f",
    "meowstic-female": "meowstic-f",
    "meowstic (female)": "meowstic-f",
    "meowstic ♀": "meowstic-f",
    "meowstic m": "meowstic",
    "meowstic male": "meowstic",
    "meowstic-male": "meowstic",
    "meowstic (male)": "meowstic",
    "meowstic ♂": "meowstic",
    "oinkologne-f": "oinkologne-f",
    "oinkologne f": "oinkologne-f",
    "oinkologne female": "oinkologne-f",
    "oinkologne-female": "oinkologne-f",
    "oinkologne (female)": "oinkologne-f",
    "oinkologne ♀": "oinkologne-f",
    "oinkologne m": "oinkologne",
    "oinkologne male": "oinkologne",
    "oinkologne-male": "oinkologne",
    "oinkologne (male)": "oinkologne",
    "oinkologne ♂": "oinkologne",
    # Regulation M-D multi-form & hyphenated species
    "tatsugiri curly": "tatsugiri",
    "tatsugiri-curly": "tatsugiri",
    "curly tatsugiri": "tatsugiri",
    "tatsugiri droopy": "tatsugiri-droopy",
    "tatsugiri-droopy": "tatsugiri-droopy",
    "droopy tatsugiri": "tatsugiri-droopy",
    "tatsugiri stretchy": "tatsugiri-stretchy",
    "tatsugiri-stretchy": "tatsugiri-stretchy",
    "stretchy tatsugiri": "tatsugiri-stretchy",
    "mega tatsugiri": "tatsugiri-curly-mega",
    "mega tatsugiri curly": "tatsugiri-curly-mega",
    "mega tatsugiri droopy": "tatsugiri-droopy-mega",
    "mega tatsugiri stretchy": "tatsugiri-stretchy-mega",
    "ash greninja": "greninja-bond",
    "ash-greninja": "greninja-bond",
    "greninja bond": "greninja-bond",
    "greninja-bond": "greninja-bond",
    "greninja battle bond": "greninja-bond",
    "porygon z": "porygon-z",
    "porygon-z": "porygon-z",
    "porygonz": "porygon-z",
}


# PokeAPI species whose own name contains a hyphen. Showdown strips those hyphens
# ("chien-pao" -> "chienpao"), so they must not be read as species + form. Everything
# else containing a hyphen is a form, and Showdown keeps that separator.
# Note the pairs this distinguishes: "nidoran-f" is a species, "indeedee-f" is a form.
_HYPHENATED_SPECIES: frozenset[str] = frozenset({
    "nidoran-f", "nidoran-m", "mr-mime", "mime-jr", "mr-rime", "ho-oh", "porygon-z",
    "type-null", "jangmo-o", "hakamo-o", "kommo-o",
    "tapu-koko", "tapu-lele", "tapu-bulu", "tapu-fini",
    "wo-chien", "chien-pao", "ting-lu", "chi-yu",
    "great-tusk", "scream-tail", "brute-bonnet", "flutter-mane", "slither-wing",
    "sandy-shocks", "iron-treads", "iron-bundle", "iron-hands", "iron-jugulis",
    "iron-moth", "iron-thorns", "iron-valiant", "roaring-moon", "walking-wake",
    "iron-leaves", "gouging-fire", "raging-bolt", "iron-boulder", "iron-crown",
})

# Forms whose Showdown slug is not derivable from the PokeAPI identifier.
_SPRITE_SLUG_OVERRIDES: dict[str, str] = {
    # PokeAPI calls the Combat Breed simply "tauros-paldea"; Showdown names it in full.
    "tauros-paldea": "tauros-paldeacombat",
    # Single Strike Urshifu shares the base Urshifu sprite.
    "urshifu-single-strike": "urshifu",
}

_FALLBACK_SPRITE_URL = (
    "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/items/poke-ball.png"
)
_SHOWDOWN_SPRITE_BASE = "https://play.pokemonshowdown.com/sprites/gen5"
# ``gen5`` icons are hand-drawn and lag behind newly added forms — a Pokémon Champions
# Mega too new to have one yet usually already has a static render here (auto-generated
# per dex entry). ``services.sprite_cache_service`` tries this as a background fallback
# whenever the primary URL 404s, rather than this module hard-coding which ids need it.
SHOWDOWN_ANI_SPRITE_BASE = "https://play.pokemonshowdown.com/sprites/ani"


@lru_cache(maxsize=4096)
def get_showdown_sprite_slug(pokemon_name_or_id: str) -> str:
    """Converts a species/form identifier into a Showdown sprite slug.

    Showdown names sprite files ``<species><-form>``, where each part has every
    non-alphanumeric character removed but the separator between species and form is
    kept: ``lycanroc-dusk``, ``tauros-paldeaaqua``, ``charizard-megax``. PokeAPI uses
    hyphens for both purposes, so the split is taken at the first hyphen unless the
    whole identifier is a species that legitimately contains one.
    """
    cid = format_api_name(pokemon_name_or_id)
    if not cid:
        return ""

    if cid in _SPRITE_SLUG_OVERRIDES:
        return _SPRITE_SLUG_OVERRIDES[cid]

    if cid in _HYPHENATED_SPECIES or "-" not in cid:
        return cid.replace("-", "")

    species, form = cid.split("-", 1)
    return f"{species}-{form.replace('-', '')}"


@lru_cache(maxsize=4096)
def get_pokemon_sprite_url(pokemon_name_or_id: str) -> str:
    """Returns a robust high-reliability sprite URL for any species or form identifier."""
    if not pokemon_name_or_id:
        return _FALLBACK_SPRITE_URL

    slug = get_showdown_sprite_slug(pokemon_name_or_id)
    if not slug:
        return _FALLBACK_SPRITE_URL

    return f"{_SHOWDOWN_SPRITE_BASE}/{slug}.png"


@lru_cache(maxsize=4096)
def get_showdown_ani_sprite_url(pokemon_name_or_id: str) -> str | None:
    """The ``ani`` directory's static render for a species/form, or ``None`` when the id
    doesn't resolve to a slug at all. A background-download fallback, not the primary URL:
    see ``SHOWDOWN_ANI_SPRITE_BASE``."""
    slug = get_showdown_sprite_slug(pokemon_name_or_id)
    return f"{SHOWDOWN_ANI_SPRITE_BASE}/{slug}.gif" if slug else None


@lru_cache(maxsize=4096)
def format_api_name(pokemon_name: str) -> str:
    """
    Translates human-readable names into PokéAPI's internal URL format.
    Example: "Mega Raichu X" -> "raichu-mega-x"
    """
    cleaned = pokemon_name.strip().lower()
    if not cleaned:
        return ""

    # Clean gender symbols and parentheses before matching
    cleaned = cleaned.replace("♀", " female").replace("♂", " male")
    cleaned = cleaned.replace("(", " ").replace(")", " ")
    cleaned = " ".join(cleaned.split())

    if cleaned in _SPECIES_ALIAS_MAP:
        return _SPECIES_ALIAS_MAP[cleaned]

    hyphenated = cleaned.replace(" ", "-")
    if hyphenated in _SPECIES_ALIAS_MAP:
        return _SPECIES_ALIAS_MAP[hyphenated]

    # Pattern match for gender suffixes for known gender-differentiated species
    _gender_species = ("indeedee", "basculegion", "meowstic", "oinkologne")
    for base in _gender_species:
        if cleaned.startswith(base):
            suffix = cleaned[len(base):].strip(" -_")
            if suffix in ("f", "female"):
                return f"{base}-f"
            if suffix in ("m", "male", ""):
                return base

    words = cleaned.split()
    if not words:
        return ""

    if words[0] == "mega":
        if len(words) == 3 and words[2] in ["x", "y", "z"]:
            return f"{words[1]}-mega-{words[2]}"
        if len(words) == 2:
            return f"{words[1]}-mega"

    regional_map = {
        "alolan": "alola",
        "galarian": "galar",
        "hisuian": "hisui",
        "paldean": "paldea",
    }
    if words[0] in regional_map and len(words) > 1:
        return f"{words[1]}-{regional_map[words[0]]}"

    return "-".join(words)


_CHAMPIONS_REG_RE = re.compile(
    r"(?:\b(?:REG(?:ULATION)?(?:\s+SET)?|CHAMPIONS|VGC)[\s.-]*)M-?([A-Za-z])\b|\bM-([A-Za-z])\b|\bM([B-Db-d])\b",
    re.IGNORECASE,
)
_SV_REG_RE = re.compile(r"\bREG(?:ULATION)?[\s.]*(?:SET\s+)?([A-Ha-h])\b", re.IGNORECASE)

# Species newly introduced / legal in Champions Regulation M-C
REGULATION_MC_SPECIES: frozenset[str] = frozenset({
    "arboliva", "baxcalibur", "cinderace", "farfetchd", "gogoat",
    "golisopod", "grapploct", "indeedee", "inteleon", "mabosstiff",
    "mr-mime", "pawmot", "perrserker", "persian", "pincurchin",
    "rillaboom", "salamence", "sirfetchd", "squawkabilly", "swalot",
    "thievul", "toxtricity", "toxtricity-low-key", "wigglytuff",
})

# Species newly introduced / legal in Champions Regulation M-D (v1.3.0, Dec 2026)
REGULATION_MD_SPECIES: frozenset[str] = frozenset({
    "cobalion", "cryogonal", "dondozo", "flamigo", "flygon",
    "grafaiai", "greninja-bond", "grumpig", "heatran", "kecleon",
    "latias", "latios", "porygon", "porygon2", "porygon-z",
    "regice", "regidrago", "regieleki", "regigigas", "regirock",
    "registeel", "seviper", "shroodle", "spoink", "tatsugiri",
    "tatsugiri-curly", "tatsugiri-droopy", "tatsugiri-stretchy",
    "terrakion", "trapinch", "vibrava", "virizion", "zangoose",
})

CHAMPIONS_REGULATION_RANK: dict[str, int] = {
    "Regulation M-A": 1,
    "Regulation M-B": 2,
    "Regulation M-C": 3,
    "Regulation M-D": 4,
}


def infer_roster_regulation(
    stored_format: str | None,
    tournament_name: str | None,
    species_ids: Iterable[str],
) -> str | None:
    """Promote an unspecified or older Champions regulation when rosters carry newer species.

    Never overrides an explicit regulation in ``tournament_name``, and never demotes a newer
    stored regulation (e.g. an M-D tournament whose rosters carry M-C staples like Rillaboom).
    """
    if tournament_name and _CHAMPIONS_REG_RE.search(tournament_name):
        return None
    normalized: set[str] = set()
    for raw in species_ids:
        if not raw:
            continue
        clean = raw.strip().lower()
        normalized.add(clean)
        normalized.add(base_canonical_id(clean))
    if normalized & REGULATION_MD_SPECIES:
        inferred = "Regulation M-D"
    elif normalized & REGULATION_MC_SPECIES:
        inferred = "Regulation M-C"
    else:
        return None
    stored_rank = CHAMPIONS_REGULATION_RANK.get((stored_format or "").strip(), 0)
    if CHAMPIONS_REGULATION_RANK[inferred] > stored_rank:
        return inferred
    return None


def normalize_format_regulation(raw_format: str, tournament_name: str | None = None) -> str:
    """Normalises diverse raw format labels into standard UI regulation names.

    If tournament_name is provided, checks it first for explicit regulation mentions
    (e.g., 'Reg M-C', '[M-C]', 'REG MC', 'Champions-MC'), which take precedence over
    stale or defaulted platform format codes.
    """
    # 1. Check tournament name first for Champions M-X regulation
    if tournament_name:
        m = _CHAMPIONS_REG_RE.search(tournament_name)
        if m:
            letter = next(g for g in m.groups() if g).upper()
            return f"Regulation M-{letter}"

    # 2. Check raw_format for Champions M-X regulation
    if raw_format:
        m = _CHAMPIONS_REG_RE.search(raw_format)
        if m:
            letter = next(g for g in m.groups() if g).upper()
            return f"Regulation M-{letter}"

    # 3. Check tournament name for standard VGC Reg A-H
    if tournament_name:
        m = _SV_REG_RE.search(tournament_name)
        if m:
            return f"Regulation {m.group(1).upper()}"

    # 4. Check raw_format for standard VGC Reg A-H
    if raw_format:
        m = _SV_REG_RE.search(raw_format)
        if m:
            return f"Regulation {m.group(1).upper()}"
        fmt = raw_format.strip()
        fmt_upper = fmt.upper()
        for letter in ["H", "G", "F", "E", "D", "C", "B", "A"]:
            if (
                f"REGULATION {letter}" in fmt_upper
                or f"REGULATION SET {letter}" in fmt_upper
                or f"REG {letter}" in fmt_upper
                or f"REG{letter}" in fmt_upper
                or fmt_upper.endswith(f"REG{letter}")
            ):
                return f"Regulation {letter}"
        return fmt

    return "Champions Season 1"


_SINGLES_TOURNAMENT_RE = re.compile(
    r"\b(singles|single\s+battle|1v1|3v3|6v6|bss)\b"
    r"|\bsingle\b(?![-\s]*elim)",
    re.IGNORECASE,
)


def classify_battle_format(tournament_name: str | None, raw_format: str | None = None) -> str:
    """Classifies whether a tournament is 'singles' or 'doubles'.

    Official Play! Pokémon VGC and standard community events are Doubles.
    Only events explicitly indicating Singles/3v3/6v6/1v1/BSS are classified as 'singles'.
    """
    if tournament_name and _SINGLES_TOURNAMENT_RE.search(tournament_name):
        return "singles"
    if raw_format and _SINGLES_TOURNAMENT_RE.search(raw_format):
        return "singles"
    return "doubles"


_MEGA_SUFFIX_RE = re.compile(r"-mega(-[xyz])?$")
_BATTLE_ONLY_SUFFIXES = ("-gmax", "-primal", "-eternamax")
_DEFAULT_FORM_MEGA_STEMS: dict[str, str] = {
    "tatsugiri-curly": "tatsugiri",
    "meowstic-m": "meowstic",
}


@lru_cache(maxsize=4096)
def base_canonical_id(canonical_id: str | None) -> str:
    """Strip Mega and similar battle-only form suffixes: "charizard-mega-y" -> "charizard".

    Regional and other persistent forms ("rotom-wash", "urshifu-rapid-strike") are kept:
    they are different Pokémon to own, whereas a Mega is the base species plus a stone.
    """
    cid = (canonical_id or "").lower().strip()
    was_mega = bool(_MEGA_SUFFIX_RE.search(cid))
    cid = _MEGA_SUFFIX_RE.sub("", cid)
    for suffix in _BATTLE_ONLY_SUFFIXES:
        if cid.endswith(suffix):
            cid = cid[: -len(suffix)]
    if was_mega and cid in _DEFAULT_FORM_MEGA_STEMS:
        return _DEFAULT_FORM_MEGA_STEMS[cid]
    return cid


_REDACTED_ROSTER_VALUES: frozenset[str] = frozenset({
    "x", "xx", "xxx", "redacted", "none", "no", "no item", "no ability", "no move",
    "na", "n/a", "null", "unknown", "?", "-", "--", "tbd",
})


def clean_roster_field(raw: str | None) -> str | None:
    """Strip redacted/placeholder values ('x', 'No Item', 'REDACTED', 1–2 char junk) from tournament decklists."""
    if not raw:
        return None
    cleaned = str(raw).strip()
    if len(cleaned) <= 2 or cleaned.lower() in _REDACTED_ROSTER_VALUES:
        return None
    return cleaned


def stone_matches_species(target_species: str | None, holder_species: str | None) -> bool:
    """True when a Mega Stone targeting ``target_species`` may be held by ``holder_species``.

    Multi-form species share a base species name on the stone (e.g. Tatsugirinite targets
    ``tatsugiri`` and works on ``tatsugiri-droopy`` and ``tatsugiri-stretchy``; Meowsticite
    works on ``meowstic-f``), while distinct hyphenated species (``porygon-z`` vs ``porygon``)
    do not match.
    """
    target = (target_species or "").strip().lower()
    holder = (holder_species or "").strip().lower()
    if not target or not holder:
        return False
    if holder == target:
        return True
    holder_base = base_canonical_id(holder)
    if holder_base == target:
        return True
    if holder_base not in _HYPHENATED_SPECIES and "-" in holder_base:
        if holder_base.split("-", 1)[0] == target:
            return True
    return False


# Showdown canonical slug -> PokéAPI variety slug for endpoints that differ
SHOWDOWN_TO_POKEAPI_SLUG: dict[str, str] = {
    "indeedee-f": "indeedee-female",
    "basculegion-f": "basculegion-female",
    "meowstic-f": "meowstic-female",
    "oinkologne-f": "oinkologne-female",
    "maushold-four": "maushold-family-of-four",
    "tauros-paldea-combat": "tauros-paldea-combat-breed",
    "tauros-paldea-blaze": "tauros-paldea-blaze-breed",
    "tauros-paldea-aqua": "tauros-paldea-aqua-breed",
}


def expand_canonical_aliases(species_ids: Iterable[str]) -> set[str]:
    """Expands canonical IDs to include both Showdown IDs and PokéAPI variety slugs."""
    from .species import CANONICAL_ALIASES

    expanded: set[str] = set()
    for s in species_ids:
        if not s:
            continue
        clean = s.strip().lower()
        expanded.add(clean)
        base = base_canonical_id(clean)
        expanded.add(base)
        alias = CANONICAL_ALIASES.get(clean)
        if alias:
            expanded.add(alias)
            expanded.add(base_canonical_id(alias))
        poke = SHOWDOWN_TO_POKEAPI_SLUG.get(clean)
        if poke:
            expanded.add(poke)
            expanded.add(base_canonical_id(poke))
    return expanded
