"""Hybrid item provider — combines Showdown legality with PokéAPI metadata.

This is the single entry point that services use to get item data. It:
  1. Fetches Champions-legal slugs and Mega Stone mappings from Showdown (1 HTTP call, cached).
  2. Fetches base item display data (name, sprite, short_effect, category) from PokéAPI.
  3. Merges them into ItemRecord instances ready for SQLite persistence.

Services NEVER import ShowdownItemAdapter or the PokéAPI client directly.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
import re

import requests

from ...config import POKEAPI_BASE_URL, HTTP_HEADERS, POKEAPI_TIMEOUT_SECONDS
from ...domain.item_sprites import sheet_url
from ..database.models import ItemRecord
from ..showdown.showdown_adapter import ShowdownItemAdapter

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Known stat modifier map — applied at sync time, zero extra network calls
# ---------------------------------------------------------------------------
_STAT_MODIFIER_MAP: dict[str, dict[str, float]] = {
    "choicescarf":  {"speed": 1.5},
    "choiceband":   {"attack": 1.5},
    "choicespecs":  {"special_attack": 1.5},
    "lifeorb":      {"attack": 1.3, "special_attack": 1.3},
    "ironball":     {"speed": 0.5},
    "assaultvest":  {"special_defense": 1.5},
}

# Normalise Showdown compact slug to PokéAPI hyphenated slug
# (e.g. "choicescarf" -> "choice-scarf", "charizarditex" -> "charizardite-x")
# Most can be derived by inserting hyphens before uppercase transitions, but
# Showdown slugs are already lowercase-concatenated, so we maintain a small
# explicit map for the irregular ones we know about.
_SHOWDOWN_TO_POKEAPI_SLUG: dict[str, str] = {
    "choicescarf": "choice-scarf", "choiceband": "choice-band", "choicespecs": "choice-specs",
    "lifeorb": "life-orb", "ironball": "iron-ball", "zoomlens": "zoom-lens", "assaultvest": "assault-vest",
    "heavydutyboots": "heavy-duty-boots", "rockyhelmet": "rocky-helmet", "expertbelt": "expert-belt",
    "airballoon": "air-balloon", "safetygoggles": "safety-goggles", "weaknesspolicy": "weakness-policy",
    "loadeddice": "loaded-dice", "covertcloak": "covert-cloak", "clearamulet": "clear-amulet",
    "abilityshield": "ability-shield", "boosterenergy": "booster-energy", "focussash": "focus-sash",
    "blacksludge": "black-sludge", "damprock": "damp-rock", "heatrock": "heat-rock", "smoothrock": "smooth-rock",
    "icyrock": "icy-rock", "lightclay": "light-clay", "terrainextender": "terrain-extender",
    "electricseed": "electric-seed", "grassyseed": "grassy-seed", "mistyseed": "misty-seed", "psychicseed": "psychic-seed",
    "protectivepads": "protective-pads", "punchingglove": "punching-glove", "utilityumbrella": "utility-umbrella",
    "throatspray": "throat-spray", "redcard": "red-card", "ejectbutton": "eject-button", "ejectpack": "eject-pack",
    "blunderpolicy": "blunder-policy", "roomservice": "room-service", "mirrorherb": "mirror-herb",
    "powerherb": "power-herb", "whiteherb": "white-herb", "mentalherb": "mental-herb", "focusband": "focus-band",
    "widelens": "wide-lens", "scopelens": "scope-lens", "muscleband": "muscle-band", "wiseglasses": "wise-glasses",
    "bindingband": "binding-band", "gripclaw": "grip-claw", "stickybarb": "sticky-barb", "destinyknot": "destiny-knot",
    "flameorb": "flame-orb", "toxicorb": "toxic-orb", "ringtarget": "ring-target", "blackbelt": "black-belt",
    "blackglasses": "black-glasses", "charcoal": "charcoal", "dragonfang": "dragon-fang", "hardstone": "hard-stone",
    "magnet": "magnet", "miracleseed": "miracle-seed", "mysticwater": "mystic-water", "nevermeltice": "never-melt-ice",
    "poisonbarb": "poison-barb", "spelltag": "spell-tag", "twistedspoon": "twisted-spoon", "sharpbeak": "sharp-beak",
    "softsand": "soft-sand", "silverpowder": "silver-powder", "silkscarf": "silk-scarf",
    "bigroot": "big-root", "brightpowder": "bright-powder", "fairyfeather": "fairy-feather",
    "kingsrock": "kings-rock", "lightball": "light-ball", "metalcoat": "metal-coat",
    "quickclaw": "quick-claw", "shedshell": "shed-shell", "shellbell": "shell-bell",
    "adrenalineorb": "adrenaline-orb", "normalgem": "normal-gem",
}


def _showdown_slug_to_pokeapi(slug: str) -> str:
    """Converts a Showdown compact slug to a PokéAPI hyphenated slug.

    Uses explicit mapping for multi-word items, otherwise applies target regexes
    for Berries (aspearberry -> aspear-berry), Mega Stones (charizarditex -> charizardite-x),
    and Z-Crystals (absoliniumz -> absolinium-z).
    """
    if slug in _SHOWDOWN_TO_POKEAPI_SLUG:
        return _SHOWDOWN_TO_POKEAPI_SLUG[slug]

    # 1. Berries: aspearberry -> aspear-berry
    converted = re.sub(r"([a-z])(berry)$", r"\1-\2", slug)
    # 2. Mega Stones X/Y/Z: charizarditex -> charizardite-x, absolitez -> absolite-z
    converted = re.sub(r"(ite)([xyz])$", r"\1-\2", converted)
    # 3. Z-Crystals: absoliniumz -> absolinium-z
    converted = re.sub(r"([a-z]+ium)(z)$", r"\1-\2", converted)
    return converted


def _fetch_pokeapi_item_detail(pokeapi_slug: str) -> dict | None:
    """Fetches a single item's display metadata from PokéAPI. Returns None on error."""
    try:
        url = f"{POKEAPI_BASE_URL}/item/{pokeapi_slug}"
        res = requests.get(url, headers=HTTP_HEADERS, timeout=POKEAPI_TIMEOUT_SECONDS)
        if res.status_code == 404:
            return None
        res.raise_for_status()
        return res.json()
    except requests.exceptions.RequestException as e:
        log.warning(f"PokéAPI: Could not fetch item '{pokeapi_slug}': {e}")
        return None


