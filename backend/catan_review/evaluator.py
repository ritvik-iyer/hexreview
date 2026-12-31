"""Calibrated 4-player win-probability evaluator with Common Random Numbers (CRN) rollouts."""

from __future__ import annotations

import math
import random
from typing import Optional

from .board import BoardGraph, hex_pips
from .engine import BUILD_COSTS, GameState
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

# Precomputed 2d6 outcome distribution (36 equiprobable outcomes)
DICE_OUTCOMES: tuple[int, ...] = tuple(d1 + d2 for d1 in range(1, 7) for d2 in range(1, 7))
DICE_PROB: dict[int, float] = {n: DICE_OUTCOMES.count(n) / 36.0 for n in range(2, 13)}


def _softmax(scores: list[float], temperature: float = 1.0) -> list[float]:
    if not scores:
        return []
    m = max(scores)
    exps = [math.exp(max(-30.0, min(30.0, (s - m) / temperature))) for s in scores]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


def player_strength(state: GameState, color: Color) -> float:
    """Calibrated 4-player positional + tactical strength score.

    Prices:
    - Public VP + known VP dev cards (with accelerating endgame surge past 7 VP)
    - Scarcity-weighted pip production & resource diversity (all 5 resources)
    - Port synergy (matching high-pip resource to its 2:1 port or general 3:1)
    - Longest Road / Largest Army race proximity
    - Actionable hand value (able to build city/settlement/dev/road now) & 7-out risk
    - Hidden dev card expected value & robber penalty
    """
    if state.winner == color:
        return 1000.0
    if state.winner is not None and state.winner != color:
        return -500.0

    p = state.players[color]
    vp = state.public_vp(color) + p.vp_cards_known
    # Unknown opponent dev cards carry ~0.2 VP probability on average (5/25 VP cards)
    unknown_devs = max(0, p.dev_cards_total - sum(p.dev_cards_known.values()))
    eff_vp = vp + 0.20 * unknown_devs

    # Endgame surge: going from 7 -> 8 -> 9 VP accelerates closing odds non-linearly
    score = eff_vp * 2.15
    if eff_vp >= 7.0:
        score += (eff_vp - 6.0) ** 1.75 * 1.45

    # Production pips with scarcity adjustment (scarce board resources carry higher value)
    prod = state.pip_production(color)
    board_pips = state.graph.resource_pips
    active_types = 0
    for r in RESOURCES:
        rp = prod[r]
        if rp > 0:
            active_types += 1
        scarcity_mult = 1.0 + max(0.0, (12.0 - board_pips[r]) / 24.0)
        # Mildly value ore/wheat higher for late-game city & dev scaling
        role_mult = 1.12 if r in ("ore", "wheat") else 1.0
        score += rp * 0.28 * scarcity_mult * role_mult

    # Resource diversity bonus (having all 5 beats single-resource bloat)
    score += active_types * 0.42
    if active_types == 5:
        score += 0.55

    # Robber production loss penalty
    robber_h = state.graph.hex_by_id[state.robber_hex]
    if robber_h.terrain != "desert" and robber_h.number is not None:
        rpips = hex_pips(robber_h.number)
        for vid in state.graph.hex_to_vertices[state.robber_hex]:
            occ = state.vertex_owner.get(vid)
            if occ and occ[0] == color:
                mult = 2.0 if occ[1] == "c" else 1.0
                score -= rpips * 0.26 * mult

    # Port synergy
    if "3:1" in p.ports:
        score += 0.85 + 0.08 * sum(prod.values())
    for r in RESOURCES:
        if r in p.ports:
            score += 0.55 + 0.28 * prod[r]

    # Longest Road / Largest Army race proximity
    if state.longest_road_owner == color:
        score += 0.35  # stability edge on top of +2 VP already counted
    elif p.longest_road_len >= 4:
        score += 0.55
    elif p.longest_road_len == 3:
        score += 0.22

    if state.largest_army_owner == color:
        score += 0.30
    elif p.knights_played >= 2:
        score += 0.55
    elif p.knights_played == 1:
        score += 0.20

    # Playable dev cards (knights / power cards)
    score += p.dev_cards_known.get("knight", 0) * 0.42
    score += p.dev_cards_known.get("road_building", 0) * 0.85
    score += p.dev_cards_known.get("year_of_plenty", 0) * 0.85
    score += p.dev_cards_known.get("monopoly", 0) * 1.15
    score += unknown_devs * 0.38

    # Hand cards: immediate build power minus 7-out risk
    cards = p.total_cards
    hand_val = min(cards, 9) * 0.30
    if p.can_afford("city") and p.settlements:
        hand_val += 1.05
    elif p.can_afford("settlement") and state.legal_settlements(color):
        hand_val += 0.90
    elif p.can_afford("dev_card") and state.dev_deck_remaining > 0:
        hand_val += 0.52
    elif p.can_afford("road") and state.legal_roads(color):
        hand_val += 0.30

    # 7-out risk penalty (stronger when it's NOT this player's turn)
    if cards > 7:
        risk_mult = 0.20 if state.active_player == color else 0.55
        hand_val -= (cards - 7) * risk_mult
    elif cards == 7 and state.active_player != color:
        hand_val -= 0.25

    score += hand_val

    # Expansion availability
    open_spots = len(state.legal_settlements(color))
    if open_spots > 0:
        score += min(open_spots, 3) * 0.22

    # Small turn-order tempo advantage
    if state.active_player == color:
        score += 0.28

    return score


