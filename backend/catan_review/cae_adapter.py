"""Python ctypes adapter and verified topology/state translator for MIT catan-analysis-engine."""

from __future__ import annotations

import ctypes
import json
import platform
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from .beliefs import PublicBeliefTracker
from .board import BoardGraph
from .engine import GameState
from .schema import Color, HighlightTarget, RESOURCES, Resource

ProgressCallback = Callable[[str, int, int], None]

_CAE_DEV_ORDER = ("knight", "vp", "road_building", "year_of_plenty", "monopoly")
_CAE_DEV_NAMES = ("knight", "victory_point", "road_building", "year_of_plenty", "monopoly")
_CAE_DEV_COUNTS = (14, 5, 2, 2, 2)

_PROGRESS_CFUNC = ctypes.CFUNCTYPE(None, ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p)


def _default_lib_path() -> Path:
    here = Path(__file__).resolve().parent
    system = platform.system()
    if system == "Darwin":
        name = "_cae_engine.dylib"
    elif system == "Windows":
        name = "_cae_engine.dll"
    else:
        name = "_cae_engine.so"
    return here / name


def _default_elites_path() -> Path:
    return Path(__file__).resolve().parents[1] / "third_party" / "catan_analysis_engine" / "data" / "elites.json"


@dataclass(frozen=True)
class TopologyMap:
    """Verified 1-to-1 graph isomorphism between HexReview BoardGraph and CAE Topology."""

    hr_to_cae_hex: dict[int, int]
    cae_to_hr_hex: dict[int, int]
    hr_to_cae_node: dict[int, int]
    cae_to_hr_node: dict[int, int]
    hr_to_cae_edge: dict[int, int]
    cae_to_hr_edge: dict[int, int]