def _build_item_record(
    showdown_slug: str,
    is_champions_legal: bool,
    mega_mappings: dict[str, dict[str, str]],
    pokeapi_data: dict | None,
    spritenum: int | None = None,
) -> ItemRecord:
    """Assembles an ItemRecord from Showdown legality + optional PokéAPI metadata."""
    pokeapi_slug = _showdown_slug_to_pokeapi(showdown_slug)

    display_name = pokeapi_slug.replace("-", " ").title()
    category = "other"
    sprite_url = None
    short_effect = ""

    if pokeapi_data:
        # Best English name
        for name_entry in pokeapi_data.get("names", []):
            if name_entry.get("language", {}).get("name") == "en":
                display_name = name_entry["name"]
                break
        category = pokeapi_data.get("category", {}).get("name", "other")
        sprite_url = pokeapi_data.get("sprites", {}).get("default")
        # Best English short effect
        for effect_entry in pokeapi_data.get("effect_entries", []):
            if effect_entry.get("language", {}).get("name") == "en":
                short_effect = effect_entry.get("short_effect", "")
                break

    # No PokéAPI art (Champions-only Mega Stones, Fairy Feather…): Showdown's item sheet cell.
    if not sprite_url and spritenum is not None:
        sprite_url = sheet_url(spritenum)

    # Mega Stone links from Showdown data
    mega_info = mega_mappings.get(showdown_slug)
    target_species = mega_info["species"] if mega_info else None
    target_form = mega_info["form"] if mega_info else None

    # Stat modifiers from local map
    stat_modifiers = _STAT_MODIFIER_MAP.get(showdown_slug, {})

    return ItemRecord(
        canonical_id=pokeapi_slug,
        display_name=display_name,
        category=category,
        is_champions_legal=is_champions_legal,
        sprite_url=sprite_url,
        short_effect=short_effect,
        target_species=target_species,
        target_form=target_form,
        stat_modifiers=stat_modifiers,
    )


