"""Regulation M-D support: defaults, roster inference, multi-form Megas, items, and calculator."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import MagicMock, patch

from sqlmodel import Session, SQLModel, create_engine

from pokemon_champions_planning_tool.config import LIMITLESS_CHAMPIONS_FORMATS
from pokemon_champions_planning_tool.domain.entities.box_entry import BoxEntry
from pokemon_champions_planning_tool.domain.entities.item import Item
from pokemon_champions_planning_tool.domain.entities.pokemon import Pokemon
from pokemon_champions_planning_tool.domain.entities.pokemon_stats import PokemonStats
from pokemon_champions_planning_tool.domain.formats import (
    BUILTIN_FORMATS,
    CHAMPIONS_REGULATIONS,
    DEFAULT_REGULATION,
    format_for_regulation,
)
from pokemon_champions_planning_tool.domain.moves import MoveInfo, MoveMechanics
from pokemon_champions_planning_tool.domain.pokemon_identity import (
    REGULATION_MD_SPECIES,
    base_canonical_id,
    clean_roster_field,
    format_api_name,
    format_display_name,
    get_showdown_sprite_slug,
    infer_roster_regulation,
    normalize_format_regulation,
    stone_matches_species,
)
from pokemon_champions_planning_tool.domain.stat_calc import normalize_nature
from pokemon_champions_planning_tool.infrastructure.database.database import (
    _remediate_redacted_roster_fields,
    _remediate_tournament_regulations,
)
from pokemon_champions_planning_tool.infrastructure.database.models import (
    ItemRecord,
    MegaEvolutionRecord,
    TournamentRecord,
    TournamentTeamMemberRecord,
    TournamentTeamRecord,
)
from pokemon_champions_planning_tool.infrastructure.database.repositories import TournamentRepository
from pokemon_champions_planning_tool.infrastructure.providers import _showdown_slug_to_pokeapi
from pokemon_champions_planning_tool.infrastructure.providers.limitless_provider import (
    LimitlessProvider,
    LimitlessStanding,
    LimitlessTeamMember,
    LimitlessTournament,
)
from pokemon_champions_planning_tool.infrastructure.providers.showdown_species_provider import (
    build_species_catalog,
    parse_formats_data_ts,
)
from pokemon_champions_planning_tool.infrastructure.showdown import (
    clear_showdown_cache,
    get_mega_stone_mappings,
)
from pokemon_champions_planning_tool.services.item_effect_service import validate_item_assignment
from pokemon_champions_planning_tool.services.tournament_sync_service import sync_tournaments
from pokemon_champions_planning_tool.ui.catalogs import Catalogs
from pokemon_champions_planning_tool.ui.views.box.store import BoxStore
from pokemon_champions_planning_tool.ui.views.calc.store import CalcStore
from pokemon_champions_planning_tool.ui.views.team.store import TeamStore
from pokemon_champions_planning_tool.ui.views.team.summary import SlotModel


class TestRegulationMDDefaults(unittest.TestCase):
    def test_format_and_limitless_defaults_include_regulation_md(self):
        self.assertEqual(DEFAULT_REGULATION, "Regulation M-D")
        self.assertEqual(
            CHAMPIONS_REGULATIONS,
            ("Regulation M-A", "Regulation M-B", "Regulation M-C", "Regulation M-D"),
        )
        self.assertIn("M-D", LIMITLESS_CHAMPIONS_FORMATS)
        self.assertEqual(BUILTIN_FORMATS[0].name, "Champions · Regulations M-A to M-D")
        self.assertEqual(BUILTIN_FORMATS[1].name, "Champions · Regulations M-A to M-D (Singles)")
        self.assertEqual(format_for_regulation("Regulation M-D"), BUILTIN_FORMATS[0])

    def test_empty_database_and_stores_default_to_regulation_md(self):
        engine = create_engine("sqlite:///:memory:")
        SQLModel.metadata.create_all(engine)
        self.addCleanup(engine.dispose)

        with Session(engine) as session:
            self.assertEqual(TournamentRepository(session).get_latest_regulation(), "Regulation M-D")

        box_store = BoxStore(session_factory=None)
        self.assertEqual(box_store.latest_regulation(), "Regulation M-D")
        self.assertEqual(
            box_store.available_regulations(),
            ["Regulation M-D", "Regulation M-C", "Regulation M-B", "Regulation M-A"],
        )

        calc_store = CalcStore(session_factory=None)
        self.assertEqual(calc_store.latest_regulation(), "Regulation M-D")
        self.assertEqual(
            calc_store.available_regulations(),
            ["Regulation M-D", "Regulation M-C", "Regulation M-B", "Regulation M-A"],
        )


class TestRegulationMDClassificationAndSync(unittest.TestCase):
    def test_normalize_format_regulation_recognises_md_labels(self):
        self.assertEqual(normalize_format_regulation("M-D"), "Regulation M-D")
        self.assertEqual(normalize_format_regulation("Regulation Set M-D"), "Regulation M-D")
        self.assertEqual(
            normalize_format_regulation("CUSTOM", "Champions Weekly #42 (M-D)"),
            "Regulation M-D",
        )
        self.assertEqual(
            normalize_format_regulation("M-C", "VGC Regulation M-D Kickoff"),
            "Regulation M-D",
        )
        self.assertEqual(
            normalize_format_regulation("CUSTOM", "BPL MD KICKOFF TOURNAMENT"),
            "Regulation M-D",
        )

    def test_roster_inference_promotes_md_and_never_demotes_md_to_mc(self):
        # M-D species promote older or CUSTOM formats when title has no explicit regulation
        self.assertEqual(
            infer_roster_regulation("CUSTOM", "Saturday Weekly #10", ["incineroar", "heatran"]),
            "Regulation M-D",
        )
        self.assertEqual(
            infer_roster_regulation("Regulation M-C", "Colosseum #40", ["dondozo", "tatsugiri-droopy"]),
            "Regulation M-D",
        )
        # Critical regression check: M-D tournament with M-C staples (Rillaboom, Indeedee) stays M-D!
        self.assertIsNone(
            infer_roster_regulation("Regulation M-D", "Colosseum #41", ["rillaboom", "indeedee", "incineroar"]),
        )
        # Explicit regulation in tournament title is never overridden by roster inference
        self.assertIsNone(
            infer_roster_regulation("Regulation M-C", "Retro Reg M-C Tour", ["heatran"]),
        )

    def test_remediate_and_sync_do_not_demote_md_tournaments_with_mc_species(self):
        engine = create_engine("sqlite:///:memory:")
        SQLModel.metadata.create_all(engine)
        self.addCleanup(engine.dispose)

        dec_date = datetime(2026, 12, 10, tzinfo=timezone.utc)
        with Session(engine) as session:
            # 1. M-D tournament whose top teams carry Rillaboom + Indeedee (M-C species, no new M-D mons)
            t_md = TournamentRecord(
                tournament_id="t-md",
                name="Champions Colosseum #50",
                event_date=dec_date,
                format_regulation="Regulation M-D",
                game_platform="Pokémon Champions",
            )
            # 2. Stale M-C-coded tournament in December carrying Heatran + Tatsugiri
            t_promote = TournamentRecord(
                tournament_id="t-promote",
                name="Champions Colosseum #51",
                event_date=dec_date,
                format_regulation="Regulation M-C",
                game_platform="Pokémon Champions",
            )
            session.add_all([t_md, t_promote])
            session.commit()

            team_md = TournamentTeamRecord(
                tournament_id="t-md", player_name="p1", placement=1, standing_label="1st", showdown_text="Rillaboom"
            )
            team_promote = TournamentTeamRecord(
                tournament_id="t-promote", player_name="p2", placement=1, standing_label="1st", showdown_text="Heatran"
            )
            session.add_all([team_md, team_promote])
            session.commit()
            session.refresh(team_md)
            session.refresh(team_promote)

            session.add_all([
                TournamentTeamMemberRecord(
                    tournament_team_id=team_md.tournament_team_id,
                    slot_position=1,
                    canonical_id="rillaboom",
                    base_canonical_id="rillaboom",
                    species_name="Rillaboom",
                ),
                TournamentTeamMemberRecord(
                    tournament_team_id=team_promote.tournament_team_id,
                    slot_position=1,
                    canonical_id="heatran-mega",
                    base_canonical_id="heatran",
                    species_name="Mega Heatran",
                ),
            ])
            session.commit()

        with engine.connect() as conn:
            _remediate_tournament_regulations(conn)

        with Session(engine) as session:
            self.assertEqual(session.get(TournamentRecord, "t-md").format_regulation, "Regulation M-D")
            self.assertEqual(session.get(TournamentRecord, "t-promote").format_regulation, "Regulation M-D")

        # Also verify sync_tournaments preserves Regulation M-D when standings contain Rillaboom
        limitless = MagicMock(spec=LimitlessProvider)
        limitless.fetch_champions_tournaments.return_value = [
            LimitlessTournament(
                id="md1",
                name="Weekly Champions Cup",
                date=datetime.now(timezone.utc) - timedelta(hours=4),
                format_code="M-D",
                player_count=64,
            )
        ]
        limitless.fetch_standings_batch.return_value = {
            "md1": [
                LimitlessStanding(
                    player_handle="alice",
                    placement=1,
                    members=(
                        LimitlessTeamMember(canonical_id="rillaboom", display_name="Rillaboom"),
                        LimitlessTeamMember(canonical_id="indeedee-f", display_name="Indeedee-F"),
                    ),
                )
            ]
        }
        with Session(engine) as session:
            sync_tournaments(session, include_official=False, limitless_provider=limitless)
            synced = session.get(TournamentRecord, "limitless-md1")
            self.assertEqual(synced.format_regulation, "Regulation M-D")


class TestRegulationMDMegasItemsAndCalc(unittest.TestCase):
    def tearDown(self):
        clear_showdown_cache()

    def test_identity_sprites_and_species_list(self):
        for sp in ("heatran", "latias", "latios", "dondozo", "tatsugiri", "tatsugiri-droopy", "tatsugiri-stretchy", "porygon-z", "regieleki", "regidrago", "regigigas", "cobalion", "terrakion", "virizion", "flamigo", "grafaiai"):
            self.assertIn(sp, REGULATION_MD_SPECIES)

        self.assertEqual(get_showdown_sprite_slug("heatran-mega"), "heatran-mega")
        self.assertEqual(get_showdown_sprite_slug("latias-mega"), "latias-mega")
        self.assertEqual(get_showdown_sprite_slug("latios-mega"), "latios-mega")
        self.assertEqual(get_showdown_sprite_slug("tatsugiri-curly-mega"), "tatsugiri-curlymega")
        self.assertEqual(get_showdown_sprite_slug("tatsugiri-droopy-mega"), "tatsugiri-droopymega")
        self.assertEqual(get_showdown_sprite_slug("tatsugiri-stretchy-mega"), "tatsugiri-stretchymega")
        self.assertEqual(get_showdown_sprite_slug("porygon-z"), "porygonz")

        self.assertEqual(base_canonical_id("tatsugiri-curly-mega"), "tatsugiri")
        self.assertEqual(base_canonical_id("tatsugiri-droopy-mega"), "tatsugiri-droopy")
        self.assertEqual(base_canonical_id("tatsugiri-stretchy-mega"), "tatsugiri-stretchy")
        self.assertEqual(base_canonical_id("absol-mega-z"), "absol")

        self.assertEqual(format_display_name("tatsugiri-droopy-mega"), "Mega Tatsugiri (Droopy)")
        self.assertEqual(format_display_name("tatsugiri-stretchy"), "Tatsugiri (Stretchy)")
        self.assertEqual(format_api_name("Tatsugiri Droopy"), "tatsugiri-droopy")
        self.assertEqual(format_api_name("Porygon-Z"), "porygon-z")
        self.assertEqual(format_api_name("Mega Absol Z"), "absol-mega-z")

    def test_stone_matching_and_pokeapi_item_slugs(self):
        self.assertTrue(stone_matches_species("tatsugiri", "tatsugiri"))
        self.assertTrue(stone_matches_species("tatsugiri", "tatsugiri-droopy"))
        self.assertTrue(stone_matches_species("tatsugiri", "tatsugiri-stretchy"))
        self.assertTrue(stone_matches_species("tatsugiri", "tatsugiri-droopy-mega"))
        self.assertTrue(stone_matches_species("meowstic", "meowstic-f"))
        self.assertFalse(stone_matches_species("porygon", "porygon-z"))
        self.assertFalse(stone_matches_species("tatsugiri", "dondozo"))

        tatsugirinite = Item(
            canonical_id="tatsugirinite",
            display_name="Tatsugirinite",
            category="mega-stones",
            is_champions_legal=True,
            target_species="tatsugiri",
            target_form="mega",
        )
        ok = validate_item_assignment(tatsugirinite, "tatsugiri-droopy")
        self.assertTrue(ok.is_valid)
        self.assertEqual(ok.unlocked_form, "mega")
        bad = validate_item_assignment(tatsugirinite, "dondozo")
        self.assertFalse(bad.is_valid)

        self.assertEqual(_showdown_slug_to_pokeapi("absolitez"), "absolite-z")
        self.assertEqual(_showdown_slug_to_pokeapi("adrenalineorb"), "adrenaline-orb")
        self.assertEqual(_showdown_slug_to_pokeapi("heatranite"), "heatranite")
        self.assertEqual(_showdown_slug_to_pokeapi("tatsugirinite"), "tatsugirinite")

    @patch("pokemon_champions_planning_tool.infrastructure.showdown._fetch_base_items_ts")
    @patch("pokemon_champions_planning_tool.infrastructure.showdown._fetch_champions_items_ts")
    def test_showdown_multi_entry_and_z_mega_stone_parsing(self, mock_champs, mock_base):
        mock_base.return_value = """