def build_topology_map(graph: BoardGraph, cae_topo: dict[str, Any]) -> TopologyMap:
    """Compute and assert an exact 19-hex / 54-vertex / 72-edge graph bijection."""
    cae_hex_by_qr = {(int(qr[0]), int(qr[1])): idx for idx, qr in enumerate(cae_topo["hex_cube"])}
    hr_to_cae_hex: dict[int, int] = {}
    cae_to_hr_hex: dict[int, int] = {}
    for hid, qr in graph.hex_coords.items():
        if qr not in cae_hex_by_qr:
            raise ValueError(f"Non-standard hex axial coordinate {qr} not in CAE topology")
        cid = cae_hex_by_qr[qr]
        hr_to_cae_hex[hid] = cid
        cae_to_hr_hex[cid] = hid

    if len(hr_to_cae_hex) != 19 or len(cae_to_hr_hex) != 19:
        raise ValueError(f"Expected 19-hex bijection, got {len(hr_to_cae_hex)}")

    cae_node_hexes: list[frozenset[int]] = [frozenset(int(h) for h in hs) for hs in cae_topo["node_hexes"]]
    cae_node_neighbors: list[set[int]] = [set(int(nb) for nb in nbs) for nbs in cae_topo["node_neighbors"]]

    hr_node_cae_hexes: dict[int, frozenset[int]] = {
        vid: frozenset(hr_to_cae_hex[h] for h in hs) for vid, hs in graph.vertex_to_hexes.items()
    }

    # Group CAE nodes by their adjacent hex set
    cae_by_hexset: dict[frozenset[int], list[int]] = {}
    for cid, hset in enumerate(cae_node_hexes):
        cae_by_hexset.setdefault(hset, []).append(cid)

    hr_to_cae_node: dict[int, int] = {}
    cae_to_hr_node: dict[int, int] = {}

    # Pass 1: unique hex-set matches (all 24 interior 3-hex + 12 coastal 2-hex + 6 side-edge 1-hex = 42 nodes)
    for vid, hset in hr_node_cae_hexes.items():
        cands = cae_by_hexset.get(hset, [])
        if len(cands) == 1:
            cid = cands[0]
            hr_to_cae_node[vid] = cid
            cae_to_hr_node[cid] = vid

    # Pass 2: iterative neighborhood propagation resolves the remaining 12 corner-hex 1-hex nodes uniquely
    for _ in range(10):
        progressed = False
        for vid, hset in hr_node_cae_hexes.items():
            if vid in hr_to_cae_node:
                continue
            mapped_nbrs = {hr_to_cae_node[nb] for nb in graph.vertex_to_vertices[vid] if nb in hr_to_cae_node}
            if not mapped_nbrs:
                continue
            cands = [
                cid
                for cid in cae_by_hexset.get(hset, [])
                if cid not in cae_to_hr_node and mapped_nbrs.issubset(cae_node_neighbors[cid])
            ]
            if len(cands) == 1:
                cid = cands[0]
                hr_to_cae_node[vid] = cid
                cae_to_hr_node[cid] = vid
                progressed = True
        if not progressed:
            break

    if len(hr_to_cae_node) != 54 or len(cae_to_hr_node) != 54:
        raise ValueError(f"Failed exact 54-vertex bijection (mapped {len(hr_to_cae_node)}/54)")

    # Assert full vertex-hex and vertex-neighbor isomorphism
    for vid, cid in hr_to_cae_node.items():
        if hr_node_cae_hexes[vid] != cae_node_hexes[cid]:
            raise ValueError(f"Hex-set mismatch for V{vid} <-> CAE node {cid}")
        mapped_nbrs = {hr_to_cae_node[nb] for nb in graph.vertex_to_vertices[vid]}
        if mapped_nbrs != cae_node_neighbors[cid]:
            raise ValueError(f"Adjacency mismatch for V{vid} <-> CAE node {cid}")

    # Pass 3: exact 72-edge bijection by unordered endpoint pair
    cae_edge_by_pair: dict[tuple[int, int], int] = {}
    for ceid, pair in enumerate(cae_topo["edge_nodes"]):
        a, b = int(pair[0]), int(pair[1])
        cae_edge_by_pair[(a, b) if a < b else (b, a)] = ceid

    hr_to_cae_edge: dict[int, int] = {}
    cae_to_hr_edge: dict[int, int] = {}
    for eid, (v1, v2) in graph.edge_to_vertices.items():
        c1, c2 = hr_to_cae_node[v1], hr_to_cae_node[v2]
        key = (c1, c2) if c1 < c2 else (c2, c1)
        if key not in cae_edge_by_pair:
            raise ValueError(f"Edge E{eid} ({v1},{v2}) -> CAE ({c1},{c2}) not found")
        ceid = cae_edge_by_pair[key]
        hr_to_cae_edge[eid] = ceid
        cae_to_hr_edge[ceid] = eid

    if len(hr_to_cae_edge) != 72 or len(cae_to_hr_edge) != 72:
        raise ValueError(f"Expected 72-edge bijection, got {len(hr_to_cae_edge)}")

    return TopologyMap(
        hr_to_cae_hex=hr_to_cae_hex,
        cae_to_hr_hex=cae_to_hr_hex,
        hr_to_cae_node=hr_to_cae_node,
        cae_to_hr_node=cae_to_hr_node,
        hr_to_cae_edge=hr_to_cae_edge,
        cae_to_hr_edge=cae_to_hr_edge,
    )


def board_to_cae_json(graph: BoardGraph, topo: TopologyMap) -> dict[str, Any]:
    hexes: list[dict[str, Any]] = [{} for _ in range(19)]
    for h in graph.hexes:
        cid = topo.hr_to_cae_hex[h.id]
        hexes[cid] = {
            "terrain": h.terrain,
            "number": 0 if (h.terrain == "desert" or h.number is None) else int(h.number),
        }
    ports: list[dict[str, Any]] = []
    for p in graph.ports:
        ptype = "3:1" if p.port_type == "3:1" else f"{p.port_type}_2:1"
        ports.append(
            {
                "type": ptype,
                "nodes": [topo.hr_to_cae_node[p.vertices[0]], topo.hr_to_cae_node[p.vertices[1]]],
            }
        )
    return {"hexes": hexes, "ports": ports}


def _cards_list(hand: dict[Resource, int]) -> list[int]:
    return [max(0, int(hand.get(r, 0))) for r in RESOURCES]


