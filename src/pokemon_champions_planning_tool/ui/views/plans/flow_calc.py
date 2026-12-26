"""Damage for the battle flow: each attack you picked against the foe(s) it targets. Pure.

The attacker is the team member on that slot at that turn (``flow.board_at``), in the form
it has then: the base form until the turn it Mega Evolves, the Mega form from that turn on.
Each attack is the calculator's full single-move calc (damage range and KO chance) under
the plan's field; a spread move against both foes takes the Doubles ×0.75, against one foe
none. Cached by the two sets, the field and the move, like the grid.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from ....domain.calc_state import MoveResult, PokemonState
from ....services.calc_engine import engine_field, run_side
from .flow import Action, Board, OppRef, Scenario, Where, board_at, foes_at
from .grid import calc_key, remember
from ....domain.plans import Plan

HitKey = tuple[Where, int, int]   # (branch or None, turn index in its line, your slot)
_NO_RESULT = object()              # cached: the calc can't run (a species the catalogue lacks)


@dataclass(frozen=True)
class Hit:
    foe_index: int
    result: MoveResult


def _base_and_mega(state: PokemonState, catalogs: Any) -> tuple[str | None, str | None]:
    species = catalogs.species_for(state.species) if state.species else None
    if species is None:
        return state.species, None
    base = species.base_species_id if species.is_mega else species.canonical_id
    return base, catalogs.mega_for_item(base, state.item)


def can_mega(state: PokemonState | None, catalogs: Any) -> bool:
    """Holds the Mega Stone for its species."""
    return state is not None and _base_and_mega(state, catalogs)[1] is not None


def form_for(state: PokemonState, *, mega_now: bool, catalogs: Any) -> PokemonState:
    """The member as it is on the field: its Mega form once it has Mega Evolved, its base
    form before (a member saved as its Mega form in Teams is shown as the base until then).
    The form's first ability is used when the form changes."""
    base, mega = _base_and_mega(state, catalogs)
    if mega is None:
        return state
    target = mega if mega_now else base
    if target == state.species or target is None:
        return state
    species = catalogs.species_for(target)
    ability = species.abilities[0] if species is not None and species.abilities else state.ability
    return replace(state, species=target, ability=ability)


def _mega_now(board: Board, who_id: str, action: Action, allowed: bool) -> bool:
    """In its Mega form: it Mega Evolved earlier, or does now and may (the first, with its stone)."""
    return board.mega_by == who_id or (action.mega and action.kind != "switch" and board.mega_by is None and allowed)


def _one(attacker: PokemonState, index: int, defender: PokemonState, *, single: bool, plan: Plan, catalogs: Any) -> MoveResult | None:
    only = replace(attacker, moves=[m if j == index else None for j, m in enumerate(attacker.moves)],
                   single=[single if j == index else False for j in range(4)])
    results = run_side(only, defender, engine_field(plan.field, attacker_is_left=True), catalogs)
    return results[0] if results else None


def action_hits(plan: Plan, sc: Scenario, mine: dict[str, PokemonState], catalogs: Any, *, cache: dict | None = None) -> dict[HitKey, tuple[Hit, ...]]:
    """Every picked attack of a scenario (main line and "If…" branches) against its target(s)."""
    out: dict[HitKey, tuple[Hit, ...]] = {}

    def allowed(box: str) -> bool:
        return can_mega(mine.get(box), catalogs)

    lines: list[Where] = [None, *range(len(sc.branches))]
    for where in lines:
        for i, turn in enumerate(sc.turns_of(where)):
            attacks = [(slot, action) for slot, action in enumerate(turn.actions) if _attacks(action)]
            if not attacks:
                continue
            board = board_at(plan, sc, i, where, can_mega=allowed)
            for slot, action in attacks:
                who = board.slot(slot)
                state = mine.get(who.box_entry_id) if who is not None else None
                if state is None:
                    continue
                attacker = form_for(state, mega_now=_mega_now(board, who.box_entry_id, action, allowed(who.box_entry_id)), catalogs=catalogs)
                if action.move not in attacker.moves:
                    continue
                hits = _attack_hits(plan, attacker, action, _targets(plan, sc, where, i, action), catalogs, cache)
                if hits:
                    out[(where, i, slot)] = hits
    return out


def _attacks(action: Action) -> bool:
    return action.kind == "move" and bool(action.move) and action.target in ("foe", "foes")


def _targets(plan: Plan, sc: Scenario, where: Where, i: int, action: Action) -> list[OppRef]:
    """The foes this attack is aimed at, among those the plan still has."""
    if action.target == "foe":
        aimed = [action.foe] if action.foe is not None else []
    else:
        aimed = list(foes_at(sc, i, where))
    return [t for t in aimed if 0 <= t.index < len(plan.opponent)]


def _attack_hits(plan: Plan, attacker: PokemonState, action: Action, targets: list[OppRef], catalogs: Any, cache: dict | None) -> tuple[Hit, ...]:
    index = attacker.moves.index(action.move)
    single = action.target == "foe" or len(targets) == 1
    hits: list[Hit] = []
    for foe in targets:
        defender = plan.opponent[foe.index].pokemon
        key = calc_key(attacker, defender, plan.field, f"flow:{action.move}:{single}")
        result = cache.get(key) if cache is not None else None
        if result is None:
            result = _one(attacker, index, defender, single=single, plan=plan, catalogs=catalogs)
            remember(cache, key, _NO_RESULT if result is None else result)
        if isinstance(result, MoveResult) and result.ok:
            hits.append(Hit(foe.index, result))
    return tuple(hits)


def attacker_at(plan: Plan, sc: Scenario, key: HitKey, mine: dict[str, PokemonState], catalogs: Any) -> PokemonState | None:
    """The attacker of a picked attack, in its form at that turn (to open it in Calc or pin it)."""
    where, i, slot = key
    turns = sc.turns_of(where)
    if not 0 <= i < len(turns):
        return None
    board = board_at(plan, sc, i, where, can_mega=lambda box: can_mega(mine.get(box), catalogs))
    who = board.slot(slot)
    state = mine.get(who.box_entry_id) if who is not None else None
    if state is None:
        return None
    return form_for(state, mega_now=_mega_now(board, who.box_entry_id, turns[i].actions[slot], can_mega(state, catalogs)), catalogs=catalogs)


def hit_text(hits: tuple[Hit, ...], foe_name: Any) -> str:
    """"92–109% · 50% chance to OHKO", or one part per foe for a spread move."""
    def one(hit: Hit) -> str:
        r = hit.result
        return f"{r.min_pct:g}–{r.max_pct:g}%" + (f" · {r.ko_text}" if r.ko_text else "")
    if len(hits) == 1:
        return one(hits[0])
    return " / ".join(f"{foe_name(h.foe_index)} {one(h)}" for h in hits)


__all__ = ["Hit", "HitKey", "action_hits", "attacker_at", "can_mega", "form_for", "hit_text"]