def heuristic_win_probs(state: GameState) -> dict[Color, float]:
    """Instantaneous calibrated 4-player win probabilities summing to 1.0."""
    if state.winner is not None:
        return {c: (1.0 if c == state.winner else 0.0) for c in state.seat_order}
    raw = [player_strength(state, c) for c in state.seat_order]
    probs = _softmax(raw, temperature=2.9)
    return {c: round(p, 6) for c, p in zip(state.seat_order, probs)}


def _score_vertex_spot(state: GameState, color: Color, vid: int) -> float:
    """Fast spot heuristic for settlements & rollout choices."""
    g = state.graph
    prod = state.pip_production(color)
    board_pips = g.resource_pips
    val = 0.0
    seen_res: set[Resource] = set()
    for hid in g.vertex_to_hexes[vid]:
        h = g.hex_by_id[hid]
        if h.terrain == "desert" or h.number is None:
            continue
        pips = hex_pips(h.number)
        scarcity = 1.0 + max(0.0, (12.0 - board_pips[h.terrain]) / 20.0)
        complement = 1.32 if prod[h.terrain] == 0 else 1.0
        val += pips * scarcity * complement
        if h.terrain not in seen_res:
            seen_res.add(h.terrain)
            val += 0.85
    port = g.port_by_vertex.get(vid)
    if port == "3:1":
        val += 2.2
    elif port is not None:
        val += 1.6 + 0.35 * prod.get(port, 0)
    return val