def build_cae_state_and_known(
    state: GameState,
    beliefs: Optional[PublicBeliefTracker],
    pov_color: Color,
    topo: TopologyMap,
    played_devs_by_kind: dict[str, int],
    *,
    phase: Optional[str] = None,
    return_phase: str = "main_phase",
    setup_queue_remaining: Optional[list[int]] = None,
    setup_waiting_for_road: bool = False,
    setup_last_node_hr: Optional[int] = None,
    pending_discards: Optional[list[Optional[int]]] = None,
    free_roads_left: int = 0,
    active_seat_override: Optional[int] = None,
) -> tuple[dict[str, Any], list[list[int]]]:
    """Serialize HexReview GameState + PublicBeliefTracker into CAE snapshot JSON and known-hand bounds.

    Ensures:
    - Total resources across all 4 seats never exceed 19 per resource (CAE's bank invariant).
    - `known[seat][r] <= truth_hand[seat][r]` for every opponent and `known[pov] == truth_hand[pov]`,
      so `cae::determinize()` never underflows and never peeks at hidden cards.
    - `dev_deck` and opponent held dev cards account exactly for `played_devs_by_kind` so
      `cae::determinize()` draws opponent hidden dev cards strictly from the remaining unseen pool.
    """
    seat_order = state.seat_order
    seat_idx = {c: i for i, c in enumerate(seat_order)}
    pov_idx = seat_idx[pov_color]

    # 1. Determine consistent resource hands and strict lower-bound `known` matrix
    if beliefs is not None and beliefs.worlds:
        best_world = max(beliefs.worlds, key=lambda w: w.weight)
        truth_hands = {c: best_world.hands[c].copy() for c in seat_order}
        known_hands: dict[Color, dict[Resource, int]] = {}
        for c in seat_order:
            if c == pov_color:
                known_hands[c] = state.players[c].hand.copy()
                truth_hands[c] = state.players[c].hand.copy()
            else:
                known_hands[c] = {
                    r: max(0, min(w.hands[c][r] for w in beliefs.worlds)) for r in RESOURCES
                }
                for r in RESOURCES:
                    truth_hands[c][r] = max(truth_hands[c][r], known_hands[c][r])
    else:
        truth_hands = {c: state.players[c].hand.copy() for c in seat_order}
        known_hands = {c: state.players[c].hand.copy() for c in seat_order}

    # Enforce CAE's 19-card-per-resource invariant across all 4 seats
    for r in RESOURCES:
        for c in seat_order:
            truth_hands[c][r] = max(0, int(truth_hands[c][r]))
            known_hands[c][r] = max(0, min(int(known_hands[c][r]), truth_hands[c][r]))
        total_r = sum(truth_hands[c][r] for c in seat_order)
        if total_r > 19:
            excess = total_r - 19
            # Trim opponents first, then POV if still over 19
            order = [c for c in seat_order if c != pov_color] + [pov_color]
            for c in order:
                if excess <= 0:
                    break
                take = min(excess, truth_hands[c][r])
                truth_hands[c][r] -= take
                known_hands[c][r] = min(known_hands[c][r], truth_hands[c][r])
                excess -= take

    # 2. Construct exact dev-card accounting so `played_dev_cards(truth)` matches `played_devs_by_kind`
    played_counts = [max(0, int(played_devs_by_kind.get(k, 0))) for k in _CAE_DEV_ORDER]
    unseen_pool = [max(0, _CAE_DEV_COUNTS[i] - played_counts[i]) for i in range(5)]

    # Allocate POV's own known dev cards first
    pov_p = state.players[pov_color]
    pov_old = [0] * 5
    pov_new = [0] * 5
    pov_fresh_rem = max(0, int(pov_p.dev_cards_bought_this_turn))
    for i, dk in enumerate(_CAE_DEV_ORDER):
        have = min(max(0, int(pov_p.dev_cards_known.get(dk, 0))), unseen_pool[i])
        unseen_pool[i] -= have
        fresh_take = min(have, pov_fresh_rem) if dk != "vp" else 0
        pov_new[i] = fresh_take
        pov_old[i] = have - fresh_take
        pov_fresh_rem -= fresh_take
    # If POV had unlabelled held devs (rare in DOM captures), allocate from unseen_pool
    pov_extra = max(0, int(pov_p.dev_cards_total) - sum(pov_old) - sum(pov_new))
    for i in range(5):
        if pov_extra <= 0:
            break
        take = min(pov_extra, unseen_pool[i])
        unseen_pool[i] -= take
        fresh_take = min(take, pov_fresh_rem)
        pov_new[i] += fresh_take
        pov_old[i] += take - fresh_take
        pov_fresh_rem -= fresh_take
        pov_extra -= take

    # Allocate opponent held dev card placeholders from unseen_pool (determinize() will re-deal them!)
    opp_old: dict[Color, list[int]] = {}
    opp_new: dict[Color, list[int]] = {}
    for c in seat_order:
        if c == pov_color:
            continue
        op = state.players[c]
        old_arr = [0] * 5
        new_arr = [0] * 5
        tot_held = max(0, int(op.dev_cards_total))
        fresh_cnt = min(tot_held, max(0, int(op.dev_cards_bought_this_turn)))
        old_cnt = tot_held - fresh_cnt
        for i in range(5):
            if old_cnt <= 0:
                break
            take = min(old_cnt, unseen_pool[i])
            unseen_pool[i] -= take
            old_arr[i] += take
            old_cnt -= take
        for i in range(5):
            if fresh_cnt <= 0:
                break
            take = min(fresh_cnt, unseen_pool[i])
            unseen_pool[i] -= take
            new_arr[i] += take
            fresh_cnt -= take
        opp_old[c] = old_arr
        opp_new[c] = new_arr

    # Remaining cards in unseen_pool form the undrawn `dev_deck`
    dev_deck: list[str] = []
    for i, name in enumerate(_CAE_DEV_NAMES):
        dev_deck.extend([name] * unseen_pool[i])

    # 3. Players payload
    players_json: list[dict[str, Any]] = []
    known_matrix: list[list[int]] = []
    for c in seat_order:
        p = state.players[c]
        d_old = pov_old if c == pov_color else opp_old[c]
        d_new = pov_new if c == pov_color else opp_new[c]
        players_json.append(
            {
                "resources": _cards_list(truth_hands[c]),
                "dev_cards": d_old,
                "new_dev_cards": d_new,
                "knights": max(0, int(p.knights_played)),
                "settlements": sorted(topo.hr_to_cae_node[v] for v in p.settlements),
                "cities": sorted(topo.hr_to_cae_node[v] for v in p.cities),
                "roads": sorted(topo.hr_to_cae_edge[e] for e in p.roads),
            }
        )
        known_matrix.append(_cards_list(known_hands[c]))

    # 4. Phase, queue, awards
    if phase is None:
        if state.phase == "setup":
            phase = "setup"
        else:
            phase = "roll_dice"

    if setup_queue_remaining is None:
        if phase == "setup":
            full_snake = [0, 1, 2, 3, 3, 2, 1, 0]
            placed = sum(state.setup_settlements_placed.values())
            if setup_waiting_for_road and placed > 0:
                setup_queue_remaining = full_snake[placed - 1 :]
            else:
                setup_queue_remaining = full_snake[placed:]
        else:
            setup_queue_remaining = []

    current_seat = (
        active_seat_override
        if active_seat_override is not None
        else (setup_queue_remaining[0] if (phase == "setup" and setup_queue_remaining) else seat_idx[state.active_player])
    )
    setup_last_cae = topo.hr_to_cae_node[setup_last_node_hr] if setup_last_node_hr is not None else None
    robber_cae = topo.hr_to_cae_hex.get(state.robber_hex, 0)
    lr_seat = seat_idx[state.longest_road_owner] if state.longest_road_owner is not None else None
    la_seat = seat_idx[state.largest_army_owner] if state.largest_army_owner is not None else None
    winner_seat = seat_idx[state.winner] if state.winner is not None else None

    snap = {
        "players": players_json,
        "current": int(current_seat),
        "turn": max(0, int(state.turn)),
        "phase": phase,
        "dice_roll": int(state.last_roll) if (state.last_roll and phase != "roll_dice") else None,
        "roll_counts": [0] * 11,
        "setup_queue": [int(s) for s in setup_queue_remaining],
        "setup_waiting_for_road": bool(setup_waiting_for_road),
        "setup_last_node": setup_last_cae,
        "robber": int(robber_cae),
        "pending_discards": pending_discards if pending_discards is not None else [None] * len(seat_order),
        "return_phase": return_phase,
        "free_roads_left": max(0, int(free_roads_left)),
        "offer": None,
        "dev_deck": dev_deck,
        "dev_card_played": bool(state.players[seat_order[current_seat]].played_dev_this_turn),
        "largest_army": la_seat,
        "longest_road": lr_seat,
        "road_lengths": [max(0, int(state.players[c].longest_road_len)) for c in seat_order],
        "game_over": bool(state.phase == "game_over" or state.winner is not None),
        "winner": winner_seat,
    }
    return snap, known_matrix


