"""Opening placement review (via native C++20 CAE engine), grading, and robber-aware dice luck."""

from __future__ import annotations

import os
from typing import Any, Optional

from .board import BoardGraph, hex_pips
from .engine import GameState
from .schema import (
    Color,
    DiceCountEntry,
    LuckStats,
    MatchTrace,
    PlacementCandidate,
    PlacementGrade,
    PlayerLuckEntry,
    RESOURCES,
    Resource,
)

# Exact 2d6 outcome probabilities (sums 2..12)
DICE_PROB: dict[int, float] = {
    2: 1 / 36.0,
    3: 2 / 36.0,
    4: 3 / 36.0,
    5: 4 / 36.0,
    6: 5 / 36.0,
    7: 6 / 36.0,
    8: 5 / 36.0,
    9: 4 / 36.0,
    10: 3 / 36.0,
    11: 2 / 36.0,
    12: 1 / 36.0,
}


def playout_scale() -> float:
    """Optional playout scaling via HEXREVIEW_PLAYOUT_SCALE (default 1.0 = full Deep mode)."""
    raw = os.environ.get("HEXREVIEW_PLAYOUT_SCALE", "").strip()
    if not raw:
        return 1.0
    try:
        return max(0.08, min(4.0, float(raw)))
    except ValueError:
        return 1.0


def _scaled_playouts(base: int, minimum: int = 8) -> int:
    return max(minimum, int(round(base * playout_scale())))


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
    *,
    topo: Optional[Any] = None,
    board_j: Optional[dict[str, Any]] = None,
) -> tuple[list[PlacementGrade], dict[int, dict[Color, float]], int]:
    """Evaluate all 8 snake-draft placements via CAE Deep-mode Successive Halving.

    Returns `(grades, draft_timeline_win_probs_by_turn, total_playouts)`.
    """
    from .cae_adapter import board_to_cae_json, build_cae_state_and_known, require_cae_engine

    cae = require_cae_engine()
    if topo is None:
        topo = cae.topology_map(graph)
    if board_j is None:
        board_j = board_to_cae_json(graph, topo)

    seat_order = [p.color for p in sorted(trace.players, key=lambda x: x.seat_index)]
    state = GameState(graph, seat_order=seat_order)
    events = trace.events

    picks_req: list[dict[str, Any]] = []
    pick_meta: list[dict[str, Any]] = []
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
            "first_playouts": _scaled_playouts(32, minimum=16),
            "finalists": 4,
            "confirm_playouts": _scaled_playouts(600, minimum=80),
            "road_playouts": _scaled_playouts(300, minimum=60),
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
        actor = meta["actor"]
        chosen_v = meta["chosen_v"]
        chosen_road = meta["chosen_road"]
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
            reid = (
                topo.cae_to_hr_edge[c_edge]
                if c_edge in topo.cae_to_hr_edge
                else (
                    chosen_road
                    if vid == chosen_v
                    else (graph.vertex_to_edges[vid][0] if graph.vertex_to_edges[vid] else 0)
                )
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


def grade_opening_placements(trace: MatchTrace, graph: BoardGraph) -> list[PlacementGrade]:
    """Evaluate all 8 snake-draft placements."""
    grades, _, _ = grade_opening_placements_with_timeline(trace, graph)
    return grades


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
