"""Item mechanics for the damage engine, mirroring the calculator's ``items.ts`` restricted to
Pokémon Champions' item pool. Names are the calculator's ("Never-Melt Ice", "King's Rock").
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from importlib import resources

_NON_ALNUM = re.compile(r"[^a-z0-9]")


def _key(name: str | None) -> str:
    return _NON_ALNUM.sub("", (name or "").lower())


# Type-boosting held items (×1.2 base power on moves of the type).
ITEM_BOOST_TYPE: dict[str, str] = {
    "Dragon Fang": "Dragon", "Black Glasses": "Dark", "Soft Sand": "Ground", "Black Belt": "Fighting", "Charcoal": "Fire",
    "Never-Melt Ice": "Ice", "Silver Powder": "Bug", "Metal Coat": "Steel", "Miracle Seed": "Grass", "Twisted Spoon": "Psychic",
    "Fairy Feather": "Fairy", "Sharp Beak": "Flying", "Mystic Water": "Water", "Spell Tag": "Ghost", "Hard Stone": "Rock",
    "Poison Barb": "Poison", "Magnet": "Electric", "Silk Scarf": "Normal",
}

# Damage-halving berries (super-effective hits, or any Normal hit for Chilan).
BERRY_RESIST_TYPE: dict[str, str] = {
    "Chilan Berry": "Normal", "Occa Berry": "Fire", "Passho Berry": "Water", "Wacan Berry": "Electric", "Rindo Berry": "Grass",
    "Yache Berry": "Ice", "Chople Berry": "Fighting", "Kebia Berry": "Poison", "Shuca Berry": "Ground", "Coba Berry": "Flying",
    "Payapa Berry": "Psychic", "Tanga Berry": "Bug", "Charti Berry": "Rock", "Kasib Berry": "Ghost", "Haban Berry": "Dragon",
    "Colbur Berry": "Dark", "Babiri Berry": "Steel", "Roseli Berry": "Fairy",
}

SEED_BOOSTED_STAT: dict[str, str] = {
    "Electric Seed": "def",
    "Grassy Seed": "def",
    "Misty Seed": "spd",
    "Psychic Seed": "spd",
}

# Fling base power for the items Champions has (``getFlingPower`` for gen 9 rules).
_FLING: dict[str, int] = {
    "Big Nugget": 130, "Iron Ball": 130,
    "Hard Stone": 100, "Room Service": 100,
    "Deep Sea Tooth": 90, "Thick Club": 90,
    "Assault Vest": 80, "Blunder Policy": 80, "Heavy-Duty Boots": 80, "Quick Claw": 80, "Razor Claw": 80, "Weakness Policy": 80,
    "Dragon Fang": 70, "Poison Barb": 70, "Power Anklet": 70, "Power Band": 70, "Power Belt": 70, "Power Bracer": 70, "Power Lens": 70, "Power Weight": 70,
    "Adamant Orb": 60, "Damp Rock": 60, "Heat Rock": 60, "Leek": 60, "Lustrous Orb": 60, "Macho Brace": 60, "Rocky Helmet": 60, "Stick": 60,
    "Terrain Extender": 60, "Utility Umbrella": 60,
    "Dubious Disc": 50, "Eject Pack": 50, "Sharp Beak": 50,
    "Eviolite": 40, "Icy Rock": 40, "Lucky Punch": 40,
    "Absorb Bulb": 30, "Berry Juice": 30, "Black Belt": 30, "Black Glasses": 30, "Black Sludge": 30, "Bottle Cap": 30, "Cell Battery": 30,
    "Charcoal": 30, "Deep Sea Scale": 30, "Dragon Scale": 30, "Eject Button": 30, "Flame Orb": 30, "Gold Bottle Cap": 30, "King's Rock": 30,
    "Life Orb": 30, "Light Ball": 30, "Light Clay": 30, "Luminous Moss": 30, "Magnet": 30, "Metal Coat": 30, "Miracle Seed": 30,
    "Mystic Water": 30, "Never-Melt Ice": 30, "Prism Scale": 30, "Razor Fang": 30, "Scope Lens": 30, "Snowball": 30, "Soul Dew": 30,
    "Spell Tag": 30, "Throat Spray": 30, "Toxic Orb": 30, "Twisted Spoon": 30, "Up-Grade": 30,
    "Pretty Feather": 20,
    "Air Balloon": 10, "Choice Band": 10, "Choice Scarf": 10, "Choice Specs": 10, "Destiny Knot": 10, "Electric Seed": 10, "Expert Belt": 10,
    "Focus Band": 10, "Focus Sash": 10, "Full Incense": 10, "Grassy Seed": 10, "Lagging Tail": 10, "Lax Incense": 10, "Leftovers": 10,
    "Mental Herb": 10, "Metal Powder": 10, "Misty Seed": 10, "Muscle Band": 10, "Odd Incense": 10, "Power Herb": 10, "Psychic Seed": 10,
    "Quick Powder": 10, "Reaper Cloth": 10, "Red Card": 10, "Ring Target": 10, "Rock Incense": 10, "Rose Incense": 10, "Sea Incense": 10,
    "Shed Shell": 10, "Silk Scarf": 10, "Silver Powder": 10, "Smooth Rock": 10, "Soft Sand": 10, "Soothe Bell": 10, "Wave Incense": 10,
    "White Herb": 10, "Wide Lens": 10, "Wise Glasses": 10, "Zoom Lens": 10,
}

# Items whose speed drop Klutz does not disable (only Iron Ball exists in Champions).
EV_ITEMS: tuple[str, ...] = ("Macho Brace", "Power Anklet", "Power Band", "Power Belt", "Power Bracer", "Power Lens", "Power Weight")


def item_boost_type(item: str | None) -> str | None:
    return ITEM_BOOST_TYPE.get(item or "")


def berry_resist_type(item: str | None) -> str | None:
    return BERRY_RESIST_TYPE.get(item or "")


def fling_power(item: str | None) -> int:
    if not item:
        return 0
    if item in _FLING:
        return _FLING[item]
    if "Plate" in item:
        return 90
    if "Berry" in item:
        return 10
    return 0


@lru_cache(maxsize=1)
def _reference_data() -> dict:
    """The calculator's Champions item/ability/mega-stone tables, dumped by the fixture generator."""
    try:
        text = resources.files("pokemon_champions_planning_tool.domain.damage").joinpath("reference_data.json").read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        return {"items": [], "abilities": [], "mega_stones": {}}
    return json.loads(text)