def hr_event_to_cae_action(
    ev: Any,
    topo: TopologyMap,
    seat_idx: dict[Color, int],
) -> Optional[dict[str, Any]]:
    """Map a HexReview MatchEvent to CAE's action_json format."""
    t = ev.type
    if t == "build_settlement":
        return {"kind": "build_settlement", "target": topo.hr_to_cae_node[ev.vertex_id]}
    if t == "build_city":
        return {"kind": "upgrade_city", "target": topo.hr_to_cae_node[ev.vertex_id]}
    if t == "build_road":
        return {"kind": "build_road", "target": topo.hr_to_cae_edge[ev.edge_id]}
    if t == "buy_dev_card":
        return {"kind": "buy_dev_card"}
    if t == "maritime_trade":
        return {"kind": "trade_with_bank", "first": ev.give_resource, "second": ev.receive_resource}
    if t == "move_robber":
        return {"kind": "move_robber", "target": topo.hr_to_cae_hex[ev.hex_id]}
    if t == "steal":
        return {"kind": "steal", "target": seat_idx[ev.victim]}
    if t == "discard":
        return {"kind": "discard", "give": _cards_list(ev.cards)}
    if t == "play_dev_card":
        if ev.card == "knight":
            return {"kind": "play_knight"}
        if ev.card == "road_building":
            return {"kind": "play_road_building"}
        if ev.card == "year_of_plenty" and ev.resources_taken and len(ev.resources_taken) >= 2:
            return {"kind": "play_year_of_plenty", "first": ev.resources_taken[0], "second": ev.resources_taken[1]}
        if ev.card == "monopoly" and ev.monopoly_resource:
            return {"kind": "play_monopoly", "first": ev.monopoly_resource}
        return None
    if t == "roll_dice":
        return {"kind": "roll_dice"}
    if t == "end_turn":
        return {"kind": "end_turn"}
    return None


