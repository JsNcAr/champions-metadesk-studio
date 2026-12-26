"""What a matchup does: the calculator's state run through the damage engine. Shared by the
calculator, the matchup plans and the benchmarks; no UI, no database."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ..domain.calc_state import CalcResults, CalcState, FieldState, MoveResult, PokemonState, SideConditions, SPREAD_TARGETS, classify, hits_to_ko
from ..domain.damage import CalcPokemon, Field, Side
from ..domain.damage.ko import DescError
from ..domain.damage.util import get_final_speed
from ..domain.damage.state import FieldState as EngineFieldState, Mon
from ..domain.species import SpeciesInfo
from ..domain.stat_calc import champions_stats, normalize_nature
from ..domain.type_chart import defensive_multiplier
from .damage_calc_service import DamageCatalogs, build_calc_move, calculate, pokemon_from_species


def _engine_side(c: SideConditions) -> Side:
    return Side(spikes=c.spikes, is_sr=c.stealth_rock, is_reflect=c.reflect, is_light_screen=c.light_screen, is_protected=c.protect, is_seeded=c.leech_seed,
                is_charge=c.charge, is_fire_boost=c.fire_boost, is_tailwind=c.tailwind, is_helping_hand=c.helping_hand, is_power_trick=c.power_trick,
                is_friend_guard=c.friend_guard, is_aurora_veil=c.aurora_veil)


def engine_field(f: FieldState, *, attacker_is_left: bool) -> Field:
    a, d = (f.left, f.right) if attacker_is_left else (f.right, f.left)
    return Field(game_type="Doubles" if f.game_type == "doubles" else "Singles", weather=None if f.weather == "none" else f.weather,
                 terrain=None if f.terrain == "none" else f.terrain, is_gravity=f.gravity, is_magic_room=f.magic_room, is_wonder_room=f.wonder_room,
                 attacker_side=_engine_side(a), defender_side=_engine_side(d))


def engine_pokemon(p: PokemonState, species: SpeciesInfo) -> CalcPokemon:
    nat = normalize_nature(p.nature)
    max_hp = champions_stats(species.stats, p.points, nat if nat and nat != "hardy" else None).hp
    cur = max(1, min(max_hp, round(max_hp * p.hp_pct / 100)))
    return pokemon_from_species(species, ability=p.ability, ability_on=p.ability_on, item=p.item, nature=nat or "hardy", points=p.points, boosts=p.boosts,
                                cur_hp=cur, status="" if p.status == "none" else p.status, allies_fainted=p.allies_fainted)


def final_speed(p: PokemonState, species: SpeciesInfo, field: FieldState, side: str) -> int:
    """Speed the game would use for turn order under the field (Tailwind, paralysis, Scarf…)."""
    mon = Mon.from_input(engine_pokemon(p, species))
    ef = engine_field(field, attacker_is_left=(side == "left"))
    return get_final_speed(mon, EngineFieldState.from_input(ef), EngineFieldState.from_input(ef).attacker_side)


def run_side(attacker: PokemonState, defender: PokemonState, field: Field, catalogs: DamageCatalogs, calc: Callable = calculate,
             a_species: SpeciesInfo | None = None, d_species: SpeciesInfo | None = None,
             *, fast: bool = False, a_engine: CalcPokemon | None = None, d_engine: CalcPokemon | None = None,
             prebuilt_moves: list[tuple[Any, str]] | None = None) -> tuple[MoveResult, ...]:
    a_species = a_species or catalogs.species_for(attacker.species)
    d_species = d_species or catalogs.species_for(defender.species)
    if a_species is None or d_species is None:
        return ()
    a = a_engine if a_engine is not None else engine_pokemon(attacker, a_species)
    d = d_engine if d_engine is not None else engine_pokemon(defender, d_species)
    field = _with_flash_fire(a, field)
    moves = prebuilt_moves if prebuilt_moves is not None else _calc_moves(attacker, a, catalogs)
    spread = field.game_type == "Doubles"
    out: list[MoveResult] = []
    for index, (move, name) in enumerate(moves):
        if not name:
            continue
        targets = None
        if spread and move is not None and move.target in SPREAD_TARGETS:
            # The ratings and the sweep (``fast``) always assume both foes are on the field.
            single = not fast and bool(attacker.single[index])
            targets = 1 if single else 2
            if single:
                move = replace(move, target="normal")
        out.append(_move_result(index, name, move, a, d, field, calc, fast=fast, targets=targets))
    return tuple(out)


def _with_flash_fire(a: CalcPokemon, field: Field) -> Field:
    """An activated Flash Fire is a condition of the attacker's side to the engine."""
    ability = a.ability or (a.abilities[0] if a.abilities else None)
    if ability == "Flash Fire" and a.ability_on and not field.attacker_side.is_fire_boost:
        return replace(field, attacker_side=replace(field.attacker_side, is_fire_boost=True))
    return field


def _calc_moves(attacker: PokemonState, a: CalcPokemon, catalogs: DamageCatalogs) -> list[tuple[Any, str]]:
    """(engine move, name) per slot; the move is None for an empty slot or an unknown name."""
    ability = a.ability or (a.abilities[0] if a.abilities else None)
    return [(build_calc_move(name, catalogs, attacker_ability=ability, is_crit=bool(attacker.crit[index])) if name else None, name)
            for index, name in enumerate(attacker.moves)]


