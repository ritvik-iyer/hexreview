"""First-principles 4-player Catan race-time evaluator, Bayesian CRN rollouts, and unbiased metrics."""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, Optional

from .board import BoardGraph, hex_pips
from .engine import BUILD_COSTS, GameState, MAX_CITIES, MAX_ROADS, MAX_SETTLEMENTS
from .schema import (
    AlternativeMove,
    Color,
    DiceCountEntry,
    HighlightTarget,
    LuckStats,
    MatchTrace,
    PlacementCandidate,
    PlacementGrade,
    PlayerLuckEntry,
    RESOURCES,
    Resource,
)

if TYPE_CHECKING:
    from .beliefs import PublicBeliefTracker

# Precomputed 2d6 outcome distribution (36 equiprobable outcomes)
DICE_OUTCOMES: tuple[int, ...] = tuple(d1 + d2 for d1 in range(1, 7) for d2 in range(1, 7))
DICE_PROB: dict[int, float] = {n: DICE_OUTCOMES.count(n) / 36.0 for n in range(2, 13)}

# Weibull competing-risks shape parameter matching empirical 2d6 Catan race-time CV (~0.36)
WEIBULL_BETA = 3.0


def _expected_rolls_for_cost(
    cost: dict[Resource, int],
    hand: dict[Resource, int],
    mu: dict[Resource, float],
    rates: dict[Resource, int],
) -> float:
    """Estimate expected dice rolls to afford `cost` given exact 2d6 rates and maritime ports."""
    deficits: dict[Resource, int] = {}
    total_deficit = 0
    hand_liquid = 0.0
    for r in RESOURCES:
        need = cost.get(r, 0)
        have = hand[r]
        if have < need:
            d = need - have
            deficits[r] = d
            total_deficit += d
        else:
            deficits[r] = 0
            hand_liquid += (have - need) / float(rates[r])

    if total_deficit == 0:
        return 0.0

    direct_rate = sum(mu[r] for r in RESOURCES if deficits[r] > 0)
    surplus_rate = sum(mu[r] / float(rates[r]) for r in RESOURCES if deficits[r] == 0)
    total_eff_rate = direct_rate + surplus_rate

    agg_rolls = max(0.0, total_deficit - hand_liquid) / max(total_eff_rate, 0.02)
    bottleneck_rolls = 0.0
    for r in RESOURCES:
        if deficits[r] > 0:
            inflow_r = mu[r] + sum(mu[s] / float(rates[s]) for s in RESOURCES if s != r and deficits[s] == 0)
            b = max(0.0, deficits[r] - hand_liquid) / max(inflow_r, 0.02)
            if b > bottleneck_rolls:
                bottleneck_rolls = b
    return max(agg_rolls, bottleneck_rolls)


def _has_road_connected_open_spot(state: GameState, color: Color) -> bool:
    """Fast O(|roads|) check whether player currently has a legal expansion settlement vertex."""
    p = state.players[color]
    if len(p.settlements) >= MAX_SETTLEMENTS or not p.roads:
        return False
    g = state.graph
    for eid in p.roads:
        for vid in g.edge_to_vertices[eid]:
            if state.is_vertex_open_for_settlement(vid):
                return True
    return False


def playout_scale() -> float:
    """Optional playout scaling via HEXREVIEW_PLAYOUT_SCALE (default 1.0 = full Deep mode)."""
    import os

    raw = os.environ.get("HEXREVIEW_PLAYOUT_SCALE", "").strip()
    if not raw:
        return 1.0
    try:
        return max(0.08, min(4.0, float(raw)))
    except ValueError:
        return 1.0


def _scaled_playouts(base: int, minimum: int = 8) -> int:
    return max(minimum, int(round(base * playout_scale())))


def _rolls_per_vp(
    state: GameState,
    color: Color,
    hand: dict[Resource, int],
    mu: dict[Resource, float],
    rates: dict[Resource, int],
    vp_prob: float,
    *,
    include_one_time_bonuses: bool = True,
) -> float:
    """Expected rolls required to earn 1 recurring VP (and optionally one-time 2-VP bonuses)."""
    p = state.players[color]
    candidates: list[float] = []

    if p.settlements and len(p.cities) < MAX_CITIES:
        candidates.append(_expected_rolls_for_cost(BUILD_COSTS["city"], hand, mu, rates))

    has_open = _has_road_connected_open_spot(state, color)
    if has_open:
        candidates.append(_expected_rolls_for_cost(BUILD_COSTS["settlement"], hand, mu, rates))
    elif len(p.settlements) < MAX_SETTLEMENTS and len(p.roads) < MAX_ROADS:
        road_settle_cost = {
            r: BUILD_COSTS["road"].get(r, 0) + BUILD_COSTS["settlement"].get(r, 0)
            for r in RESOURCES
        }
        candidates.append(_expected_rolls_for_cost(road_settle_cost, hand, mu, rates))

    if state.dev_deck_remaining > 0 and vp_prob > 0.01:
        dev_rolls = _expected_rolls_for_cost(BUILD_COSTS["dev_card"], hand, mu, rates)
        expected_vp_per_dev = min(0.50, vp_prob + 0.08)
        candidates.append(dev_rolls / expected_vp_per_dev)

    if include_one_time_bonuses:
        # One-time 2-VP Longest Road bonus (never used as steady-state recurring VP!)
        if state.longest_road_owner != color and len(p.roads) < MAX_ROADS:
            target_lr = max(5, state.longest_road_best + 1)
            roads_needed = target_lr - p.longest_road_len
            if 0 < roads_needed <= 4 and len(p.roads) + roads_needed <= MAX_ROADS:
                free_avail = p.free_roads_remaining + p.dev_cards_known.get("road_building", 0) * 2
                paid_roads = max(0, roads_needed - free_avail)
                lr_cost = {r: n * paid_roads for r, n in BUILD_COSTS["road"].items()}
                candidates.append(max(2.0, _expected_rolls_for_cost(lr_cost, hand, mu, rates)) / 2.0)

        # One-time 2-VP Largest Army bonus (never used as steady-state recurring VP!)
        if state.largest_army_owner != color and (state.dev_deck_remaining > 0 or p.dev_cards_total > 0):
            target_la = max(3, state.largest_army_best + 1)
            knights_needed = target_la - p.knights_played
            if 0 < knights_needed <= 3:
                known_k = p.dev_cards_known.get("knight", 0)
                buy_k = max(0, knights_needed - known_k)
                if buy_k == 0:
                    candidates.append(max(1.5, float(knights_needed)) / 2.0)
                else:
                    unrevealed = state.dev_deck_remaining + sum(
                        max(0, pl.dev_cards_total - sum(pl.dev_cards_known.values()))
                        for pl in state.players.values()
                    )
                    p_knight = (
                        max(0.20, state.dev_deck_counts.get("knight", 0) / float(unrevealed))
                        if unrevealed > 0
                        else 0.0
                    )
                    if p_knight > 0:
                        la_rolls = (_expected_rolls_for_cost(BUILD_COSTS["dev_card"], hand, mu, rates) * buy_k) / p_knight
                        candidates.append(max(2.0, la_rolls) / 2.0)

    if not candidates:
        return 60.0
    return max(0.5, min(candidates))