def cae_action_to_hr_info(
    action: dict[str, Any],
    topo: TopologyMap,
    seat_order: list[Color],
    name_map: dict[Color, str],
) -> tuple[str, str, str, list[HighlightTarget]]:
    """Convert CAE action JSON to (action_id, label, action_type, highlights) in HexReview IDs."""
    kind = str(action.get("kind", "end_turn"))
    target = int(action.get("target", -1))

    if kind == "build_settlement" and target in topo.cae_to_hr_node:
        vid = topo.cae_to_hr_node[target]
        return (
            f"cae_settle_{vid}",
            f"Build settlement (V{vid})",
            "build_settlement",
            [HighlightTarget(kind="vertex", vertex_id=vid, label=f"Settlement V{vid}")],
        )
    if kind == "upgrade_city" and target in topo.cae_to_hr_node:
        vid = topo.cae_to_hr_node[target]
        return (
            f"cae_city_{vid}",
            f"Upgrade city (V{vid})",
            "build_city",
            [HighlightTarget(kind="vertex", vertex_id=vid, label=f"City V{vid}")],
        )
    if kind == "build_road" and target in topo.cae_to_hr_edge:
        eid = topo.cae_to_hr_edge[target]
        return (
            f"cae_road_{eid}",
            f"Build road (E{eid})",
            "build_road",
            [HighlightTarget(kind="edge", edge_id=eid, label=f"Road E{eid}")],
        )
    if kind == "buy_dev_card":
        return ("cae_dev", "Buy development card", "buy_dev_card", [])
    if kind == "trade_with_bank":
        give_r = action.get("first", "?")
        get_r = action.get("second", "?")
        return (f"cae_bank_{give_r}_{get_r}", f"Bank/port trade ({give_r} → {get_r})", "maritime_trade", [])
    if kind == "move_robber" and target in topo.cae_to_hr_hex:
        hid = topo.cae_to_hr_hex[target]
        return (
            f"cae_robber_{hid}",
            f"Move robber (H{hid})",
            "move_robber",
            [HighlightTarget(kind="hex", hex_id=hid, label=f"Robber H{hid}")],
        )
    if kind == "steal" and 0 <= target < len(seat_order):
        vic = seat_order[target]
        return (f"cae_steal_{vic}", f"Steal from {name_map[vic]}", "steal", [])
    if kind == "play_knight":
        return ("cae_knight", "Play Knight", "play_knight", [])
    if kind == "play_road_building":
        return ("cae_rb", "Play Road Building", "play_dev_card", [])
    if kind == "play_year_of_plenty":
        r1 = action.get("first", "?")
        r2 = action.get("second", "?")
        return (f"cae_yop_{r1}_{r2}", f"Play Year of Plenty ({r1}, {r2})", "play_dev_card", [])
    if kind == "play_monopoly":
        r1 = action.get("first", "?")
        return (f"cae_mono_{r1}", f"Play Monopoly ({r1})", "play_dev_card", [])
    if kind == "offer_trade":
        give = action.get("give", [0] * 5)
        get = action.get("get", [0] * 5)
        g_txt = ", ".join(f"{n} {RESOURCES[i]}" for i, n in enumerate(give) if n > 0) or "cards"
        r_txt = ", ".join(f"{n} {RESOURCES[i]}" for i, n in enumerate(get) if n > 0) or "cards"
        return (f"cae_offer_{g_txt}_{r_txt}", f"Offer trade ({g_txt} → {r_txt})", "trade_offer", [])
    if kind == "discard":
        give = action.get("give", [0] * 5)
        g_txt = ", ".join(f"{n} {RESOURCES[i]}" for i, n in enumerate(give) if n > 0) or "cards"
        return (f"cae_discard_{g_txt}", f"Discard {g_txt}", "discard", [])
    if kind == "roll_dice":
        return ("cae_roll", "Roll dice first", "roll_dice", [])
    return ("cae_hold", "Hold cards & end turn", "hold", [])