class HybridItemProvider:
    """Merges Showdown legality data with PokéAPI display metadata.

    Intended to be instantiated once and reused across the sync service.
    """

    def __init__(self, showdown_adapter: ShowdownItemAdapter | None = None):
        self._showdown = showdown_adapter or ShowdownItemAdapter()

    def fetch_item_records(
        self,
        existing_pokeapi_slugs: set[str],
        skip_pokeapi: bool = False,
    ) -> list[ItemRecord]:
        """Fetches and merges item records from both sources.

        Args:
            existing_pokeapi_slugs: PokéAPI slugs already in the local DB.
                Only items NOT in this set trigger a PokéAPI detail fetch.
            skip_pokeapi: If True, builds records from Showdown data only
                (no network calls to PokéAPI). Useful for fast staleness checks.

        Returns:
            List of ItemRecord instances ready for upsert into SQLite.
        """
        legal_slugs = self._showdown.fetch_champions_legal_item_slugs()
        mega_mappings = self._showdown.fetch_mega_stone_mappings()
        spritenums = self.item_spritenums()

        # Collect all items Showdown knows about (legal + mega stones that
        # were overridden to null = legal, even if base was Past)
        all_showdown_slugs = legal_slugs | set(mega_mappings.keys())

        # Collect slugs needing PokéAPI detail fetch
        pokeapi_cache: dict[str, dict | None] = {}
        if not skip_pokeapi:
            slugs_to_fetch = [
                _showdown_slug_to_pokeapi(s)
                for s in all_showdown_slugs
                if _showdown_slug_to_pokeapi(s) not in existing_pokeapi_slugs
            ]
            if slugs_to_fetch:
                with ThreadPoolExecutor(max_workers=10) as executor:
                    future_to_slug = {
                        executor.submit(_fetch_pokeapi_item_detail, slug): slug
                        for slug in slugs_to_fetch
                    }
                    for future in as_completed(future_to_slug):
                        slug = future_to_slug[future]
                        try:
                            pokeapi_cache[slug] = future.result()
                        except Exception:
                            pokeapi_cache[slug] = None

        records: list[ItemRecord] = []
        for showdown_slug in sorted(all_showdown_slugs):
            is_legal = showdown_slug in legal_slugs
            pokeapi_slug = _showdown_slug_to_pokeapi(showdown_slug)
            pokeapi_data = pokeapi_cache.get(pokeapi_slug)

            records.append(
                _build_item_record(showdown_slug, is_legal, mega_mappings, pokeapi_data, spritenums.get(showdown_slug))
            )

        return records

    def item_spritenums(self) -> dict[str, int]:
        """{showdown_slug: sheet cell}, or {} when the adapter cannot tell (offline)."""
        fetch = getattr(self._showdown, "fetch_item_spritenums", None)
        return fetch() if fetch is not None else {}

    def get_champions_legal_count(self) -> int:
        """Returns the current count of Champions-legal slugs from Showdown (0 = offline)."""
        return len(self._showdown.fetch_champions_legal_item_slugs())

    def clear_cache(self) -> None:
        """Evicts all Showdown in-memory caches for manual refresh."""
        self._showdown.clear_cache()


from .pokepast_provider import PokepastProvider, PokepastNetworkError
from .limitless_provider import (
    LimitlessProvider,
    LimitlessNetworkError,
    LimitlessParseError,
    LimitlessStanding,
    LimitlessTeamMember,
    LimitlessTournament,
)
from .vrpaste_provider import VRPasteProvider, VRPasteNetworkError, VRPasteResult, VRPasteTeamMember
from .victory_road_provider import (
    VictoryRoadProvider,
    VictoryRoadNetworkError,
    VictoryRoadParseError,
    VREventResult,
    VRCalendarEvent,
    parse_season_calendar,
    VRStandingRef,
)

__all__ = [
    "HybridItemProvider",
    "PokepastProvider",
    "PokepastNetworkError",
    "LimitlessProvider",
    "LimitlessNetworkError",
    "LimitlessParseError",
    "LimitlessStanding",
    "LimitlessTeamMember",
    "LimitlessTournament",
    "VRPasteProvider",
    "VRPasteNetworkError",
    "VRPasteResult",
    "VRPasteTeamMember",
    "VictoryRoadProvider",
    "VictoryRoadNetworkError",
    "VictoryRoadParseError",
    "VREventResult",
    "VRCalendarEvent",
    "parse_season_calendar",
    "VRStandingRef",
]