def _move_result(index: int, name: str, move: Any, a: CalcPokemon, d: CalcPokemon, field: Field, calc: Callable,
                 *, fast: bool, targets: int | None) -> MoveResult:
    """One move against the defender; what stops it becomes the result's ``error``."""
    if move is None:
        return MoveResult(index, name, None, None, 0, 0, 0.0, 0.0, (), "", "", error="Not in the move catalogue")
    if move.category == "Status":
        return MoveResult(index, name, move.type, move.category, 0, 0, 0.0, 0.0, (), "", "", error="Status move")
    try:
        result = calc(a, d, move, field)
        eff = defensive_multiplier(result.move.type.lower(), [t.lower() for t in result.defender.types]) if result.move.type != "???" else 1.0
        lo, hi = result.range()
        if hi == 0:
            return MoveResult(index, name, result.move.type, move.category, 0, 0, 0.0, 0.0, (), "", "", error="No effect", bp=result.move_bp, effectiveness=eff, targets=targets)
        description, ko_text, recoil, recovery = ("", "", None, None) if fast else _in_words(result)
        mr = MoveResult(index, name, result.move.type, move.category, lo, hi, result.min_pct, result.max_pct, tuple(result.rolls), description, ko_text,
                        recoil, recovery, bp=result.move_bp, effectiveness=eff, targets=targets)
        return replace(mr, ko_hits=hits_to_ko(mr))
    except Exception as exc:  # noqa: BLE001 - one bad move must not hide the others
        return MoveResult(index, name, move.type, move.category, 0, 0, 0.0, 0.0, (), "", "", error=f"{type(exc).__name__}: {exc}")


def _in_words(result: Any) -> tuple[str, str, Any, Any]:
    """Description, KO chance, recoil and recovery. Skipped by the sweep, which shows only a
    percentage range and a threat class: ``desc()`` computes the KO chance internally, and
    building these was about half the sweep's time."""
    try:
        description = result.desc()
    except DescError:
        description = ""
    try:
        ko_text = result.ko_chance().text
    except DescError:
        ko_text = ""
    return description, ko_text, result.recoil()[1] or None, result.recovery()[1] or None


def run(state: CalcState, catalogs: DamageCatalogs, calc: Callable = calculate) -> CalcResults:
    left = catalogs.species_for(state.left.species)
    right = catalogs.species_for(state.right.species)
    return CalcResults(
        left_vs_right=run_side(state.left, state.right, engine_field(state.field, attacker_is_left=True), catalogs, calc, left, right),
        right_vs_left=run_side(state.right, state.left, engine_field(state.field, attacker_is_left=False), catalogs, calc, right, left),
        left_name=left.name if left else "", right_name=right.name if right else "",
        left_speed=final_speed(state.left, left, state.field, "left") if left else 0,
        right_speed=final_speed(state.right, right, state.field, "right") if right else 0,
    )


def best_of(results: tuple[MoveResult, ...]) -> MoveResult | None:
    ok = [r for r in results if r.ok and r.max_pct > 0]
    return max(ok, key=lambda r: (r.min_pct + r.max_pct)) if ok else None


def matchup(you: PokemonState, you_species: SpeciesInfo, rival: PokemonState, rival_species: SpeciesInfo, field: FieldState,
            catalogs: DamageCatalogs, calc: Callable = calculate, *, fields: tuple[Field, Field] | None = None,
            you_engine: CalcPokemon | None = None, rival_engine: CalcPokemon | None = None, you_moves: list[tuple[Any, str]] | None = None,
            you_speed: int | None = None, rival_speed: int | None = None, rival_attacks: bool = True,
            ) -> tuple[MoveResult | None, MoveResult | None, int, int, bool, str]:
    """"You" (left, attacking) against a rival (right) under the field, both ways, fast mode.

    Returns your best hit, theirs, both speeds, whether you move first and the class (see
    ``classify``). The opponents sweep, the team ratings, the rival cards and the team grid
    all read a matchup this way; the keyword arguments let a caller reuse what it already
    built for many matchups. ``rival_attacks=False`` skips their side (moves unknown).
    """
    field_ab, field_ba = fields or (engine_field(field, attacker_is_left=True), engine_field(field, attacker_is_left=False))
    y_engine = you_engine if you_engine is not None else engine_pokemon(you, you_species)
    r_engine = rival_engine if rival_engine is not None else engine_pokemon(rival, rival_species)
    yours = best_of(run_side(you, rival, field_ab, catalogs, calc, you_species, rival_species,
                             fast=True, a_engine=y_engine, d_engine=r_engine, prebuilt_moves=you_moves))
    theirs = best_of(run_side(rival, you, field_ba, catalogs, calc, rival_species, you_species,
                              fast=True, a_engine=r_engine, d_engine=y_engine)) if rival_attacks else None
    y_speed = you_speed if you_speed is not None else final_speed(you, you_species, field, "left")
    r_speed = rival_speed if rival_speed is not None else final_speed(rival, rival_species, field, "right")
    faster = (y_speed > r_speed) != field.trick_room if y_speed != r_speed else False
    return yours, theirs, y_speed, r_speed, faster, classify(yours, theirs, faster)