def format_cae_explain(
    why: Optional[dict[str, Any]],
    topo: TopologyMap,
    seat_order: list[Color],
    name_map: dict[Color, str],
) -> Optional[str]:
    """Turn CAE's structured `explain()` facts into concise, grounded Catan analysis text."""
    if not why or not isinstance(why, dict):
        return None
    kind = why.get("kind")
    parts: list[str] = []

    if kind == "wins_now":
        bn = float(why.get("best_now", 0.0)) * 100
        pn = float(why.get("played_now", 0.0)) * 100
        parts.append(f"Wins on the spot in {bn:.0f}% of playouts vs {pn:.0f}% for the move played.")
    elif kind == "longest_road":
        parts.append("Claims Longest Road (+2 VP) immediately.")
    elif kind == "largest_army":
        parts.append("Claims Largest Army (+2 VP) immediately.")
    elif kind == "points":
        parts.append(f"Scores {why.get('best_points')} VP immediately vs {why.get('played_points')} VP.")
    elif kind == "production":
        c_node = why.get("node")
        v_txt = f"V{topo.cae_to_hr_node[c_node]}" if c_node in topo.cae_to_hr_node else "target spot"
        parts.append(f"Builds on {v_txt} for {why.get('pips')} pips vs {why.get('played_pips')} pips.")
    elif kind == "port":
        c_node = why.get("node")
        v_txt = f"V{topo.cae_to_hr_node[c_node]}" if c_node in topo.cae_to_hr_node else "port spot"
        parts.append(f"Secures a new {why.get('port')} port at {v_txt}.")
    elif kind == "enables":
        builds = why.get("builds") or []
        if builds:
            parts.append(f"Unlocks immediate {', '.join(builds)}.")
    elif kind == "road_spot":
        c_node = why.get("node")
        v_txt = f"V{topo.cae_to_hr_node[c_node]}" if c_node in topo.cae_to_hr_node else "open spot"
        parts.append(f"Opens expansion to {v_txt} ({why.get('pips')} pips).")
    elif kind == "road_length":
        parts.append(f"Extends road length to {why.get('best_length')} vs {why.get('played_length')}.")
    elif kind == "ended_turn":
        parts.append("Uses cards now instead of ending the turn.")
    elif kind == "robber":
        bh = why.get("best_hex")
        h_txt = f"H{topo.cae_to_hr_hex[bh]}" if bh in topo.cae_to_hr_hex else "stronger hex"
        leader = why.get("leader", -1)
        lname = name_map[seat_order[leader]] if 0 <= leader < len(seat_order) else "the leader"
        parts.append(f"Blocking {h_txt} hits {lname} harder.")
    elif kind == "victim":
        bv = why.get("best_victim", -1)
        vname = name_map[seat_order[bv]] if 0 <= bv < len(seat_order) else "a bigger threat"
        parts.append(f"Stealing from {vname} slows down the higher-equity opponent.")
    elif kind == "dev_card":
        parts.append("Buys a development card to contest army/VPs and reduce 7-out exposure.")
    elif kind == "discard":
        keeps = why.get("keeps") or []
        if keeps:
            parts.append(f"Keeps cards toward {', '.join(keeps)}.")

    shift = why.get("shift")
    if isinstance(shift, dict):
        src = str(shift.get("source", "")).replace("_", " ")
        b_val = float(shift.get("best", 0.0))
        p_val = float(shift.get("played", 0.0))
        if src in ("longest road", "largest army"):
            parts.append(f"Finishes with {src} in {b_val*100:.0f}% vs {p_val*100:.0f}% of playouts.")
        elif src:
            parts.append(f"Averages {b_val:.2f} vs {p_val:.2f} {src} by game end.")

    rival = why.get("rival")
    if isinstance(rival, dict):
        rs = int(rival.get("seat", -1))
        if 0 <= rs < len(seat_order):
            rname = name_map[seat_order[rs]]
            b_r = float(rival.get("best", 0.0)) * 100
            p_r = float(rival.get("played", 0.0)) * 100
            parts.append(f"Otherwise {rname}'s win odds rise from {b_r:.1f}% to {p_r:.1f}%.")

    return " ".join(parts) if parts else None