export const Items = {
    tatsugirinite: {
        name: "Tatsugirinite",
        megaStone: {
            "Tatsugiri": "Tatsugiri-Curly-Mega",
            "Tatsugiri-Droopy": "Tatsugiri-Droopy-Mega",
            "Tatsugiri-Stretchy": "Tatsugiri-Stretchy-Mega",
        },
        isNonstandard: "Future",
    },
    heatranite: {
        name: "Heatranite",
        megaStone: { "Heatran": "Heatran-Mega" },
        isNonstandard: "Future",
    },
    absolitez: {
        name: "Absolite Z",
        megaStone: { "Absol": "Absol-Mega-Z" },
        isNonstandard: "Future",
    },
};
"""
        mock_champs.return_value = """
export const Items = {
    tatsugirinite: { inherit: true, isNonstandard: null },
    heatranite: { inherit: true, isNonstandard: null },
    absolitez: { inherit: true, isNonstandard: null },
};
"""
        clear_showdown_cache()
        megas = get_mega_stone_mappings()
        self.assertEqual(megas["tatsugirinite"]["species"], "tatsugiri")
        self.assertEqual(megas["tatsugirinite"]["form"], "mega")
        self.assertEqual(megas["heatranite"]["species"], "heatran")
        self.assertEqual(megas["absolitez"]["species"], "absol")
        self.assertEqual(megas["absolitez"]["form"], "mega-z")

    def test_multi_form_tatsugiri_mega_resolution_in_catalogs_team_and_calc(self):
        pokedex = {
            "tatsugiri": {"num": 978, "name": "Tatsugiri", "types": ["Dragon", "Water"], "baseStats": {"hp": 68, "atk": 50, "def": 60, "spa": 120, "spd": 95, "spe": 82}, "abilities": {"0": "Commander", "H": "Storm Drain"}, "weightkg": 8},
            "tatsugiridroopy": {"num": 978, "name": "Tatsugiri-Droopy", "baseSpecies": "Tatsugiri", "forme": "Droopy", "types": ["Dragon", "Water"], "baseStats": {"hp": 68, "atk": 50, "def": 60, "spa": 120, "spd": 95, "spe": 82}, "abilities": {"0": "Commander", "H": "Storm Drain"}, "weightkg": 8},
            "tatsugiristretchy": {"num": 978, "name": "Tatsugiri-Stretchy", "baseSpecies": "Tatsugiri", "forme": "Stretchy", "types": ["Dragon", "Water"], "baseStats": {"hp": 68, "atk": 50, "def": 60, "spa": 120, "spd": 95, "spe": 82}, "abilities": {"0": "Commander", "H": "Storm Drain"}, "weightkg": 8},
            "tatsugiricurlymega": {"num": 978, "name": "Tatsugiri-Curly-Mega", "baseSpecies": "Tatsugiri", "forme": "Curly-Mega", "types": ["Dragon", "Water"], "baseStats": {"hp": 68, "atk": 65, "def": 90, "spa": 135, "spd": 125, "spe": 92}, "abilities": {"0": "Special Order"}, "weightkg": 24, "requiredItem": "Tatsugirinite", "battleOnly": "Tatsugiri"},
            "tatsugiridroopymega": {"num": 978, "name": "Tatsugiri-Droopy-Mega", "baseSpecies": "Tatsugiri", "forme": "Droopy-Mega", "types": ["Dragon", "Water"], "baseStats": {"hp": 68, "atk": 65, "def": 90, "spa": 135, "spd": 125, "spe": 92}, "abilities": {"0": "Special Order"}, "weightkg": 24, "requiredItem": "Tatsugirinite", "battleOnly": "Tatsugiri-Droopy"},
            "tatsugiristretchymega": {"num": 978, "name": "Tatsugiri-Stretchy-Mega", "baseSpecies": "Tatsugiri", "forme": "Stretchy-Mega", "types": ["Dragon", "Water"], "baseStats": {"hp": 68, "atk": 65, "def": 90, "spa": 135, "spd": 125, "spe": 92}, "abilities": {"0": "Special Order"}, "weightkg": 24, "requiredItem": "Tatsugirinite", "battleOnly": "Tatsugiri-Stretchy"},
            "heatran": {"num": 485, "name": "Heatran", "types": ["Fire", "Steel"], "baseStats": {"hp": 91, "atk": 90, "def": 106, "spa": 130, "spd": 106, "spe": 77}, "abilities": {"0": "Flash Fire"}, "weightkg": 430},
            "heatranmega": {"num": 485, "name": "Heatran-Mega", "baseSpecies": "Heatran", "forme": "Mega", "types": ["Fire", "Steel"], "baseStats": {"hp": 91, "atk": 120, "def": 106, "spa": 175, "spd": 141, "spe": 67}, "abilities": {"0": "Water Compaction"}, "weightkg": 570, "requiredItem": "Heatranite"},
        }
        formats_ts = """export const FormatsData = {
\ttatsugiri: {\n\t\ttier: "OU",\n\t},
\ttatsugiridroopy: {\n\t\ttier: "OU",\n\t},
\ttatsugiristretchy: {\n\t\ttier: "OU",\n\t},
\ttatsugiricurlymega: {\n\t\ttier: "OU",\n\t},
\ttatsugiridroopymega: {\n\t\ttier: "OU",\n\t},
\ttatsugiristretchymega: {\n\t\ttier: "OU",\n\t},
\theatran: {\n\t\ttier: "OU",\n\t},
\theatranmega: {\n\t\ttier: "OU",\n\t},
};
"""
        from pokemon_champions_planning_tool.services.species_catalog_service import _to_info
        from pokemon_champions_planning_tool.infrastructure.database.models import SpeciesRecord

        payload = build_species_catalog(pokedex, parse_formats_data_ts(formats_ts))
        species_by_cid = {}
        for s in payload.species:
            rec = SpeciesRecord(
                showdown_id=s.showdown_id, canonical_id=s.canonical_id, name=s.name, dex_number=s.dex_number,
                base_species_id=s.base_species_id, forme=s.forme, types=list(s.types),
                hp=s.base_stats["hp"], attack=s.base_stats["atk"], defense=s.base_stats["def"],
                special_attack=s.base_stats["spa"], special_defense=s.base_stats["spd"], speed=s.base_stats["spe"],
                abilities=list(s.abilities), hidden_ability=s.hidden_ability, weightkg=s.weightkg,
                gender=s.gender, required_item=s.required_item, battle_only=s.battle_only,
                is_mega=s.is_mega, is_legal=s.is_legal,
            )
            species_by_cid[s.canonical_id] = _to_info(rec)

        self.assertTrue(species_by_cid["tatsugiri-curly-mega"].is_mega)
        self.assertTrue(species_by_cid["tatsugiri-droopy-mega"].is_mega)
        self.assertTrue(species_by_cid["tatsugiri-stretchy-mega"].is_mega)

        moves = {
            "magmastorm": MoveInfo("magmastorm", "Magma Storm", "fire", "special", 100, 75, 5, 0, "normal", "", True, MoveMechanics()),
            "muddywater": MoveInfo("muddywater", "Muddy Water", "water", "special", 90, 85, 10, 0, "allAdjacentFoes", "", True, MoveMechanics(secondaries=True)),
        }
        catalogs = Catalogs(species_by_canonical=species_by_cid, moves_by_id=moves)
        self.assertEqual(catalogs.mega_for_item("tatsugiri", "Tatsugirinite"), "tatsugiri-curly-mega")
        self.assertEqual(catalogs.mega_for_item("tatsugiri-droopy", "Tatsugirinite"), "tatsugiri-droopy-mega")
        self.assertEqual(catalogs.mega_for_item("tatsugiri-stretchy", "Tatsugirinite"), "tatsugiri-stretchy-mega")

        # CalcStore form switching & revert to exact form + Flash Fire boost
        calc = CalcStore(catalogs, session_factory=None)
        calc.load()
        calc.load_species("left", "tatsugiri-droopy")
        calc.set_item("left", "Tatsugirinite")
        self.assertEqual(calc.state.left.species, "tatsugiri-droopy-mega")
        self.assertEqual(calc.state.left.ability, "Special Order")
        calc.set_item("left", None)
        self.assertEqual(calc.state.left.species, "tatsugiri-droopy")

        # Flash Fire Activate chip and side condition both apply Flash Fire boost in CalcStore
        calc.load_species("left", "heatran")
        calc.load_species("right", "tatsugiri")
        calc.set_move("left", 0, "Magma Storm")
        base_dmg = calc.results.left_vs_right[0].max_dmg
        calc.set_pokemon("left", ability_on=True)
        boosted_dmg = calc.results.left_vs_right[0].max_dmg
        self.assertGreater(boosted_dmg, base_dmg)
        self.assertIn("Flash Fire boosted", calc.results.left_vs_right[0].description)

        # TeamStore._mega_form_for resolves each Tatsugiri form to its matching Mega
        megas_records = tuple(
            MegaEvolutionRecord(
                canonical_id=cid, species_name="tatsugiri", display_name=cid,
                types=["dragon", "water"], hp=68, attack=65, defense=90,
                special_attack=135, special_defense=125, speed=92, ability="Special Order",
            )
            for cid in ("tatsugiri-curly-mega", "tatsugiri-droopy-mega", "tatsugiri-stretchy-mega")
        )
        stone_rec = ItemRecord(
            canonical_id="tatsugirinite", display_name="Tatsugirinite", category="mega-stones",
            is_champions_legal=True, short_effect="", target_species="tatsugiri", target_form="mega",
        )
        stats = PokemonStats(hp=68, attack=50, defense=60, sp_atk=120, sp_def=95, speed=82)
        for form_cid, expected_mega in (
            ("tatsugiri", "tatsugiri-curly-mega"),
            ("tatsugiri-droopy", "tatsugiri-droopy-mega"),
            ("tatsugiri-stretchy", "tatsugiri-stretchy-mega"),
        ):
            entry = BoxEntry(pokemon=Pokemon(canonical_id=form_cid, display_name="Tatsugiri", stats=stats))
            slot = SlotModel(position=1, entry=entry, megas=megas_records)
            self.assertEqual(TeamStore._mega_form_for(slot, stone_rec), expected_mega)


class TestConsoleErrorRegressions(unittest.TestCase):
    def test_redacted_limitless_rosters_and_typo_natures_never_crash_sweep(self):
        from pokemon_champions_planning_tool.services.showdown_service import parse_showdown_text
        from pokemon_champions_planning_tool.services.tournament_service import TournamentBuild, TournamentService

        # 1. Nature normalizer and roster field cleaner
        self.assertEqual(normalize_nature("Adamant"), "adamant")
        self.assertEqual(normalize_nature("adament"), "adamant")
        self.assertEqual(normalize_nature("Modesta"), "modest")
        self.assertEqual(normalize_nature("firme"), "adamant")
        self.assertIsNone(normalize_nature("x"))
        self.assertIsNone(normalize_nature("REDACTED"))
        self.assertIsNone(clean_roster_field("x"))
        self.assertIsNone(clean_roster_field("No Item"))
        self.assertEqual(clean_roster_field("Detect"), "Detect")

        # 2. Showdown parser consumes 'x Nature' without splitting the slot into a fake species
        parsed = parse_showdown_text("Absol @ x\nAbility: Pressure\nLevel: 50\nx Nature\n- Detect\n- x\n- x\n- x")
        self.assertEqual(len(parsed.slots), 1)
        self.assertEqual(parsed.slots[0].species_name, "Absol")
        self.assertIsNone(parsed.slots[0].nature)
        self.assertEqual(parsed.slots[0].moves[0], "Detect")

        # 3. DB remediation + CalcStore.compute_sweep tolerate dirty cached/stored builds ('nature': 'x')
        engine = create_engine("sqlite:///:memory:")
        SQLModel.metadata.create_all(engine)
        self.addCleanup(engine.dispose)

        with Session(engine) as session:
            t = TournamentRecord(tournament_id="t1", name="Cup", format_regulation="Regulation M-D", battle_format="doubles")
            session.add(t)
            team = TournamentTeamRecord(tournament_id="t1", player_name="p", placement=1, standing_label="1st", showdown_text="Absol")
            session.add(team)
            session.commit()
            session.refresh(team)
            session.add(TournamentTeamMemberRecord(
                tournament_team_id=team.tournament_team_id, slot_position=1,
                canonical_id="absol", base_canonical_id="absol", species_name="Absol",
                nature="x", item="No Item", ability="x", moves=["Detect", "x"],
            ))
            TournamentRepository(session).set_cached_preset_builds("doubles", {
                "absol": {"canonical_id": "absol", "moves": ["Detect", "x"], "nature": "x", "item": "x", "ability": "x"},
            })
            # Even BEFORE DB remediation runs, common_builds_by_species rejects dirty cached nature='x'
            builds = TournamentService(session).common_builds_by_species(battle_format="doubles")
            self.assertIsNone(builds["absol"].nature)
            self.assertIsNone(builds["absol"].item)
            self.assertEqual(builds["absol"].moves, ["Detect"])

        with engine.connect() as conn:
            _remediate_redacted_roster_fields(conn)

        with Session(engine) as session:
            member = session.exec(TournamentRepository(session).session.bind and __import__("sqlmodel").select(TournamentTeamMemberRecord)).first()
            self.assertIsNone(member.nature)
            self.assertIsNone(member.item)
            self.assertIsNone(member.ability)

        # Direct CalcStore sweep with an uncleaned preset build ('nature': 'x') also succeeds cleanly
        from pokemon_champions_planning_tool.infrastructure.database.models import SpeciesRecord
        from pokemon_champions_planning_tool.services.species_catalog_service import _to_info

        sp_by_cid = {}
        for sid, cid, name, types in (("heatran", "heatran", "Heatran", ["Fire", "Steel"]), ("absol", "absol", "Absol", ["Dark"])):
            sp_by_cid[cid] = _to_info(SpeciesRecord(
                showdown_id=sid, canonical_id=cid, name=name, dex_number=1, base_species_id=sid, forme=None,
                types=types, hp=90, attack=100, defense=80, special_attack=130, special_defense=80, speed=77,
                abilities=["Pressure"], hidden_ability=None, weightkg=50.0, gender=None,
                required_item=None, battle_only=None, is_mega=False, is_legal=True,
            ))
        moves = {"flamethrower": MoveInfo("flamethrower", "Flamethrower", "fire", "special", 90, 100, 15, 0, "normal", "", True, MoveMechanics(secondaries=True))}
        calc = CalcStore(Catalogs(species_by_canonical=sp_by_cid, moves_by_id=moves), session_factory=None)
        calc.load()
        calc._preset_builds = {"absol": TournamentBuild("absol", ["flamethrower", "x"], nature="x", item="x", ability="x")}
        calc.load_species("left", "heatran")
        calc.set_move("left", 0, "Flamethrower")
        sweep = calc.compute_sweep()
        self.assertEqual(len(sweep), 2)

    def test_safe_run_task_drops_callbacks_on_closed_flet_page_without_unawaited_coroutine_warning(self):
        import warnings
        import flet as ft
        from pokemon_champions_planning_tool.ui.tasks import safe_run_task

        # An unattached ft.Page has a destroyed/absent weakref session, reproducing post-close worker callbacks.
        dead_page = ft.Page.__new__(ft.Page)
        dead_page._Page__session = lambda: None

        async def _callback(x: int) -> int:
            return x + 1

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", RuntimeWarning)
            self.assertIsNone(safe_run_task(dead_page, _callback, 41))
            import gc
            gc.collect()
        runtime_warnings = [w for w in caught if issubclass(w.category, RuntimeWarning)]
        self.assertEqual(runtime_warnings, [])


if __name__ == "__main__":
    unittest.main()