def expected_turns_to_win(state: GameState, color: Color) -> float:
    """Finite-cap expected player-turns remaining for `color` to reach 10 VP (fallback estimator)."""
    if state.winner == color:
        return 0.0
    if state.winner is not None:
        return 1e6

    p = state.players[color]
    vp_prob = state.remaining_vp_probability()
    unknown_devs = max(0, p.dev_cards_total - sum(p.dev_cards_known.values()))
    eff_vp = state.public_vp(color) + p.vp_cards_known + unknown_devs * vp_prob
    vp_needed = max(0.0, 10.0 - eff_vp)
    if vp_needed <= 0.0:
        return 0.0

    n_seats = len(state.seat_order)
    k = (state.seat_order.index(color) - state.seat_order.index(state.active_player)) % n_seats

    hand = p.hand
    tot_cards = p.total_cards
    if tot_cards > 7 and k > 0:
        p7 = 1.0 - (30.0 / 36.0) ** k
        retain = max(0.5, 1.0 - p7 * (tot_cards // 2) / float(tot_cards))
        adj_hand: dict[Resource, int] = {r: int(round(hand[r] * retain)) for r in RESOURCES}
    else:
        adj_hand = hand

    mu_live = state.effective_production_rates(color, include_robber=True)
    mu_full = state.effective_production_rates(color, include_robber=False)
    mu = {r: 0.85 * mu_live[r] + 0.15 * mu_full[r] for r in RESOURCES}
    rates = {r: p.maritime_rate(r) for r in RESOURCES}

    # Recurring VP pace strictly excludes one-time Longest Road / Largest Army bonuses
    empty_hand: dict[Resource, int] = {r: 0 for r in RESOURCES}
    first_vp_rolls = _rolls_per_vp(state, color, adj_hand, mu, rates, vp_prob, include_one_time_bonuses=False)
    steady_rolls = _rolls_per_vp(state, color, empty_hand, mu, rates, vp_prob, include_one_time_bonuses=False)

    # Optionally credit AT MOST ONE 2-VP bonus (LR or LA) once, never repeatedly
    one_time_rolls = _rolls_per_vp(state, color, adj_hand, mu, rates, vp_prob, include_one_time_bonuses=True)
    if vp_needed <= 1.0:
        total_rolls = vp_needed * min(first_vp_rolls, one_time_rolls)
    elif vp_needed <= 2.0 and one_time_rolls < first_vp_rolls:
        total_rolls = vp_needed * one_time_rolls
    elif one_time_rolls < steady_rolls:
        # Take the one-time 2-VP bonus once, then pay recurring steady_rolls for remaining VP
        total_rolls = 2.0 * one_time_rolls + max(0.0, vp_needed - 2.0) * steady_rolls
    else:
        total_rolls = first_vp_rolls + (vp_needed - 1.0) * steady_rolls

    total_turns = (total_rolls / float(max(1, n_seats))) + 0.5 * (k / float(max(1, n_seats)))
    return max(0.05, min(500.0, total_turns))


def analytical_win_probs(state: GameState) -> dict[Color, float]:
    """Scale-invariant Weibull competing-risks 4P win probabilities summing to exactly 1.0."""
    if state.winner is not None:
        return {c: (1.0 if c == state.winner else 0.0) for c in state.seat_order}
    times = [expected_turns_to_win(state, c) for c in state.seat_order]
    weights = [max(t, 0.05) ** (-WEIBULL_BETA) for t in times]
    total = sum(weights) or 1.0
    probs = [w / total for w in weights]
    out = {c: round(p, 6) for c, p in zip(state.seat_order, probs)}
    drift = round(1.0 - sum(out.values()), 6)
    if drift != 0.0:
        lead = max(out.keys(), key=lambda c: out[c])
        out[lead] = round(out[lead] + drift, 6)
    return out


# Backwards-compatible alias
heuristic_win_probs = analytical_win_probs


def _objective_spot_metrics(
    state: GameState,
    color: Color,
    vid: int,
    round_num: int = 1,
) -> tuple[float, int, list[str], Optional[str], str]:
    """Pure probability & board-scarcity metrics for opening/expansion vertices."""
    g = state.graph
    existing_prod = state.pip_production(color)
    board_pips = g.resource_pips

    pips_total = 0
    unique_nums: dict[int, int] = {}
    res_list: list[str] = []
    scarcity_share = 0.0
    complement_bonus = 0.0
    reasons: list[str] = []

    for hid in g.vertex_to_hexes[vid]:
        h = g.hex_by_id[hid]
        if h.terrain == "desert" or h.number is None:
            continue
        p = hex_pips(h.number)
        pips_total += p
        unique_nums[h.number] = p
        res_list.append(h.terrain)
        bp = max(1, board_pips[h.terrain])
        scarcity_share += p / float(bp)
        if round_num == 2 and existing_prod[h.terrain] == 0:
            complement_bonus += p / 36.0

    # Probability of collecting at least once per roll (unique numbers avoid double-counting)
    hit_prob = sum(unique_nums.values()) / 36.0
    expected_yield = pips_total / 36.0
    unique_res = len(set(res_list))

    # Port liquidity: exact reduction in effective conversion rate on matched production
    port = g.port_by_vertex.get(vid)
    port_gain = 0.0
    if port == "3:1":
        total_rate = (sum(existing_prod.values()) + pips_total) / 36.0
        # 4:1 -> 3:1 gains (1/3 - 1/4) = 1/12 value per surplus card
        port_gain = (1.0 / 12.0) * total_rate * 10.0 + 0.12
        reasons.append("3:1 port liquidity")
    elif port is not None:
        matched_pips = existing_prod.get(port, 0) + sum(
            hex_pips(g.hex_by_id[hid].number)
            for hid in g.vertex_to_hexes[vid]
            if g.hex_by_id[hid].terrain == port
        )
        # 4:1 -> 2:1 gains (1/2 - 1/4) = 1/4 value per matched card
        port_gain = 0.25 * (matched_pips / 36.0) * 10.0 + 0.06
        reasons.append(f"2:1 {port} port")

    if unique_res == 3:
        reasons.append("3-resource coverage")
    if pips_total >= 11:
        reasons.append(f"{pips_total}/36 roll yield")
    elif pips_total >= 8:
        reasons.append(f"{pips_total}/36 pips")

    # Dimensionless objective score for pre-ranking before CRN simulation
    score = (
        expected_yield * 10.0
        + hit_prob * 4.0
        + scarcity_share * 3.0
        + complement_bonus * 6.0
        + unique_res * 0.45
        + port_gain
    )
    if not reasons:
        reasons.append(f"{pips_total} pips across {', '.join(sorted(set(res_list)))}")

    return score, pips_total, sorted(set(res_list)), port, ", ".join(reasons[:3])


def _score_vertex_spot(state: GameState, color: Color, vid: int) -> float:
    return _objective_spot_metrics(state, color, vid, round_num=2)[0]


def _reason_without_pips(reason: str, resources: list[str]) -> str:
    """Drop pip restatements ("10/36 pips", "12/36 roll yield", "9 pips across …") from a
    candidate reason, since the note already states the pip count. Falls back to the
    resource list so the note never ends up empty."""
    if " pips across " in reason:
        return ", ".join(resources) if resources else "balanced production"
    parts = [p.strip() for p in reason.split(",")]
    kept = [
        p for p in parts
        if p and "/36" not in p and not p.split(" ", 1)[0].isdigit()
    ]
    if kept:
        return ", ".join(kept)
    return ", ".join(resources) if resources else "balanced production"


def _smart_discard(state: GameState, color: Color) -> None:
    """Discard surplus cards least useful for the player's nearest legal build (no random loss)."""
    p = state.players[color]
    tot = p.total_cards
    if tot <= 7:
        return
    to_drop = tot // 2
    # Determine target build to protect
    target_cost: dict[Resource, int] = {}
    if p.settlements and len(p.cities) < MAX_CITIES:
        target_cost = BUILD_COSTS["city"]
    elif _has_road_connected_open_spot(state, color):
        target_cost = BUILD_COSTS["settlement"]
    elif state.dev_deck_remaining > 0:
        target_cost = BUILD_COSTS["dev_card"]
    else:
        target_cost = BUILD_COSTS["road"]

    for _ in range(to_drop):
        # Drop resource with largest surplus above target_cost first
        avail = [r for r in RESOURCES if p.hand[r] > 0]
        if not avail:
            break
        drop_r = max(avail, key=lambda r: (p.hand[r] - target_cost.get(r, 0), p.hand[r]))
        p.hand[drop_r] -= 1
        state.bank[drop_r] += 1


def _pick_robber_target(state: GameState, actor: Color) -> Optional[tuple[int, Optional[Color]]]:
    """Target opponent with lowest expected_turns_to_win on their highest-pip hex."""
    targets = state.legal_robber_targets(actor)
    if not targets:
        return None
    # Fast threat score per opponent (no 54-vertex scan)
    opp_threat: dict[Color, float] = {}
    for c in state.seat_order:
        if c == actor:
            continue
        p = state.players[c]
        eff_vp = state.public_vp(c) + p.vp_cards_known + 0.2 * max(0, p.dev_cards_total - sum(p.dev_cards_known.values()))
        rate_sum = sum(state.effective_production_rates(c, include_robber=False).values())
        opp_threat[c] = eff_vp * 2.0 + rate_sum * 4.0

    def score_target(t: tuple[int, Optional[Color]]) -> float:
        hid, vic = t
        if vic is None:
            return -1.0
        h = state.graph.hex_by_id[hid]
        pips = hex_pips(h.number)
        own_hit = 0.0
        vic_hit = 0.0
        for vid in state.graph.hex_to_vertices[hid]:
            occ = state.vertex_owner.get(vid)
            if occ is None:
                continue
            mult = 2.0 if occ[1] == "c" else 1.0
            if occ[0] == actor:
                own_hit += mult * pips
            elif occ[0] == vic:
                vic_hit += mult * pips
        return opp_threat.get(vic, 0.0) + vic_hit * 0.6 - own_hit * 1.1

    return max(targets, key=score_target)


def _steal_weighted_random(state: GameState, thief: Color, victim: Color, rng: random.Random) -> Optional[Resource]:
    vh = state.players[victim].hand
    pool = [r for r in RESOURCES for _ in range(vh[r])]
    if not pool:
        return None
    res = rng.choice(pool)
    vh[res] -= 1
    state.players[thief].hand[res] += 1
    return res


def _rollout_turn(state: GameState, rng: random.Random, *, skip_roll: bool = False) -> None:
    """Execute one deterministic, coin-flip-free main-phase rollout turn."""
    actor = state.active_player
    p = state.players[actor]

    # Opportunistic known dev card play before/during turn
    if not p.played_dev_this_turn:
        if p.dev_cards_known.get("knight", 0) > 0:
            rob_h = state.robber_hex
            is_robbed = any(
                (occ := state.vertex_owner.get(v)) is not None and occ[0] == actor
                for v in state.graph.hex_to_vertices[rob_h]
            )
            contesting_army = state.largest_army_owner != actor and p.knights_played >= 1
            if is_robbed or contesting_army:
                best_t = _pick_robber_target(state, actor)
                if best_t is not None:
                    hid, vic = best_t
                    state.apply_action_dict(actor, {"kind": "play_knight", "hex_id": hid, "victim": vic, "resource": None})
                    if vic is not None:
                        _steal_weighted_random(state, actor, vic, rng)
                    p.played_dev_this_turn = True
        elif p.dev_cards_known.get("road_building", 0) > 0 and len(p.roads) < MAX_ROADS:
            p.dev_cards_known["road_building"] -= 1
            if p.dev_cards_total > 0:
                p.dev_cards_total -= 1
            p.played_dev_this_turn = True
            for _ in range(2):
                legal_r = state.legal_roads(actor)
                if not legal_r:
                    break
                best_r = max(
                    legal_r,
                    key=lambda eid: max(
                        (_score_vertex_spot(state, actor, v) if state.is_vertex_open_for_settlement(v) else 0.0)
                        for v in state.graph.edge_to_vertices[eid]
                    ),
                )
                state.apply_action_dict(actor, {"kind": "build_road", "edge_id": best_r, "free": True})
        elif p.dev_cards_known.get("year_of_plenty", 0) > 0:
            # Take up to 2 cards that best complete a city or settlement
            p.dev_cards_known["year_of_plenty"] -= 1
            if p.dev_cards_total > 0:
                p.dev_cards_total -= 1
            p.played_dev_this_turn = True
            goal = BUILD_COSTS["city"] if (p.settlements and len(p.cities) < MAX_CITIES) else BUILD_COSTS["settlement"]
            for _ in range(2):
                need = [r for r in RESOURCES if p.hand[r] < goal.get(r, 0) and state.bank[r] > 0]
                pick = need[0] if need else next((r for r in ("ore", "wheat", "brick", "wood", "sheep") if state.bank[r] > 0), None)
                if pick is not None:
                    state.bank[pick] -= 1
                    p.hand[pick] += 1
        elif p.dev_cards_known.get("monopoly", 0) > 0:
            p.dev_cards_known["monopoly"] -= 1
            if p.dev_cards_total > 0:
                p.dev_cards_total -= 1
            p.played_dev_this_turn = True
            best_res = max(
                RESOURCES,
                key=lambda r: sum(state.players[c].hand[r] for c in state.seat_order if c != actor),
            )
            gained = 0
            for c in state.seat_order:
                if c != actor:
                    gained += state.players[c].hand[best_res]
                    state.players[c].hand[best_res] = 0
            p.hand[best_res] += gained

    # Roll 2d6 (skipped when finishing an already-rolled main phase)
    if not skip_roll:
        roll = rng.choice(DICE_OUTCOMES)
        if roll == 7:
            for c in state.seat_order:
                _smart_discard(state, c)
            best_t = _pick_robber_target(state, actor)
            if best_t is not None:
                hid, vic = best_t
                state.robber_hex = hid
                if vic is not None:
                    _steal_weighted_random(state, actor, vic, rng)
        else:
            state.distribute_roll(roll)

    # Deterministic build & exact maritime conversion loop (up to 3 actions)
    for _ in range(3):
        if state.phase == "game_over":
            return
        acted = False
        legal_c = state.legal_cities(actor) if p.can_afford("city") else []
        legal_s = state.legal_settlements(actor) if p.can_afford("settlement") else []
        has_open_spot = _has_road_connected_open_spot(state, actor)
        contesting_army = state.largest_army_owner != actor and p.knights_played >= 1

        if legal_c:
            best_v = max(
                legal_c,
                key=lambda v: sum(
                    hex_pips(state.graph.hex_by_id[h].number) for h in state.graph.vertex_to_hexes[v]
                ),
            )
            state.apply_action_dict(actor, {"kind": "build_city", "vertex_id": best_v})
            acted = True
        elif legal_s:
            best_v = max(legal_s, key=lambda v: _score_vertex_spot(state, actor, v))
            state.apply_action_dict(actor, {"kind": "build_settlement", "vertex_id": best_v})
            acted = True
        elif (
            p.can_afford("dev_card")
            and state.dev_deck_remaining > 0
            and (not has_open_spot or contesting_army or state.public_vp(actor) >= 5)
        ):
            deck_items = [k for k, v in state.dev_deck_counts.items() for _ in range(max(0, v))]
            card = rng.choice(deck_items) if deck_items else "knight"
            state.apply_action_dict(actor, {"kind": "buy_dev_card", "card": card})
            acted = True
        elif (
            p.can_afford("road")
            and state.legal_roads(actor)
            and (not has_open_spot or (state.longest_road_owner != actor and p.longest_road_len >= 3))
        ):
            legal_r = state.legal_roads(actor)
            best_r = max(
                legal_r,
                key=lambda eid: max(
                    (_score_vertex_spot(state, actor, v) if state.is_vertex_open_for_settlement(v) else 0.0)
                    for v in state.graph.edge_to_vertices[eid]
                ),
            )
            state.apply_action_dict(actor, {"kind": "build_road", "edge_id": best_r})
            acted = True
        else:
            # Exact maritime trade whenever surplus at port rate unlocks a build immediately
            for give_r in RESOURCES:
                rate = p.maritime_rate(give_r)
                if p.hand[give_r] < rate:
                    continue
                for target_build in ("city", "settlement", "dev_card"):
                    if target_build == "city" and not (p.settlements and len(p.cities) < MAX_CITIES):
                        continue
                    if target_build == "settlement" and not has_open_spot:
                        continue
                    if target_build == "dev_card" and state.dev_deck_remaining <= 0:
                        continue
                    cost = BUILD_COSTS[target_build]
                    missing = [r for r, need in cost.items() if p.hand[r] < need]
                    if len(missing) == 1:
                        need_r = missing[0]
                        if need_r != give_r and p.hand[give_r] - rate >= cost.get(give_r, 0) and state.bank[need_r] > 0:
                            state.apply_action_dict(
                                actor,
                                {
                                    "kind": "maritime_trade",
                                    "give_resource": give_r,
                                    "give_count": rate,
                                    "receive_resource": need_r,
                                },
                            )
                            acted = True
                            break
                if acted:
                    break
        if not acted:
            break

    state.apply_action_dict(actor, {"kind": "end_turn"})


def evaluate_win_probs(
    state: GameState,
    belief_hands: Optional[dict[Color, dict[Resource, int]]] = None,
    beliefs: Optional["PublicBeliefTracker"] = None,
    rollouts: int = 10,
    horizon_turns: int = 24,
    seed: int = 0,
) -> dict[Color, float]:
    """Unbiased Bayesian CRN Monte Carlo win probabilities (pure Law of Iterated Expectations)."""
    if state.winner is not None:
        return {c: (1.0 if c == state.winner else 0.0) for c in state.seat_order}

    base_state = state.clone()
    if belief_hands is not None:
        for c, h in belief_hands.items():
            base_state.players[c].hand = h.copy()

    if state.phase == "setup":
        picks_done = sum(base_state.setup_settlements_placed.values())
        if picks_done < 2 * len(base_state.seat_order):
            _complete_snake_draft(base_state, base_state.seat_order, picks_done)
        if rollouts <= 0:
            return analytical_win_probs(base_state)
    elif rollouts <= 0:
        return analytical_win_probs(base_state)

    accum: dict[Color, float] = {c: 0.0 for c in base_state.seat_order}
    for i in range(rollouts):
        rng_world = random.Random(seed * 1009 + i * 37)
        sim = base_state.clone()
        if beliefs is not None:
            sampled = beliefs.sample_hands(rng_world)
            for c, h in sampled.items():
                if c != beliefs.pov_color:
                    sim.players[c].hand = h
        for _ in range(horizon_turns):
            if sim.phase == "game_over":
                break
            _rollout_turn(sim, rng_world)
        if sim.winner is not None:
            for c in sim.seat_order:
                accum[c] += 1.0 if c == sim.winner else 0.0
        else:
            term = analytical_win_probs(sim)
            for c in sim.seat_order:
                accum[c] += term[c]

    total = sum(accum.values()) or 1.0
    normalized = {c: round(accum[c] / total, 6) for c in base_state.seat_order}
    diff = round(1.0 - sum(normalized.values()), 6)
    if diff != 0.0:
        lead = max(normalized.keys(), key=lambda c: normalized[c])
        normalized[lead] = round(normalized[lead] + diff, 6)
    return normalized


def grade_from_delta(
    delta: float,
    *,
    se: Optional[float] = None,
    within_noise: bool = False,
    played_is_best: bool = False,
) -> str:
    """Map actual - best win probability delta to letter grade with statistical noise protection."""
    if played_is_best or delta >= -0.008:
        return "A+"
    if within_noise or (se is not None and se > 0 and abs(delta) < 1.96 * se):
        return "A+" if delta >= -0.015 else "A"
    if delta >= -0.025:
        return "A"
    if delta >= -0.045:
        return "B+"
    if delta >= -0.070:
        return "B"
    if delta >= -0.105:
        return "C"
    if delta >= -0.150:
        return "D"
    return "F"


def _best_road_edge(state: GameState, color: Color, vid: int) -> int:
    legal = state.legal_setup_roads(vid)
    if not legal:
        return state.graph.vertex_to_edges[vid][0]

    g = state.graph
    vid_neighbors = set(g.vertex_to_vertices[vid])

    def is_open_after_vid(target: int) -> bool:
        if target == vid or target in vid_neighbors:
            return False
        return state.is_vertex_open_for_settlement(target)

    def edge_val(eid: int) -> float:
        v1, v2 = g.edge_to_vertices[eid]
        other = v2 if v1 == vid else v1
        occ_other = state.vertex_owner.get(other)
        if occ_other is not None and occ_other[0] != color:
            return -100.0

        open_1hop = 0
        best_1hop = 0.0
        open_2hop = 0
        best_2hop = 0.0

        for nxt in g.vertex_to_vertices[other]:
            if nxt == vid:
                continue
            if is_open_after_vid(nxt):
                open_1hop += 1
                s = _objective_spot_metrics(state, color, nxt, round_num=2)[0]
                if nxt in g.port_by_vertex:
                    s += 1.5
                if s > best_1hop:
                    best_1hop = s

            occ_nxt = state.vertex_owner.get(nxt)
            if occ_nxt is not None and occ_nxt[0] != color:
                continue
            for nxt2 in g.vertex_to_vertices[nxt]:
                if nxt2 == vid or nxt2 == other:
                    continue
                if is_open_after_vid(nxt2):
                    open_2hop += 1
                    s2 = _objective_spot_metrics(state, color, nxt2, round_num=2)[0]
                    if nxt2 in g.port_by_vertex:
                        s2 += 1.0
                    if s2 > best_2hop:
                        best_2hop = s2

        if open_1hop == 0 and open_2hop == 0:
            return -50.0

        crowding = sum(
            1 for nbr in g.vertex_to_vertices[other] if nbr != vid and nbr in state.vertex_owner
        )
        return (
            best_1hop
            + 0.35 * best_2hop
            + 0.6 * open_1hop
            + 0.15 * min(open_2hop, 3)
            - 2.0 * crowding
            - (3.5 if open_1hop == 0 else 0.0)
        )

    return max(legal, key=edge_val)


def _complete_snake_draft(sim: GameState, seat_order: list[Color], picks_done: int) -> None:
    """Complete remaining snake-draft setup picks deterministically before CRN rollout."""
    snake = seat_order + list(reversed(seat_order))
    for p_idx in range(picks_done, len(snake)):
        actor = snake[p_idx]
        rnd = 1 if p_idx < len(seat_order) else 2
        legal_v = sim.legal_setup_settlements()
        if not legal_v:
            break
        best_v = max(legal_v, key=lambda v: _objective_spot_metrics(sim, actor, v, rnd)[0])
        p = sim.players[actor]
        p.settlements.add(best_v)
        sim.vertex_owner[best_v] = (actor, "s")
        sim.setup_settlements_placed[actor] += 1
        port = sim.graph.port_by_vertex.get(best_v)
        if port is not None:
            p.ports.add(port)
        if rnd == 2:
            for hid in sim.graph.vertex_to_hexes[best_v]:
                h = sim.graph.hex_by_id[hid]
                if h.terrain != "desert":
                    sim._take_from_bank(actor, h.terrain, 1)
        best_e = _best_road_edge(sim, actor, best_v)
        p.roads.add(best_e)
        sim.edge_owner[best_e] = actor
        sim.setup_roads_placed[actor] += 1
    sim.phase = "main"
    sim.active_player = seat_order[0]


def _vertex_board_facts(graph: BoardGraph, vid: int) -> tuple[int, list[str], Optional[str], str]:
    """Pure factual board metadata for a vertex (no heuristic scoring)."""
    pips_total = 0
    res_set: set[str] = set()
    for hid in graph.vertex_to_hexes[vid]:
        h = graph.hex_by_id[hid]
        if h.terrain == "desert" or h.number is None:
            continue
        pips_total += hex_pips(h.number)
        res_set.add(h.terrain)
    resources = sorted(res_set)
    port = graph.port_by_vertex.get(vid)
    parts: list[str] = []
    if port == "3:1":
        parts.append("3:1 port")
    elif port is not None:
        parts.append(f"2:1 {port} port")
    if len(resources) == 3:
        parts.append("3-resource spot")
    elif resources:
        parts.append("/".join(resources))
    reason = ", ".join(parts) if parts else "coastal spot"
    return pips_total, resources, port, reason


def grade_opening_placements_with_timeline(
    trace: MatchTrace,
    graph: BoardGraph,
    progress_cb: Optional[object] = None,
) -> tuple[list[PlacementGrade], dict[int, dict[Color, float]], int]:
    """Evaluate all 8 snake-draft placements via CAE Deep-mode Successive Halving (or Python fallback).

    Returns `(grades, draft_timeline_win_probs_by_turn, total_playouts)`.
    """
    from .cae_adapter import board_to_cae_json, build_cae_state_and_known, get_cae_engine

    seat_order = [p.color for p in sorted(trace.players, key=lambda x: x.seat_index)]
    state = GameState(graph, seat_order=seat_order)
    events = trace.events

    cae = get_cae_engine()
    if cae is not None:
        topo = cae.topology_map(graph)
        board_j = board_to_cae_json(graph, topo)
        picks_req: list[dict] = []
        pick_meta: list[dict] = []
        full_snake = [0, 1, 2, 3, 3, 2, 1, 0]
        seat_idx = {c: idx for idx, c in enumerate(seat_order)}

        pick_index = 0
        i = 0
        while i < len(events):
            ev = events[i]
            if ev.type == "setup_settlement":
                actor = ev.actor
                chosen_v = ev.vertex_id
                round_num = ev.round_num
                chosen_road = -1
                if i + 1 < len(events) and events[i + 1].type == "setup_road" and events[i + 1].actor == actor:
                    chosen_road = events[i + 1].edge_id

                # Exact remaining snake queue starting from this actor
                rem_queue = full_snake[pick_index:] if pick_index < len(full_snake) else [seat_idx[actor]]
                if rem_queue and rem_queue[0] != seat_idx[actor]:
                    rem_queue = [seat_idx[actor]] + rem_queue[1:]
                snap, _ = build_cae_state_and_known(
                    state,
                    None,
                    trace.pov_color,
                    topo,
                    {},
                    phase="setup",
                    setup_queue_remaining=rem_queue,
                    setup_waiting_for_road=False,
                    active_seat_override=seat_idx[actor],
                )
                picks_req.append(
                    {
                        "pick_index": pick_index,
                        "before_state": snap,
                        "played_node": topo.hr_to_cae_node[chosen_v],
                        "played_edge": topo.hr_to_cae_edge[chosen_road] if chosen_road in topo.hr_to_cae_edge else -1,
                    }
                )
                pick_meta.append(
                    {
                        "pick_index": pick_index,
                        "round_num": round_num,
                        "turn": ev.turn,
                        "actor": actor,
                        "chosen_v": chosen_v,
                        "chosen_road": chosen_road,
                    }
                )
                pick_index += 1

            if ev.type in ("setup_settlement", "setup_road"):
                state.apply_event(ev, strict=False)
            elif ev.type == "roll_dice":
                break
            i += 1

        if not picks_req:
            return [], {}, 0

        cae_results = cae.review_opening(
            {
                "board": board_j,
                "picks": picks_req,
                "first_playouts": _scaled_playouts(48, minimum=16),
                "finalists": 4,
                "confirm_playouts": _scaled_playouts(600, minimum=80),
                "road_playouts": _scaled_playouts(400, minimum=60),
                "seed": 101,
            },
            progress_cb=progress_cb,  # type: ignore[arg-type]
        )

        grades: list[PlacementGrade] = []
        draft_probs: dict[int, dict[Color, float]] = {}
        total_playouts = 0

        for meta, res in zip(pick_meta, cae_results):
            if isinstance(res.get("error"), str) or "played_win_prob" not in res:
                continue
            actor: Color = meta["actor"]
            chosen_v: int = meta["chosen_v"]
            chosen_road: int = meta["chosen_road"]
            pips, resources, _, _ = _vertex_board_facts(graph, chosen_v)

            played_wp = float(res["played_win_prob"])
            best_wp = float(res["best_win_prob"])
            actual_delta = round(played_wp - best_wp, 4)
            se = round(float(res.get("error", 0.0)), 4)
            played_is_best = bool(res.get("played_is_best", False)) or (actual_delta >= 0.0)
            within_noise = False if played_is_best else bool(res.get("within_noise", False))
            if played_is_best:
                actual_delta = 0.0
            total_playouts += int(res.get("playouts", 0))

            raw_tl = res.get("timeline_win_probs") or [0.25] * len(seat_order)
            tl_map = {c: round(float(raw_tl[idx]), 6) for idx, c in enumerate(seat_order)}
            drift = round(1.0 - sum(tl_map.values()), 6)
            if drift != 0.0:
                lead = max(tl_map, key=lambda c: tl_map[c])
                tl_map[lead] = round(tl_map[lead] + drift, 6)
            draft_probs[int(meta["turn"])] = tl_map

            rc = res.get("road_check") or {}
            best_road_hr: Optional[int] = None
            road_note: Optional[str] = None
            if rc.get("best_edge", -1) in topo.cae_to_hr_edge:
                best_road_hr = topo.cae_to_hr_edge[int(rc["best_edge"])]
                if chosen_road < 0:
                    chosen_road = best_road_hr
                r_loss = float(rc.get("loss", 0.0))
                r_err = float(rc.get("error", 0.0))
                r_noise = bool(rc.get("within_noise", True))
                if not r_noise and best_road_hr != chosen_road and r_loss >= 0.02:
                    road_note = (
                        f"Road direction: E{best_road_hr} gained +{r_loss*100:.1f}% (±{r_err*100:.1f}% SE) "
                        f"over E{chosen_road} in paired playouts."
                    )

            top_alts: list[PlacementCandidate] = []
            for alt in res.get("top_alternatives", []):
                c_node = int(alt["node"])
                if c_node not in topo.cae_to_hr_node:
                    continue
                vid = topo.cae_to_hr_node[c_node]
                c_edge = int(alt.get("road_edge", -1))
                reid = topo.cae_to_hr_edge[c_edge] if c_edge in topo.cae_to_hr_edge else (
                    chosen_road if vid == chosen_v else (graph.vertex_to_edges[vid][0] if graph.vertex_to_edges[vid] else 0)
                )
                a_pips, a_res, a_port, a_reason = _vertex_board_facts(graph, vid)
                alt_p = float(alt["win_prob"])
                top_alts.append(
                    PlacementCandidate(
                        vertex_id=vid,
                        road_edge_id=reid,
                        score=round(alt_p * 100.0, 1),
                        win_prob=round(alt_p, 4),
                        win_prob_delta=round(alt_p - played_wp, 4),
                        pips=a_pips,
                        resources=a_res,
                        port_type=a_port,  # type: ignore[arg-type]
                        reason=a_reason,
                    )
                )

            best_node_hr = topo.cae_to_hr_node.get(int(res["best_node"]), chosen_v)
            best_pips, _, _, _ = _vertex_board_facts(graph, best_node_hr)
            letter = grade_from_delta(actual_delta, se=se, within_noise=within_noise, played_is_best=played_is_best)

            if played_is_best:
                note = f"Engine top pick: V{chosen_v} ({pips} pips) at {played_wp*100:.1f}% confirmed win rate."
            elif within_noise:
                note = (
                    f"Played V{chosen_v} ({pips} pips) at {played_wp*100:.1f}% — statistically tied with "
                    f"engine top pick V{best_node_hr} ({best_wp*100:.1f}%, ±{se*100:.1f}% SE)."
                )
            else:
                note = (
                    f"Played V{chosen_v} ({pips} pips) at {played_wp*100:.1f}% win rate. "
                    f"Engine preferred V{best_node_hr} ({best_pips} pips) at {best_wp*100:.1f}% "
                    f"(+{abs(actual_delta)*100:.1f}% ± {se*100:.1f}% SE)."
                )
            if road_note:
                note = f"{note} {road_note}"

            grades.append(
                PlacementGrade(
                    pick_index=int(meta["pick_index"]),
                    round_num=int(meta["round_num"]),
                    turn=int(meta["turn"]),
                    player=actor,
                    vertex_id=chosen_v,
                    road_edge_id=max(0, chosen_road),
                    is_pov=(actor == trace.pov_color),
                    grade=letter,
                    score=round(played_wp * 100.0, 1),
                    win_prob=round(played_wp, 4),
                    win_prob_delta=actual_delta,
                    win_prob_se=se,
                    within_noise=within_noise,
                    best_road_edge_id=best_road_hr,
                    road_note=road_note,
                    pips=pips,
                    resources=resources,
                    top_alternatives=top_alts[:3],
                    note=note,
                )
            )
        return grades, draft_probs, total_playouts

    # --- Pure-Python fallback (only when native C++20 engine is unavailable or disabled) ---
    grades = []
    draft_probs = {}
    pick_index = 0
    i = 0
    while i < len(events):
        ev = events[i]
        if ev.type == "setup_settlement":
            actor = ev.actor
            chosen_v = ev.vertex_id
            round_num = ev.round_num
            chosen_road = _best_road_edge(state, actor, chosen_v)
            if i + 1 < len(events) and events[i + 1].type == "setup_road" and events[i + 1].actor == actor:
                chosen_road = events[i + 1].edge_id

            meta_by_vid: dict[int, tuple[float, int, list[str], Optional[str], str]] = {}
            for vid in state.legal_setup_settlements():
                meta_by_vid[vid] = _objective_spot_metrics(state, actor, vid, round_num)
            ranked_vids = sorted(meta_by_vid.keys(), key=lambda v: meta_by_vid[v][0], reverse=True)

            cand_vids = list(ranked_vids[:4])
            if chosen_v not in cand_vids and chosen_v in meta_by_vid:
                cand_vids.append(chosen_v)

            seed = 700 + pick_index * 31
            sim_probs: dict[int, float] = {}
            sim_full_probs: dict[int, dict[Color, float]] = {}
            cand_roads: dict[int, int] = {}
            for vid in cand_vids:
                sim = state.clone()
                p = sim.players[actor]
                p.settlements.add(vid)
                sim.vertex_owner[vid] = (actor, "s")
                sim.setup_settlements_placed[actor] += 1
                port = sim.graph.port_by_vertex.get(vid)
                if port is not None:
                    p.ports.add(port)
                if round_num == 2:
                    for hid in sim.graph.vertex_to_hexes[vid]:
                        h = sim.graph.hex_by_id[hid]
                        if h.terrain != "desert":
                            sim._take_from_bank(actor, h.terrain, 1)
                r_eid = chosen_road if vid == chosen_v else _best_road_edge(sim, actor, vid)
                cand_roads[vid] = r_eid
                p.roads.add(r_eid)
                sim.edge_owner[r_eid] = actor
                sim.setup_roads_placed[actor] += 1

                _complete_snake_draft(sim, seat_order, pick_index + 1)
                probs = evaluate_win_probs(sim, rollouts=8, horizon_turns=28, seed=seed)
                sim_probs[vid] = probs[actor]
                sim_full_probs[vid] = probs

            cand_vids.sort(key=lambda v: sim_probs[v], reverse=True)
            best_v = cand_vids[0]
            best_p = sim_probs[best_v]
            actual_p = sim_probs.get(chosen_v, best_p)
            actual_delta = round(actual_p - best_p, 4)
            draft_probs[ev.turn] = sim_full_probs.get(chosen_v, sim_full_probs[best_v])

            actual_sc, actual_pips, actual_res, _, actual_reason = meta_by_vid.get(
                chosen_v, (0.0, 0, [], None, "placed vertex")
            )

            top_alts = []
            for vid in cand_vids[:3]:
                sc, pips, res, port, reason = meta_by_vid[vid]
                alt_p = sim_probs[vid]
                alt_delta = round(alt_p - actual_p, 4)
                top_alts.append(
                    PlacementCandidate(
                        vertex_id=vid,
                        road_edge_id=cand_roads[vid],
                        score=round(sc, 2),
                        win_prob=round(alt_p, 4),
                        win_prob_delta=alt_delta,
                        pips=pips,
                        resources=res,
                        port_type=port,  # type: ignore[arg-type]
                        reason=reason,
                    )
                )

            is_pov = actor == trace.pov_color
            letter = grade_from_delta(actual_delta)
            actual_why = _reason_without_pips(actual_reason, actual_res)
            if abs(actual_delta) <= 0.008:
                note = (
                    f"Top-tier pick: V{chosen_v} ({actual_pips} pips; {actual_why}) "
                    f"at {actual_p*100:.1f}% simulated win rate."
                )
            else:
                best_alt = top_alts[0]
                best_why = _reason_without_pips(best_alt.reason, best_alt.resources)
                note = (
                    f"Played V{chosen_v} ({actual_pips} pips; {actual_why}) at {actual_p*100:.1f}% win rate. "
                    f"Engine preferred V{best_alt.vertex_id} ({best_alt.pips} pips; {best_why}), "
                    f"+{abs(actual_delta)*100:.1f}% win equity."
                )

            grades.append(
                PlacementGrade(
                    pick_index=pick_index,
                    round_num=round_num,
                    turn=ev.turn,
                    player=actor,
                    vertex_id=chosen_v,
                    road_edge_id=chosen_road,
                    is_pov=is_pov,
                    grade=letter,
                    score=round(actual_sc, 2),
                    win_prob=round(actual_p, 4),
                    win_prob_delta=actual_delta,
                    pips=actual_pips,
                    resources=actual_res,
                    top_alternatives=top_alts,
                    note=note,
                )
            )
            pick_index += 1

        if ev.type in ("setup_settlement", "setup_road"):
            state.apply_event(ev, strict=False)
        elif ev.type == "roll_dice":
            break
        i += 1

    return grades, draft_probs, 0


def grade_opening_placements(trace: MatchTrace, graph: BoardGraph) -> list[PlacementGrade]:
    """Evaluate all 8 snake-draft placements."""
    grades, _, _ = grade_opening_placements_with_timeline(trace, graph)
    return grades


def evaluate_turn_alternatives(
    state_before_actions: GameState,
    state_after_turn: GameState,
    actual_probs: dict[Color, float],
    pov_color: Color,
    seed: int = 0,
    actual_events: Optional[list] = None,
    beliefs: Optional["PublicBeliefTracker"] = None,
) -> list[AlternativeMove]:
    """Fallback pure-Python turn alternative enumerator (fixed end_turn phase parity)."""
    if state_before_actions.phase != "main":
        return []

    p = state_before_actions.players[pov_color]
    candidates: list[tuple[str, str, dict, list[HighlightTarget]]] = []

    if p.can_afford("settlement"):
        legal_s = state_before_actions.legal_settlements(pov_color)
        legal_s.sort(key=lambda v: _score_vertex_spot(state_before_actions, pov_color, v), reverse=True)
        for vid in legal_s[:2]:
            candidates.append(
                (
                    f"alt_settle_{vid}",
                    f"Build settlement (V{vid})",
                    {"kind": "build_settlement", "vertex_id": vid},
                    [HighlightTarget(kind="vertex", vertex_id=vid, label=f"Settlement V{vid}")],
                )
            )

    if p.can_afford("city"):
        legal_c = state_before_actions.legal_cities(pov_color)
        legal_c.sort(
            key=lambda v: sum(
                hex_pips(state_before_actions.graph.hex_by_id[h].number)
                for h in state_before_actions.graph.vertex_to_hexes[v]
            ),
            reverse=True,
        )
        for vid in legal_c[:2]:
            candidates.append(
                (
                    f"alt_city_{vid}",
                    f"Upgrade city (V{vid})",
                    {"kind": "build_city", "vertex_id": vid},
                    [HighlightTarget(kind="vertex", vertex_id=vid, label=f"City V{vid}")],
                )
            )

    if p.can_afford("dev_card") and state_before_actions.dev_deck_remaining > 0:
        candidates.append(
            (
                "alt_dev",
                "Buy development card",
                {"kind": "buy_dev_card", "card": None},
                [],
            )
        )

    if p.can_afford("road"):
        legal_r = state_before_actions.legal_roads(pov_color)
        legal_r.sort(
            key=lambda eid: max(
                (
                    _score_vertex_spot(state_before_actions, pov_color, v)
                    if state_before_actions.is_vertex_open_for_settlement(v)
                    else 0.0
                )
                for v in state_before_actions.graph.edge_to_vertices[eid]
            ),
            reverse=True,
        )
        for eid in legal_r[:2]:
            candidates.append(
                (
                    f"alt_road_{eid}",
                    f"Build road (E{eid})",
                    {"kind": "build_road", "edge_id": eid},
                    [HighlightTarget(kind="edge", edge_id=eid, label=f"Road E{eid}")],
                )
            )

    candidates.append(("alt_hold", "Hold cards & end turn", {"kind": "hold"}, []))

    actual_build_keys: set[str] = set()
    if actual_events:
        for e in actual_events:
            if getattr(e, "type", None) == "build_settlement":
                actual_build_keys.add(f"alt_settle_{e.vertex_id}")
            elif getattr(e, "type", None) == "build_city":
                actual_build_keys.add(f"alt_city_{e.vertex_id}")
            elif getattr(e, "type", None) == "build_road":
                actual_build_keys.add(f"alt_road_{e.edge_id}")
            elif getattr(e, "type", None) == "buy_dev_card":
                actual_build_keys.add("alt_dev")

    base_p = actual_probs[pov_color]
    results: list[AlternativeMove] = []
    for cid, label, action_dict, highlights in candidates:
        if cid in actual_build_keys:
            continue
        sim = state_before_actions.clone()
        if action_dict["kind"] != "hold":
            sim.apply_action_dict(pov_color, action_dict, strict=False)
        # End POV's turn to match `state_after_turn` (prevents free-extra-turn bug!)
        if sim.phase != "game_over" and sim.active_player == pov_color:
            sim.apply_action_dict(pov_color, {"kind": "end_turn"}, strict=False)
        probs = evaluate_win_probs(sim, beliefs=beliefs, rollouts=8, horizon_turns=24, seed=seed)
        alt_p = probs[pov_color]
        delta = round(alt_p - base_p, 4)
        desc = _describe_alt(action_dict, sim, pov_color)
        results.append(
            AlternativeMove(
                id=cid,
                label=label,
                action_type=action_dict["kind"],
                description=desc,
                win_prob=round(alt_p, 4),
                win_prob_delta=delta,
                highlights=highlights,
            )
        )

    results.sort(key=lambda a: a.win_prob, reverse=True)
    return results[:3]


def _describe_alt(action_dict: dict, sim_after: GameState, color: Color) -> str:
    kind = action_dict["kind"]
    if kind == "build_city":
        return f"Doubles production at vertex {action_dict['vertex_id']} and brings public VP to {sim_after.public_vp(color)}."
    if kind == "build_settlement":
        return f"Expands to vertex {action_dict['vertex_id']}, adding VP and diversifying income."
    if kind == "buy_dev_card":
        vp_p = sim_after.remaining_vp_probability() * 100
        return f"Cycles sheep/wheat/ore into a dev card ({vp_p:.0f}% remaining VP chance) while reducing 7-out risk."
    if kind == "build_road":
        return f"Extends road network on edge {action_dict['edge_id']} toward expansion or Longest Road."
    return "Preserves resource flexibility without committing cards right now."


def compute_dice_luck(trace: MatchTrace, graph: BoardGraph) -> LuckStats:
    """Compute unbiased dice distribution (2..12) and robber-aware expected vs actual card gains."""
    seat_order = [p.color for p in sorted(trace.players, key=lambda x: x.seat_index)]
    name_map = {p.color: p.name for p in trace.players}
    state = GameState(graph, seat_order=seat_order)

    roll_counts: dict[int, int] = {n: 0 for n in range(2, 13)}
    expected_by_player: dict[Color, dict[Resource, float]] = {
        c: {r: 0.0 for r in RESOURCES} for c in seat_order
    }
    actual_by_player: dict[Color, dict[Resource, int]] = {
        c: {r: 0 for r in RESOURCES} for c in seat_order
    }
    seven_losses: dict[Color, int] = {c: 0 for c in seat_order}
    total_rolls = 0

    for ev in trace.events:
        if ev.type == "roll_dice":
            total_rolls += 1
            roll_counts[ev.total] += 1
            # Robber-aware expectation: skip currently blocked hex so E[actual - expected] == 0
            for h in graph.hexes:
                if h.id == state.robber_hex or h.terrain == "desert" or h.number is None:
                    continue
                prob = DICE_PROB[h.number]
                for vid in graph.hex_to_vertices[h.id]:
                    occ = state.vertex_owner.get(vid)
                    if occ is not None:
                        c, kind = occ
                        amt = 2.0 if kind == "c" else 1.0
                        expected_by_player[c][h.terrain] += amt * prob
            info = state.apply_event(ev, strict=False)
            gains = info.get("gains", {})
            for c, g in gains.items():
                for r, n in g.items():
                    actual_by_player[c][r] += n
        elif ev.type == "discard":
            seven_losses[ev.actor] += sum(ev.cards.values())
            state.apply_event(ev, strict=False)
        else:
            state.apply_event(ev, strict=False)

    dice_dist = [
        DiceCountEntry(
            number=n,
            actual=roll_counts[n],
            expected=round(total_rolls * DICE_PROB[n], 2),
        )
        for n in range(2, 13)
    ]

    player_luck: list[PlayerLuckEntry] = []
    for c in seat_order:
        exp_map = {r: round(expected_by_player[c][r], 2) for r in RESOURCES}
        act_map = {r: actual_by_player[c][r] for r in RESOURCES}
        exp_tot = round(sum(expected_by_player[c].values()), 2)
        act_tot = sum(actual_by_player[c].values())
        player_luck.append(
            PlayerLuckEntry(
                color=c,
                name=name_map[c],
                expected_cards=exp_tot,
                actual_cards=act_tot,
                delta_cards=round(act_tot - exp_tot, 2),
                seven_out_losses=seven_losses[c],
                by_resource_expected=exp_map,
                by_resource_actual=act_map,
            )
        )

    return LuckStats(
        total_rolls=total_rolls,
        dice_distribution=dice_dist,
        player_luck=player_luck,
    )