class CAEEngine:
    """Loaded native C++20 catan-analysis-engine wrapper."""

    def __init__(self, lib_path: Path, elites_path: Path) -> None:
        self._lib = ctypes.CDLL(str(lib_path))
        self._lib.cae_init.argtypes = [ctypes.c_char_p]
        self._lib.cae_init.restype = ctypes.c_int

        self._lib.cae_topology_info.argtypes = []
        self._lib.cae_topology_info.restype = ctypes.c_void_p

        for fn_name in ("cae_review_opening", "cae_eval_timeline", "cae_review_decisions", "cae_eval_paired_states"):
            fn = getattr(self._lib, fn_name)
            fn.argtypes = [ctypes.c_char_p, _PROGRESS_CFUNC, ctypes.c_void_p]
            fn.restype = ctypes.c_void_p

        self._lib.cae_free_string.argtypes = [ctypes.c_void_p]
        self._lib.cae_free_string.restype = None

        self.elites_count = int(self._lib.cae_init(str(elites_path).encode("utf-8")))
        if self.elites_count <= 0:
            raise RuntimeError(f"Failed to initialize CAE elites from {elites_path} (rc={self.elites_count})")

        ptr = self._lib.cae_topology_info()
        try:
            self.topology_info: dict[str, Any] = json.loads(ctypes.string_at(ptr).decode("utf-8"))
        finally:
            self._lib.cae_free_string(ptr)

        self._topo_cache: dict[tuple[tuple[int, int], ...], TopologyMap] = {}
        self._lock = threading.Lock()

    def topology_map(self, graph: BoardGraph) -> TopologyMap:
        key = tuple(graph.hex_coords[i] for i in sorted(graph.hex_coords))
        with self._lock:
            cached = self._topo_cache.get(key)
            if cached is not None:
                return cached
        tmap = build_topology_map(graph, self.topology_info)
        with self._lock:
            self._topo_cache[key] = tmap
        return tmap

    def _call_json(
        self,
        fn_name: str,
        payload: dict[str, Any],
        progress_cb: Optional[ProgressCallback] = None,
    ) -> dict[str, Any]:
        fn = getattr(self._lib, fn_name)
        raw_req = json.dumps(payload).encode("utf-8")

        if progress_cb is not None:
            def _trampoline(stage_b: bytes, done: int, total: int, _ctx: Any) -> None:
                try:
                    stage = stage_b.decode("utf-8") if stage_b else ""
                    progress_cb(stage, int(done), int(total))
                except Exception:
                    pass

            c_cb = _PROGRESS_CFUNC(_trampoline)
        else:
            c_cb = _PROGRESS_CFUNC(0)

        ptr = fn(raw_req, c_cb, None)
        if not ptr:
            raise RuntimeError(f"{fn_name} returned NULL")
        try:
            resp = json.loads(ctypes.string_at(ptr).decode("utf-8"))
        finally:
            self._lib.cae_free_string(ptr)
        if "error" in resp:
            raise RuntimeError(f"{fn_name} error: {resp['error']}")
        return resp

    def review_opening(
        self,
        payload: dict[str, Any],
        progress_cb: Optional[ProgressCallback] = None,
    ) -> list[dict[str, Any]]:
        return self._call_json("cae_review_opening", payload, progress_cb)["results"]

    def eval_timeline(
        self,
        payload: dict[str, Any],
        progress_cb: Optional[ProgressCallback] = None,
    ) -> list[dict[str, Any]]:
        return self._call_json("cae_eval_timeline", payload, progress_cb)["results"]

    def review_decisions(
        self,
        payload: dict[str, Any],
        progress_cb: Optional[ProgressCallback] = None,
    ) -> list[dict[str, Any]]:
        return self._call_json("cae_review_decisions", payload, progress_cb)["results"]

    def eval_paired_states(
        self,
        payload: dict[str, Any],
        progress_cb: Optional[ProgressCallback] = None,
    ) -> list[dict[str, Any]]:
        return self._call_json("cae_eval_paired_states", payload, progress_cb)["results"]


_ENGINE_LOCK = threading.Lock()
_ENGINE_INSTANCE: Optional[CAEEngine] = None
_ENGINE_CHECKED = False


def get_cae_engine() -> Optional[CAEEngine]:
    """Return the loaded native C++20 engine, or None when the compiled library is missing."""
    global _ENGINE_INSTANCE, _ENGINE_CHECKED
    with _ENGINE_LOCK:
        if _ENGINE_CHECKED:
            return _ENGINE_INSTANCE
        _ENGINE_CHECKED = True
        lib_path = _default_lib_path()
        elites_path = _default_elites_path()
        if not lib_path.exists() or not elites_path.exists():
            return None
        try:
            _ENGINE_INSTANCE = CAEEngine(lib_path, elites_path)
        except Exception:
            _ENGINE_INSTANCE = None
        return _ENGINE_INSTANCE


def require_cae_engine() -> CAEEngine:
    """Return the loaded native C++20 engine, raising an actionable error if not compiled."""
    cae = get_cae_engine()
    if cae is None:
        lib_path = _default_lib_path()
        raise RuntimeError(
            f"Native C++20 engine ({lib_path.name}) is not built or failed to load. "
            "Run 'make build-engine' (or 'make install') to compile it."
        )
    return cae
