"""Generate 100% rules-legal 4-player base Catan match fixtures verified with strict replay."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from catan_review.board import BoardGraph, build_standard_board_spec, hex_pips
from catan_review.engine import GameState
from catan_review.schema import Color, MatchTrace, PlayerInfo, RESOURCES, Resource


def find_best_open_vertex(state: GameState, color: Color, want_terrains: set[str] | None = None) -> int:
    candidates = state.legal_setup_settlements()
    g = state.graph

    def score(vid: int) -> float:
        pips = 0
        terr = set()
        for hid in g.vertex_to_hexes[vid]:
            h = g.hex_by_id[hid]
            if h.terrain != "desert":
                pips += hex_pips(h.number)
                terr.add(h.terrain)
        bonus = 4.0 * len(terr & want_terrains) if want_terrains else 0.0
        return pips + len(terr) * 1.6 + bonus

    return max(candidates, key=score)


def find_suboptimal_vertex(state: GameState, rank: int = 6) -> int:
    candidates = state.legal_setup_settlements()
    g = state.graph

    def score(vid: int) -> float:
        pips = sum(hex_pips(g.hex_by_id[h].number) for h in g.vertex_to_hexes[vid])
        terr = {g.hex_by_id[h].terrain for h in g.vertex_to_hexes[vid] if g.hex_by_id[h].terrain != "desert"}
        return pips + len(terr) * 1.6

    ranked = sorted(candidates, key=score, reverse=True)
    return ranked[min(rank, len(ranked) - 1)]


def pick_road_for_vertex(state: GameState, vid: int) -> int:
    edges = state.legal_setup_roads(vid)
    # Prefer interior road leading toward open vertices
    return max(
        edges,
        key=lambda eid: sum(
            len(state.graph.vertex_to_hexes[v]) for v in state.graph.edge_to_vertices[eid]
        ),
    )


def pick_dice_for_roll(total: int) -> tuple[int, int]:
    mapping = {
        2: (1, 1), 3: (1, 2), 4: (1, 3), 5: (2, 3), 6: (2, 4),
        7: (3, 4), 8: (3, 5), 9: (4, 5), 10: (4, 6), 11: (5, 6), 12: (6, 6),
    }
    return mapping[total]


class FixtureBuilder:
    def __init__(self) -> None:
        self.board = build_standard_board_spec()
        self.graph = BoardGraph(self.board)
        self.seat_order: list[Color] = ["red", "blue", "orange", "white"]
        self.state = GameState(self.graph, seat_order=self.seat_order)
        self.events: list[dict] = []
        self.seq = 0
        self.turn = 0
        self.ts = 1767200000000

    def emit(self, ev: dict) -> dict:
        full = {"seq": self.seq, "turn": self.turn, "timestamp_ms": self.ts, **ev}
        self.seq += 1
        self.ts += 1800
        # Strictly validate against MatchTrace schema & GameState engine!
        trace_ev = MatchTrace.model_validate(
            {
                "schema_version": "1.0",
                "match_id": "tmp",
                "source": "synthetic",
                "created_at": "2026-12-30T20:00:00Z",
                "pov_color": "red",
                "players": [
                    {"color": "red", "name": "Alex", "seat_index": 0},
                    {"color": "blue", "name": "Maya", "seat_index": 1},
                    {"color": "orange", "name": "Sam", "seat_index": 2},
                    {"color": "white", "name": "Jordan", "seat_index": 3},
                ],
                "board": self.board.model_dump(),
                "events": [full],
            }
        ).events[0]
        self.state.apply_event(trace_ev, strict=True)
        self.events.append(full)
        return full

    def chat(self, actor: Color, text: str) -> None:
        self.emit({"type": "chat_message", "actor": actor, "text": text})

    def roll(self, actor: Color, total: int) -> None:
        d1, d2 = pick_dice_for_roll(total)
        self.emit({"type": "roll_dice", "actor": actor, "die1": d1, "die2": d2, "total": total})
        if total == 7:
            # Handle required discards cleanly for anyone > 7 cards
            for c in self.seat_order:
                p = self.state.players[c]
                tot = p.total_cards
                if tot > 7:
                    need = tot // 2
                    disc: dict[str, int] = {}
                    for r in RESOURCES:
                        take = min(p.hand[r], need)
                        if take > 0:
                            disc[r] = take
                            need -= take
                        if need == 0:
                            break
                    self.emit({"type": "discard", "actor": c, "cards": disc})

    def rob(self, actor: Color, victim: Optional[Color], prefer_hex: Optional[int] = None) -> int:
        targets = self.state.legal_robber_targets(actor)
        chosen_hex = None
        if prefer_hex is not None and any(h == prefer_hex and (victim is None or v == victim) for h, v in targets):
            chosen_hex = prefer_hex
        elif victim is not None:
            vic_hexes = [h for h, v in targets if v == victim]
            if vic_hexes:
                chosen_hex = max(vic_hexes, key=lambda hid: hex_pips(self.graph.hex_by_id[hid].number))
        if chosen_hex is None:
            chosen_hex = targets[0][0]
            victim = targets[0][1]

        self.emit({"type": "move_robber", "actor": actor, "hex_id": chosen_hex, "victim": victim})
        if victim is not None:
            vh = self.state.players[victim].hand
            avail = [r for r in RESOURCES if vh[r] > 0]
            if avail:
                # Pick resource; hide exact stolen resource when between two opponents (realistic POV!)
                res = avail[0] if (actor == "red" or victim == "red") else None
                self.emit({"type": "steal", "actor": actor, "victim": victim, "resource": res})
        return chosen_hex

    def auto_build(self, actor: Color) -> bool:
        p = self.state.players[actor]
        if p.can_afford("city") and self.state.legal_cities(actor):
            vid = max(
                self.state.legal_cities(actor),
                key=lambda v: sum(hex_pips(self.graph.hex_by_id[h].number) for h in self.graph.vertex_to_hexes[v]),
            )
            self.emit({"type": "build_city", "actor": actor, "vertex_id": vid})
            return True
        if p.can_afford("settlement") and self.state.legal_settlements(actor):
            vid = max(
                self.state.legal_settlements(actor),
                key=lambda v: sum(hex_pips(self.graph.hex_by_id[h].number) for h in self.graph.vertex_to_hexes[v]),
            )
            self.emit({"type": "build_settlement", "actor": actor, "vertex_id": vid})
            return True
        if p.can_afford("dev_card") and self.state.dev_deck_remaining > 0 and self.state.total_vp(actor) >= 5:
            card = "knight" if self.state.dev_deck_counts["knight"] > 0 else "vp"
            self.emit({"type": "buy_dev_card", "actor": actor, "card": (card if actor == "red" else None)})
            return True
        if p.can_afford("road") and self.state.legal_roads(actor):
            eid = self.state.legal_roads(actor)[0]
            self.emit({"type": "build_road", "actor": actor, "edge_id": eid})
            return True
        return False

    def end_turn(self, actor: Color) -> None:
        self.emit({"type": "end_turn", "actor": actor})
        self.turn += 1

    def productive_roll(self, prefer_color: Optional[Color] = None) -> int:
        """Mix natural 2d6 rolls with mild production bias so dice luck stays realistic."""
        natural_2d6 = [
            2, 3, 3, 4, 4, 4, 5, 5, 5, 5, 6, 6, 6, 6, 6,
            8, 8, 8, 8, 8, 9, 9, 9, 9, 10, 10, 10, 11, 11, 12,
        ]
        if self.turn % 2 == 0:
            return natural_2d6[(self.turn * 11 + len(self.events) * 3) % len(natural_2d6)]
        candidates: list[int] = []
        for h in self.graph.hexes:
            if h.id == self.state.robber_hex or h.terrain == "desert" or h.number is None:
                continue
            for vid in self.graph.hex_to_vertices[h.id]:
                occ = self.state.vertex_owner.get(vid)
                if occ is not None:
                    weight = 2 if (prefer_color is None or occ[0] == prefer_color) else 1
                    candidates.extend([h.number] * weight)
        if not candidates:
            return 8
        return candidates[(self.turn * 7 + len(self.events)) % len(candidates)]


def build_sample_match() -> MatchTrace:
    b = FixtureBuilder()

    # --- SNAKE DRAFT (Turns 0..7) ---
    v_r1 = find_best_open_vertex(b.state, "red", {"wheat", "brick", "wood"})
    b.emit({"type": "setup_settlement", "actor": "red", "vertex_id": v_r1, "round_num": 1})
    b.emit({"type": "setup_road", "actor": "red", "edge_id": pick_road_for_vertex(b.state, v_r1), "round_num": 1})
    b.turn += 1

    v_b1 = find_best_open_vertex(b.state, "blue", {"ore", "wheat"})
    b.emit({"type": "setup_settlement", "actor": "blue", "vertex_id": v_b1, "round_num": 1})
    b.emit({"type": "setup_road", "actor": "blue", "edge_id": pick_road_for_vertex(b.state, v_b1), "round_num": 1})
    b.turn += 1

    v_o1 = find_best_open_vertex(b.state, "orange", {"wood", "brick"})
    b.emit({"type": "setup_settlement", "actor": "orange", "vertex_id": v_o1, "round_num": 1})
    b.emit({"type": "setup_road", "actor": "orange", "edge_id": pick_road_for_vertex(b.state, v_o1), "round_num": 1})
    b.turn += 1

    v_w1 = find_best_open_vertex(b.state, "white", {"sheep", "wheat"})
    b.emit({"type": "setup_settlement", "actor": "white", "vertex_id": v_w1, "round_num": 1})
    b.emit({"type": "setup_road", "actor": "white", "edge_id": pick_road_for_vertex(b.state, v_w1), "round_num": 1})
    b.turn += 1

    v_w2 = find_best_open_vertex(b.state, "white", {"wood", "brick"})
    b.emit({"type": "setup_settlement", "actor": "white", "vertex_id": v_w2, "round_num": 2})
    b.emit({"type": "setup_road", "actor": "white", "edge_id": pick_road_for_vertex(b.state, v_w2), "round_num": 2})
    b.turn += 1

    v_o2 = find_best_open_vertex(b.state, "orange", {"sheep", "ore"})
    b.emit({"type": "setup_settlement", "actor": "orange", "vertex_id": v_o2, "round_num": 2})
    b.emit({"type": "setup_road", "actor": "orange", "edge_id": pick_road_for_vertex(b.state, v_o2), "round_num": 2})
    b.turn += 1

    v_b2 = find_best_open_vertex(b.state, "blue", {"wheat", "sheep", "ore"})
    b.emit({"type": "setup_settlement", "actor": "blue", "vertex_id": v_b2, "round_num": 2})
    b.emit({"type": "setup_road", "actor": "blue", "edge_id": pick_road_for_vertex(b.state, v_b2), "round_num": 2})
    b.turn += 1

    # Slightly suboptimal 2nd placement for POV (~rank 5) for meaningful placement grading
    v_r2 = find_suboptimal_vertex(b.state, rank=5)
    b.emit({"type": "setup_settlement", "actor": "red", "vertex_id": v_r2, "round_num": 2})
    b.emit({"type": "setup_road", "actor": "red", "edge_id": pick_road_for_vertex(b.state, v_r2), "round_num": 2})
    b.chat("red", "glhf everyone! went for road flexibility on my second pick")
    b.chat("blue", "glhf! ore looks pretty scarce on this board")
    b.turn += 1

    did_rejected_offer = False
    did_smart_underdog = False
    did_missed_trade = False
    did_sam_rob_red = False
    did_revenge_rob = False
    did_leader_feed = False
    did_freeze_1 = False
    did_freeze_2 = False
    sam_rob_turn = -999

    def build_or_port(actor: Color, allow_spend: bool = True, max_actions: int = 3) -> None:
        if not allow_spend:
            return
        p = b.state.players[actor]
        for _ in range(max_actions):
            if b.state.phase == "game_over":
                return
            if not b.auto_build(actor):
                traded = False
                for gr in RESOURCES:
                    rate = p.maritime_rate(gr)
                    if p.hand[gr] >= rate:
                        for rr in ("ore", "wheat", "brick", "wood", "sheep"):
                            if rr != gr and b.state.bank[rr] > 0 and p.hand[rr] < 2:
                                b.emit({
                                    "type": "maritime_trade",
                                    "actor": actor,
                                    "give_resource": gr,
                                    "give_count": rate,
                                    "receive_resource": rr,
                                    "receive_count": 1,
                                })
                                traded = True
                                break
                    if traded:
                        break
                if not traded:
                    break

    while b.state.phase != "game_over" and b.turn < 130:
        actor = b.state.active_player
        p = b.state.players[actor]

        # 1) Rejected + countered trade offer on turn 12 (Red)
        if actor == "red" and not did_rejected_offer and b.turn >= 12 and p.total_cards >= 1:
            b.roll(actor, b.productive_roll("red"))
            give_r = max(RESOURCES, key=lambda r: p.hand[r])
            want_r = "brick" if give_r != "brick" else "wheat"
            b.chat("red", f"Anyone got {want_r} for {give_r}?")
            b.emit({
                "type": "trade_offer",
                "actor": "red",
                "trade_id": "tr-1",
                "give": {give_r: 1},
                "receive": {want_r: 1},
                "target_players": ["blue", "orange", "white"],
            })
            b.emit({"type": "trade_response", "actor": "blue", "trade_id": "tr-1", "response": "decline"})
            b.emit({"type": "trade_response", "actor": "orange", "trade_id": "tr-1", "response": "decline"})
            b.emit({
                "type": "trade_offer",
                "actor": "white",
                "trade_id": "tr-1c",
                "give": {want_r: 1},
                "receive": {give_r: 2},
                "target_players": ["red"],
                "counter_of": "tr-1",
            })
            b.emit({"type": "trade_response", "actor": "red", "trade_id": "tr-1c", "response": "decline"})
            b.emit({"type": "trade_cancel", "actor": "red", "trade_id": "tr-1"})
            b.chat("white", "Too steep for 1:1 right now, would do 2:1")
            did_rejected_offer = True
            b.end_turn(actor)
            continue

        # 2) Smart Underdog 2:1 deal (Red gives 2 excess cards to trailing White for 1 card completing a build)
        if actor == "red" and did_rejected_offer and not did_smart_underdog and b.turn >= 16:
            b.roll(actor, b.productive_roll("red"))
            pw = b.state.players["white"]
            give_cands = [r for r in RESOURCES if p.hand[r] >= 2]
            recv_cands = [r for r in RESOURCES if pw.hand[r] >= 1]
            if give_cands and recv_cands:
                # Prefer receiving a resource that completes a build!
                gr = max(give_cands, key=lambda r: p.hand[r])
                rr = next((r for r in ("wheat", "ore", "brick", "wood", "sheep") if r in recv_cands and r != gr and p.hand[r] == 0), None)
                if rr is None:
                    rr = next((r for r in recv_cands if r != gr), None)
                if rr:
                    b.chat("red", f"Jordan, 2 {gr} for 1 {rr} so we both catch up?")
                    b.chat("white", "deal, helps me expand too")
                    b.emit({
                        "type": "trade_offer",
                        "actor": "red",
                        "trade_id": "tr-underdog",
                        "give": {gr: 2},
                        "receive": {rr: 1},
                        "target_players": ["white"],
                    })
                    b.emit({"type": "trade_response", "actor": "white", "trade_id": "tr-underdog", "response": "accept"})
                    b.emit({
                        "type": "trade_execute",
                        "actor": "red",
                        "trade_id": "tr-underdog",
                        "partner": "white",
                        "give": {gr: 2},
                        "receive": {rr: 1},
                    })
                    did_smart_underdog = True
                    build_or_port(actor, allow_spend=True)
                    b.end_turn(actor)
                    continue
            b.end_turn(actor)
            continue

        # 3) Orange (Sam) robs Red to set up Revenge Rob narrative
        if actor == "orange" and did_smart_underdog and not did_sam_rob_red and b.state.players["red"].total_cards > 0:
            b.roll(actor, 7)
            b.rob("orange", "red")
            b.chat("orange", "sorry Alex, needed to slow your road")
            b.chat("red", "wow ok noted lol")
            did_sam_rob_red = True
            sam_rob_turn = b.turn
            build_or_port(actor, allow_spend=True)
            b.end_turn(actor)
            continue

        # 4) Red commits Revenge Rob on Sam while Maya leads!
        if actor == "red" and did_sam_rob_red and not did_revenge_rob and b.turn <= sam_rob_turn + 8:
            b.roll(actor, 7)
            b.rob("red", "orange")
            b.chat("red", "payback for blocking me Sam!")
            b.chat("blue", "phew thought you were blocking my production!")
            did_revenge_rob = True
            b.end_turn(actor)
            continue

        # 5) Missed mutually-beneficial trade: Red banks 4:1 while Orange publicly holds the received card
        if actor == "red" and did_revenge_rob and not did_missed_trade:
            b.roll(actor, b.productive_roll("red"))
            four_cands = [r for r in RESOURCES if p.hand[r] >= 4 and p.maritime_rate(r) == 4]
            po = b.state.players["orange"]
            if four_cands:
                gr = four_cands[0]
                recv_opts = [r for r in RESOURCES if r != gr and po.hand[r] >= 1 and b.state.bank[r] > 0]
                if recv_opts:
                    rr = recv_opts[0]
                    b.chat("red", f"ugh banking 4 {gr} for 1 {rr}")
                    b.emit({
                        "type": "maritime_trade",
                        "actor": "red",
                        "give_resource": gr,
                        "give_count": 4,
                        "receive_resource": rr,
                        "receive_count": 1,
                    })
                    did_missed_trade = True
                    build_or_port(actor, allow_spend=True)
                    b.end_turn(actor)
                    continue
            if p.total_cards <= 6:
                b.end_turn(actor)
                continue

        # 6) Leader-feeding blunder: on Maya's turn when Maya leads (>= 5 VP),
        # choose a card Red gives that strictly unlocks a city or settlement!
        if actor == "blue" and did_revenge_rob and not did_leader_feed and b.state.public_vp("blue") >= 5:
            b.roll(actor, b.productive_roll("blue"))
            pb = b.state.players["blue"]
            pr = b.state.players["red"]
            chosen_pair: Optional[tuple[Resource, Resource]] = None
            for target_cost in ({"wheat": 2, "ore": 3}, {"wood": 1, "brick": 1, "sheep": 1, "wheat": 1}):
                missing = [r for r, amt in target_cost.items() if pb.hand[r] < amt]
                if len(missing) == 1:
                    need_r = missing[0]
                    if pb.hand[need_r] + 1 >= target_cost[need_r] and pr.hand[need_r] >= 1:
                        spare_b = [r for r in RESOURCES if r != need_r and pb.hand[r] > target_cost.get(r, 0)]
                        if spare_b:
                            chosen_pair = (spare_b[0], need_r)
                            break
            if chosen_pair is None:
                # Fallback: pick ore or wheat if Red holds it and Maya gives surplus sheep/wood
                for rg in ("ore", "wheat", "brick", "wood", "sheep"):
                    if pr.hand[rg] >= 1:
                        b_spare = [r for r in ("sheep", "wood", "brick", "wheat", "ore") if r != rg and pb.hand[r] >= 1]
                        if b_spare:
                            chosen_pair = (b_spare[0], rg)
                            break
            if chosen_pair is not None:
                bg, rg = chosen_pair
                b.chat("orange", "don't trade with Maya, she's running away with the game!")
                b.chat("blue", f"non-block for 1 {rg}? I'll give {bg}")
                b.emit({
                    "type": "trade_offer",
                    "actor": "blue",
                    "trade_id": "tr-leaderfeed",
                    "give": {bg: 1},
                    "receive": {rg: 1},
                    "target_players": ["red"],
                })
                b.emit({"type": "trade_response", "actor": "red", "trade_id": "tr-leaderfeed", "response": "accept"})
                b.emit({
                    "type": "trade_execute",
                    "actor": "blue",
                    "trade_id": "tr-leaderfeed",
                    "partner": "red",
                    "give": {bg: 1},
                    "receive": {rg: 1},
                })
                b.chat("red", "okay deal, just don't rob me next seven")
                did_leader_feed = True
                build_or_port(actor, allow_spend=True)
                b.end_turn(actor)
                continue

        # 7) Late-game trade embargo signal: two back-to-back declined offers by Red
        if actor == "red" and did_leader_feed and (not did_freeze_1 or not did_freeze_2) and p.total_cards >= 2:
            b.roll(actor, b.productive_roll("red"))
            gr = max(RESOURCES, key=lambda r: p.hand[r])
            rr = "ore" if gr != "ore" else "wheat"
            tid = f"tr-freeze-{b.turn}"
            b.emit({
                "type": "trade_offer",
                "actor": "red",
                "trade_id": tid,
                "give": {gr: 1},
                "receive": {rr: 1},
                "target_players": ["blue", "orange", "white"],
            })
            b.emit({"type": "trade_response", "actor": "blue", "trade_id": tid, "response": "decline"})
            b.emit({"type": "trade_response", "actor": "orange", "trade_id": tid, "response": "decline"})
            b.emit({"type": "trade_cancel", "actor": "red", "trade_id": tid})
            if not did_freeze_1:
                did_freeze_1 = True
            else:
                did_freeze_2 = True
            build_or_port(actor, allow_spend=True)
            b.end_turn(actor)
            continue

        # Regular productive turn biased slightly toward Blue so Maya wins a tight 10-8 game
        prefer: Optional[Color] = "blue" if (actor == "blue" or b.turn >= 20) else actor
        b.roll(actor, b.productive_roll(prefer))
        build_or_port(actor, allow_spend=True)
        if b.state.phase == "game_over":
            break
        b.end_turn(actor)

    winner = b.state.winner or max(b.seat_order, key=lambda c: b.state.total_vp(c))
    final_vp = {c: b.state.total_vp(c) for c in b.seat_order}
    b.chat(winner, "gg wp everyone! crazy midgame trades")
    b.emit({"type": "game_over", "actor": winner, "winner": winner, "final_vp": final_vp})

    print(
        f"Generated sample_4p_match: turns={b.turn+1}, events={len(b.events)}, winner={winner} ({final_vp}), "
        f"rejected={did_rejected_offer}, smart_underdog={did_smart_underdog}, "
        f"missed_trade={did_missed_trade}, revenge_rob={did_revenge_rob}, leader_feed={did_leader_feed}"
    )

    return MatchTrace.model_validate(
        {
            "schema_version": "1.0",
            "match_id": "sample-4p-001",
            "source": "synthetic",
            "created_at": "2026-12-30T20:15:00Z",
            "title": "Friday Ranked 4P — Ore Scarcity & Table Politics",
            "pov_color": "red",
            "pov_account": "Alex",
            "players": [
                {"color": "red", "name": "Alex", "seat_index": 0},
                {"color": "blue", "name": "Maya", "seat_index": 1},
                {"color": "orange", "name": "Sam", "seat_index": 2},
                {"color": "white", "name": "Jordan", "seat_index": 3},
            ],
            "board": b.board.model_dump(),
            "events": b.events,
        }
    )


def build_raw_colonist_fixture(trace: MatchTrace) -> dict:
    """Wrap the canonical match into a realistic raw Colonist extension capture payload."""
    color_to_id = {"red": 1, "blue": 2, "orange": 3, "white": 4}
    terr_to_id = {"desert": 0, "wood": 1, "brick": 2, "sheep": 3, "wheat": 4, "ore": 5}
    pt_to_id = {"3:1": 1, "wood": 2, "brick": 3, "sheep": 4, "wheat": 5, "ore": 6}

    ws_frames: list[dict] = [
        {
            "type": "snapshot",
            "payload": {
                "robber_hex": trace.board.initial_robber_hex,
                "tiles": [
                    {
                        "id": h.id,
                        "x": h.q,
                        "y": h.r,
                        "type": terr_to_id[h.terrain],
                        "diceNumber": h.number,
                    }
                    for h in trace.board.hexes
                ],
                "ports": [
                    {
                        "edge_id": p.edge_id,
                        "vertices": list(p.vertices),
                        "type": pt_to_id[p.port_type],
                    }
                    for p in trace.board.ports
                ],
                "players": [
                    {
                        "color": color_to_id[p.color],
                        "username": p.name,
                        "seat": p.seat_index,
                    }
                    for p in trace.players
                ],
            },
        }
    ]
    dom_logs: list[dict] = []
    name_map = {p.color: p.name for p in trace.players}

    for ev in trace.events:
        d = ev.model_dump()
        t = d.pop("type")
        if t == "chat_message":
            dom_logs.append(
                {
                    "kind": "chat",
                    "turn": d["turn"],
                    "timestamp_ms": d["timestamp_ms"],
                    "player": name_map[d["actor"]],
                    "text": d["text"],
                }
            )
        else:
            if t == "roll_dice":
                dom_logs.append(
                    {
                        "kind": "log",
                        "turn": d["turn"],
                        "timestamp_ms": d["timestamp_ms"],
                        "text": f"{name_map[d['actor']]} rolled {d['die1']} and {d['die2']}",
                    }
                )
            ws_frames.append({"type": t, "payload": d})

    return {
        "format": "colonist_raw",
        "metadata": {
            "gameId": "raw-colonist-demo-001",
            "title": "Colonist Raw Capture Demo (4P)",
            "created_at": "2026-12-30T21:00:00Z",
            "youPlayerName": "Alex",
            "youColor": 1,
        },
        "ws_frames": ws_frames,
        "dom_logs": dom_logs,
    }


def build_alt_sample_match() -> MatchTrace:
    """Generate a second distinct, 100% rules-legal 4P match played on alt account Alex_Alt (blue)."""
    terrains = [
        "wheat", "wood", "ore",
        "sheep", "ore", "brick", "sheep",
        "brick", "wheat", "desert", "wheat", "wood",
        "sheep", "wood", "ore", "brick",
        "wood", "sheep", "wheat",
    ]
    numbers: list[Optional[int]] = [
        8, 5, 9,
        10, 6, 4, 11,
        3, 9, None, 8, 10,
        5, 4, 12, 6,
        11, 2, 3,
    ]
    b = FixtureBuilder()
    b.board = build_standard_board_spec(terrains=terrains, numbers=numbers)
    b.graph = BoardGraph(b.board)
    b.state = GameState(b.graph, seat_order=b.seat_order)
    b.ts = 1767286400000

    # Snake draft — Blue (Alex_Alt) prioritizes high-pip wheat/ore + diversity
    for color, want, rnd in [
        ("red", {"wood", "brick"}, 1),
        ("blue", {"wheat", "ore", "sheep"}, 1),
        ("orange", {"brick", "sheep"}, 1),
        ("white", {"wood", "wheat"}, 1),
        ("white", {"ore", "brick"}, 2),
        ("orange", {"wheat", "ore"}, 2),
        ("blue", {"wood", "brick", "wheat"}, 2),
        ("red", {"sheep", "ore"}, 2),
    ]:
        vid = find_best_open_vertex(b.state, color, want)
        b.emit({"type": "setup_settlement", "actor": color, "vertex_id": vid, "round_num": rnd})
        b.emit({"type": "setup_road", "actor": color, "edge_id": pick_road_for_vertex(b.state, vid), "round_num": rnd})
        b.turn += 1

    b.chat("blue", "gg everyone, going for wheat/ore port tempo on the alt")
    b.chat("orange", "nice setup, let's trade early")

    did_good_trade = False
    did_rob = False
    while b.state.phase != "game_over" and b.turn < 120:
        actor = b.state.active_player
        p = b.state.players[actor]

        if actor == "blue" and not did_rob and b.turn >= 14:
            b.roll(actor, 7)
            b.rob("blue", "red")
            b.chat("blue", "blocking red before longest road runs away")
            did_rob = True
            b.auto_build(actor)
            b.end_turn(actor)
            continue

        if actor == "blue" and not did_good_trade and b.turn >= 18:
            b.roll(actor, b.productive_roll("blue"))
            po = b.state.players["orange"]
            b_spare = [r for r in RESOURCES if p.hand[r] >= 2]
            o_has = [r for r in RESOURCES if po.hand[r] >= 1]
            if b_spare and o_has:
                gr = max(b_spare, key=lambda r: p.hand[r])
                rr = next((r for r in o_has if r != gr), None)
                if rr:
                    b.chat("blue", f"Nora, 1 {gr} for 1 {rr}?")
                    b.chat("orange", "sure, works for me")
                    b.emit({
                        "type": "trade_offer",
                        "actor": "blue",
                        "trade_id": "alt-tr-1",
                        "give": {gr: 1},
                        "receive": {rr: 1},
                        "target_players": ["orange"],
                    })
                    b.emit({"type": "trade_response", "actor": "orange", "trade_id": "alt-tr-1", "response": "accept"})
                    b.emit({
                        "type": "trade_execute",
                        "actor": "blue",
                        "trade_id": "alt-tr-1",
                        "partner": "orange",
                        "give": {gr: 1},
                        "receive": {rr: 1},
                    })
                    did_good_trade = True
                    b.auto_build(actor)
                    b.end_turn(actor)
                    continue

        # Favor blue strongly enough so Alex_Alt posts a clean win for account stats
        prefer: Optional[Color] = "blue"
        b.roll(actor, b.productive_roll(prefer))
        for _ in range(3):
            if b.state.phase == "game_over":
                break
            if not b.auto_build(actor):
                traded = False
                for gr in RESOURCES:
                    rate = p.maritime_rate(gr)
                    if p.hand[gr] >= rate:
                        for rr in ("ore", "wheat", "brick", "wood", "sheep"):
                            if rr != gr and b.state.bank[rr] > 0 and p.hand[rr] < 2:
                                b.emit({
                                    "type": "maritime_trade",
                                    "actor": actor,
                                    "give_resource": gr,
                                    "give_count": rate,
                                    "receive_resource": rr,
                                    "receive_count": 1,
                                })
                                traded = True
                                break
                    if traded:
                        break
                if not traded:
                    break
        if b.state.phase == "game_over":
            break
        b.end_turn(actor)

    winner = b.state.winner or max(b.seat_order, key=lambda c: b.state.total_vp(c))
    final_vp = {c: b.state.total_vp(c) for c in b.seat_order}
    b.chat(winner, "gg! good ports and fast cities")
    b.emit({"type": "game_over", "actor": winner, "winner": winner, "final_vp": final_vp})

    print(
        f"Generated sample_4p_match_alt: turns={b.turn+1}, events={len(b.events)}, winner={winner} ({final_vp}), "
        f"good_trade={did_good_trade}, rob={did_rob}"
    )

    return MatchTrace.model_validate(
        {
            "schema_version": "1.0",
            "match_id": "sample-4p-002",
            "source": "synthetic",
            "created_at": "2026-12-31T18:30:00Z",
            "title": "Weekend Ranked 4P — Port Comeback",
            "pov_color": "white",
            "pov_account": "Alex_Alt",
            "players": [
                {"color": "red", "name": "Liam", "seat_index": 0},
                {"color": "blue", "name": "Devon", "seat_index": 1},
                {"color": "orange", "name": "Nora", "seat_index": 2},
                {"color": "white", "name": "Alex_Alt", "seat_index": 3},
            ],
            "board": b.board.model_dump(),
            "events": b.events,
        }
    )


def main() -> None:
    fixtures_dir = ROOT / "fixtures"
    fixtures_dir.mkdir(parents=True, exist_ok=True)
    trace = build_sample_match()
    (fixtures_dir / "sample_4p_match.json").write_text(trace.model_dump_json(indent=2), encoding="utf-8")

    alt_trace = build_alt_sample_match()
    (fixtures_dir / "sample_4p_match_alt.json").write_text(alt_trace.model_dump_json(indent=2), encoding="utf-8")

    raw_payload = build_raw_colonist_fixture(trace)
    (fixtures_dir / "sample_colonist_raw.json").write_text(json.dumps(raw_payload, indent=2), encoding="utf-8")
    print(f"Wrote fixtures to {fixtures_dir}")


if __name__ == "__main__":
    main()