@lru_cache(maxsize=1)
def champions_items() -> frozenset[str]:
    return frozenset(i["name"] for i in _reference_data().get("items", []))


@lru_cache(maxsize=1)
def mega_stones() -> dict[str, dict[str, str]]:
    """Stone → {base species name: mega name}; used for Knock Off's resistance check."""
    return {k: dict(v) for k, v in _reference_data().get("mega_stones", {}).items()}


@lru_cache(maxsize=1)
def _item_index() -> dict[str, str]:
    index = {_key(n): n for n in champions_items()}
    for n in list(ITEM_BOOST_TYPE) + list(BERRY_RESIST_TYPE) + list(_FLING):
        index.setdefault(_key(n), n)
    return index


def canonical_item_name(raw: str | None) -> str | None:
    """Map "life-orb", "Life orb", "lifeorb" or a PokéAPI display name to the calculator's
    spelling. Unknown names are returned unchanged (an item with no effect)."""
    if not raw:
        return None
    return _item_index().get(_key(raw), raw.strip())


def resists_knock_off(item: str | None, holder_name: str) -> bool:
    """A Mega Stone matching its holder (or an already-Mega holder) is not knocked off."""
    stone = mega_stones().get(item or "")
    if not stone:
        return False
    return holder_name in stone or holder_name in stone.values()