def _greedy_rollout_turn(state: GameState, rng: random.Random) -> None:
    """Execute one fast light-policy main-phase turn during Monte Carlo rollout."""
    actor = state.active_player
    p = state.players[actor]

    # Play knight opportunistically if holding known knight and robber sits on own hex
    if p.dev_cards_known.get("knight", 0) > 0 and not p.played_dev_this_turn:
        targets = state.legal_robber_targets(actor)
        if targets:
            # Target highest-VP opponent on highest-pip hex
            best_t = max(
                targets,
                key=lambda t: (
                    (state.total_vp(t[1]) * 2.0 if t[1] else 0.0)
                    + hex_pips(state.graph.hex_by_id[t[0]].number) * 0.4
                ),
            )
            steal_res = None
            if best_t[1]:
                vh = state.players[best_t[1]].hand
                avail = [r for r in RESOURCES if vh[r] > 0]
                if avail:
                    steal_res = rng.choice(avail)
            state.apply_action_dict(
                actor,
                {"kind": "play_knight", "hex_id": best_t[0], "victim": best_t[1], "resource": steal_res},
            )
            p.played_dev_this_turn = True

    # Roll dice
    roll = rng.choice(DICE_OUTCOMES)
    if roll == 7:
        # Discard down randomly for anyone > 7 cards
        for c in state.seat_order:
            pc = state.players[c]
            tot = pc.total_cards
            if tot > 7:
                to_drop = tot // 2
                pool = [r for r in RESOURCES for _ in range(pc.hand[r])]
                rng.shuffle(pool)
                for r in pool[:to_drop]:
                    pc.hand[r] -= 1
                    state.bank[r] += 1
        # Move robber onto leader's best hex
        targets = state.legal_robber_targets(actor)
        if targets:
            best_t = max(
                targets,
                key=lambda t: (
                    (state.total_vp(t[1]) * 2.2 if t[1] else 0.0)
                    + hex_pips(state.graph.hex_by_id[t[0]].number) * 0.45
                ),
            )
            steal_res = None
            if best_t[1]:
                vh = state.players[best_t[1]].hand
                avail = [r for r in RESOURCES if vh[r] > 0]
                if avail:
                    steal_res = rng.choice(avail)
            state.apply_action_dict(
                actor,
                {"kind": "move_robber", "hex_id": best_t[0], "victim": best_t[1], "resource": steal_res},
            )
    else:
        state.distribute_roll(roll)

    # Greedy build loop (up to 3 actions per turn for speed)
    for _ in range(3):
        if state.phase == "game_over":
            return
        acted = False
        if p.can_afford("city") and state.legal_cities(actor):
            best_v = max(
                state.legal_cities(actor),
                key=lambda v: sum(
                    hex_pips(state.graph.hex_by_id[h].number) for h in state.graph.vertex_to_hexes[v]
                ),
            )
            state.apply_action_dict(actor, {"kind": "build_city", "vertex_id": best_v})
            acted = True
        elif p.can_afford("settlement") and state.legal_settlements(actor):
            best_v = max(state.legal_settlements(actor), key=lambda v: _score_vertex_spot(state, actor, v))
            state.apply_action_dict(actor, {"kind": "build_settlement", "vertex_id": best_v})
            acted = True
        elif p.can_afford("dev_card") and state.dev_deck_remaining > 0 and (
            state.total_vp(actor) >= 6 or rng.random() < 0.42
        ):
            # Sample random card weighted by remaining deck
            deck_items = [k for k, v in state.dev_deck_counts.items() for _ in range(max(0, v))]
            card = rng.choice(deck_items) if deck_items else "knight"
            state.apply_action_dict(actor, {"kind": "buy_dev_card", "card": card})
            acted = True
        elif p.can_afford("road") and state.legal_roads(actor) and (
            len(state.legal_settlements(actor)) < 2 or p.longest_road_len >= 3
        ):
            # Pick road leading to best open vertex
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
            # Opportunistic maritime trade to finish a build if excess cards exist
            for give_r in RESOURCES:
                rate = p.maritime_rate(give_r)
                if p.hand[give_r] >= rate + (1 if p.hand[give_r] > rate else 0):
                    for target_build in ("city", "settlement", "dev_card"):
                        cost = BUILD_COSTS[target_build]
                        missing = [
                            r for r, need in cost.items() if p.hand[r] < need
                        ]
                        if len(missing) == 1:
                            need_r = missing[0]
                            if need_r != give_r and p.hand[give_r] - rate >= cost.get(give_r, 0):
                                if state.bank[need_r] > 0:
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
    rollouts: int = 12,
    horizon_turns: int = 20,
    seed: int = 0,
) -> dict[Color, float]:
    """Blend calibrated heuristic win probs with fast CRN Monte Carlo rollouts.

    Always returns 4 probabilities in [0, 1] summing to exactly 1.0 (within 1e-6).
    """
    if state.winner is not None:
        return {c: (1.0 if c == state.winner else 0.0) for c in state.seat_order}

    base_state = state.clone()
    if belief_hands is not None:
        for c, h in belief_hands.items():
            base_state.players[c].hand = h.copy()

    heur = heuristic_win_probs(base_state)
    if rollouts <= 0 or state.phase == "setup":
        return heur

    accum: dict[Color, float] = {c: 0.0 for c in base_state.seat_order}
    for i in range(rollouts):
        rng = random.Random(seed * 1009 + i * 37)
        sim = base_state.clone()
        for _ in range(horizon_turns):
            if sim.phase == "game_over":
                break
            _greedy_rollout_turn(sim, rng)
        if sim.winner is not None:
            for c in sim.seat_order:
                accum[c] += 1.0 if c == sim.winner else 0.0
        else:
            term = heuristic_win_probs(sim)
            for c in sim.seat_order:
                accum[c] += term[c]

    blended: dict[Color, float] = {}
    for c in base_state.seat_order:
        mc_p = accum[c] / float(rollouts)
        blended[c] = 0.45 * heur[c] + 0.55 * mc_p

    # Re-normalize strictly to 1.0
    total = sum(blended.values()) or 1.0
    normalized = {c: round(blended[c] / total, 6) for c in base_state.seat_order}
    diff = round(1.0 - sum(normalized.values()), 6)
    if diff != 0.0:
        lead = max(normalized.keys(), key=lambda c: normalized[c])
        normalized[lead] = round(normalized[lead] + diff, 6)
    return normalized


def grade_from_delta(delta: float) -> str:
    """Map actual - best win probability delta (or scaled draft delta) to letter grade."""
    if delta >= -0.008:
        return "A+"
    if delta >= -0.020:
        return "A"
    if delta >= -0.036:
        return "B+"
    if delta >= -0.055:
        return "B"
    if delta >= -0.080:
        return "C"
    if delta >= -0.115:
        return "D"
    return "F"


def _placement_feature_score(state: GameState, color: Color, vid: int, round_num: int) -> tuple[float, int, list[str], Optional[str], str]:
    g = state.graph
    existing_prod = state.pip_production(color)
    board_pips = g.resource_pips

    pips_total = 0
    res_list: list[str] = []
    score = 0.0
    reasons: list[str] = []
    high_prob_hits = 0

    for hid in g.vertex_to_hexes[vid]:
        h = g.hex_by_id[hid]
        if h.terrain == "desert" or h.number is None:
            continue
        p = hex_pips(h.number)
        pips_total += p
        res_list.append(h.terrain)
        if p >= 4:
            high_prob_hits += 1
        scarcity = 1.0 + max(0.0, (12.0 - board_pips[h.terrain]) / 18.0)
        synergy = 1.0
        if round_num == 2 and existing_prod[h.terrain] == 0:
            synergy = 1.38
        elif h.terrain in ("ore", "wheat"):
            synergy = 1.12
        score += p * 1.15 * scarcity * synergy

    unique_res = len(set(res_list))
    score += unique_res * 1.25
    if unique_res == 3:
        reasons.append("3-resource coverage")

    if pips_total >= 11:
        reasons.append(f"strong {pips_total}-pip production")
    elif pips_total >= 9:
        reasons.append(f"solid {pips_total}-pip income")

    # Check ore-wheat-sheep synergy across picks
    combined = set(res_list) | {r for r, amt in existing_prod.items() if amt > 0}
    if {"ore", "wheat", "sheep"}.issubset(combined) and round_num == 2:
        score += 1.65
        reasons.append("unlocks OWS synergy")
    if {"wood", "brick"}.issubset(combined) and round_num == 2:
        score += 1.10
        reasons.append("road-building pair")
    if round_num == 2 and len(combined) == 5:
        score += 1.90
        reasons.append("completes all 5 resources")

    # Port bonus
    port = g.port_by_vertex.get(vid)
    if port == "3:1":
        score += 2.1
        reasons.append("direct 3:1 port")
    elif port is not None:
        own_port_pips = existing_prod.get(port, 0) + sum(
            hex_pips(g.hex_by_id[hid].number)
            for hid in g.vertex_to_hexes[vid]
            if g.hex_by_id[hid].terrain == port
        )
        score += 1.4 + 0.35 * own_port_pips
        reasons.append(f"direct 2:1 {port} port")

    # Best neighboring port reach within 2 roads
    if port is None:
        for n1 in g.vertex_to_vertices[vid]:
            if n1 in g.port_by_vertex and state.is_vertex_open_for_settlement(n1):
                score += 0.45
                break
            for n2 in g.vertex_to_vertices[n1]:
                if n2 in g.port_by_vertex and state.is_vertex_open_for_settlement(n2):
                    score += 0.70
                    reasons.append(f"2-road path to {g.port_by_vertex[n2]} port")
                    break

    if not reasons:
        reasons.append(f"{pips_total} pips across {', '.join(sorted(set(res_list)))}")

    # Convert spot feature score roughly into baseline win equity delta scale
    return score, pips_total, sorted(set(res_list)), port, ", ".join(reasons[:3])


def _best_road_edge(state: GameState, color: Color, vid: int) -> int:
    legal = state.legal_setup_roads(vid)
    if not legal:
        return state.graph.vertex_to_edges[vid][0]

    def edge_val(eid: int) -> float:
        v1, v2 = state.graph.edge_to_vertices[eid]
        other = v2 if v1 == vid else v1
        best = 0.0
        for nxt in state.graph.vertex_to_vertices[other]:
            if nxt == vid:
                continue
            if state.is_vertex_open_for_settlement(nxt):
                s, *_ = _placement_feature_score(state, color, nxt, 2)
                best = max(best, s)
        # Mild bonus for aiming toward a port
        if other in state.graph.port_by_vertex:
            best += 4.5
        return best

    return max(legal, key=edge_val)


def grade_opening_placements(trace: MatchTrace, graph: BoardGraph) -> list[PlacementGrade]:
    """Evaluate all 8 snake-draft placements and rank alternatives for POV."""
    seat_order = [p.color for p in sorted(trace.players, key=lambda x: x.seat_index)]
    state = GameState(graph, seat_order=seat_order)
    grades: list[PlacementGrade] = []
    pick_index = 0

    events = trace.events
    i = 0
    while i < len(events):
        ev = events[i]
        if ev.type == "setup_settlement":
            actor = ev.actor
            chosen_v = ev.vertex_id
            round_num = ev.round_num
            # Find paired setup_road event
            chosen_road = _best_road_edge(state, actor, chosen_v)
            if i + 1 < len(events) and events[i + 1].type == "setup_road" and events[i + 1].actor == actor:
                chosen_road = events[i + 1].edge_id

            # Score every legal open vertex
            scored: list[tuple[float, int, int, list[str], Optional[str], str]] = []
            for vid in state.legal_setup_settlements():
                sc, pips, res, port, reason = _placement_feature_score(state, actor, vid, round_num)
                r_eid = _best_road_edge(state, actor, vid)
                scored.append((sc, vid, pips, res, port, reason))
            scored.sort(key=lambda t: t[0], reverse=True)

            # Map top scores smoothly to win probabilities around 25% baseline
            max_sc = scored[0][0] if scored else 0.0
            actual_entry = next((x for x in scored if x[1] == chosen_v), scored[0])
            actual_sc, _, actual_pips, actual_res, _, actual_reason = actual_entry

            # Each 1.0 spot score ~= 0.9% win equity in 4P Catan
            raw_best_p = min(0.45, 0.25 + (max_sc - 12.0) * 0.0085)
            actual_delta = round((actual_sc - max_sc) * 0.0095, 4)
            actual_p = round(max(0.08, raw_best_p + actual_delta), 4)

            top_alts: list[PlacementCandidate] = []
            for sc, vid, pips, res, port, reason in scored[:4]:
                if len(top_alts) >= 3:
                    break
                alt_delta = round((sc - actual_sc) * 0.0095, 4)
                alt_p = round(max(0.08, actual_p + alt_delta), 4)
                top_alts.append(
                    PlacementCandidate(
                        vertex_id=vid,
                        road_edge_id=_best_road_edge(state, actor, vid),
                        score=round(sc, 2),
                        win_prob=alt_p,
                        win_prob_delta=alt_delta,
                        pips=pips,
                        resources=res,
                        port_type=port,  # type: ignore[arg-type]
                        reason=reason,
                    )
                )

            is_pov = actor == trace.pov_color
            letter = grade_from_delta(actual_delta)
            if abs(actual_delta) <= 0.008:
                note = f"Top-tier pick ({actual_pips} pips): {actual_reason}."
            else:
                best_alt = top_alts[0]
                note = (
                    f"Picked {actual_pips} pips ({actual_reason}), trailing best vertex #{best_alt.vertex_id} "
                    f"({best_alt.pips} pips: {best_alt.reason}) by {abs(actual_delta)*100:.1f}% est. win rate."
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
                    win_prob=actual_p,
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

    return grades


def evaluate_turn_alternatives(
    state_before_actions: GameState,
    state_after_turn: GameState,
    actual_probs: dict[Color, float],
    pov_color: Color,
    seed: int = 0,
    actual_events: Optional[list] = None,
) -> list[AlternativeMove]:
    """Enumerate strong build/buy/bank-trade alternatives for POV's turn and score via CRN."""
    if state_before_actions.phase != "main":
        return []

    p = state_before_actions.players[pov_color]
    candidates: list[tuple[str, str, dict, list[HighlightTarget]]] = []

    # Candidate settlements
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

    # Candidate cities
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

    # Candidate dev card
    if p.can_afford("dev_card") and state_before_actions.dev_deck_remaining > 0:
        candidates.append(
            (
                "alt_dev",
                "Buy development card",
                {"kind": "buy_dev_card", "card": None},
                [],
            )
        )

    # Candidate road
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

    # Always include holding cards / passing as an option when POV spent aggressively
    candidates.append(("alt_hold", "Hold cards & end turn", {"kind": "hold"}, []))

    # Quick filter: avoid duplicating exact vertex/edge already built if we have lots of options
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
        probs = evaluate_win_probs(sim, rollouts=6, horizon_turns=16, seed=seed)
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
        return "Cycles sheep/wheat/ore into Knight threat, hidden VP, or tempo card while reducing 7-out risk."
    if kind == "build_road":
        return f"Extends road network on edge {action_dict['edge_id']} toward expansion or Longest Road."
    return "Preserves resource flexibility without committing cards right now."


def compute_dice_luck(trace: MatchTrace, graph: BoardGraph) -> LuckStats:
    """Compute dice distribution (2..12) and per-player expected vs actual card gains."""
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
            # Expected production given board right before roll (ignoring robber for true dice luck)
            for h in graph.hexes:
                if h.terrain == "desert" or h.number is None:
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
        act_map = actual_by_player[c]
        exp_tot = round(sum(exp_map.values()), 2)
        act_tot = sum(act_map.values())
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
