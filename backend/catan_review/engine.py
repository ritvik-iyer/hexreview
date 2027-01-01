"""Pure-Python 4-player base Catan rules engine with fast cloning for rollouts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .board import BoardGraph, hex_pips, longest_road_length
from .schema import (
    BoardSnapshot,
    COLORS,
    Color,
    DevCardType,
    MatchEvent,
    PortType,
    RESOURCES,
    Resource,
)

BUILD_COSTS: dict[str, dict[Resource, int]] = {
    "road": {"wood": 1, "brick": 1},
    "settlement": {"wood": 1, "brick": 1, "sheep": 1, "wheat": 1},
    "city": {"wheat": 2, "ore": 3},
    "dev_card": {"sheep": 1, "wheat": 1, "ore": 1},
}

INITIAL_DEV_DECK_COUNTS: dict[DevCardType, int] = {
    "knight": 14,
    "vp": 5,
    "road_building": 2,
    "year_of_plenty": 2,
    "monopoly": 2,
}

MAX_ROADS = 15
MAX_SETTLEMENTS = 5
MAX_CITIES = 4
BANK_RESOURCE_START = 19


def _empty_hand() -> dict[Resource, int]:
    return {"wood": 0, "brick": 0, "sheep": 0, "wheat": 0, "ore": 0}


@dataclass
class PlayerState:
    color: Color
    hand: dict[Resource, int] = field(default_factory=_empty_hand)
    settlements: set[int] = field(default_factory=set)
    cities: set[int] = field(default_factory=set)
    roads: set[int] = field(default_factory=set)
    dev_cards_known: dict[DevCardType, int] = field(
        default_factory=lambda: {
            "knight": 0,
            "vp": 0,
            "road_building": 0,
            "year_of_plenty": 0,
            "monopoly": 0,
        }
    )
    dev_cards_total: int = 0  # includes unknown hidden cards bought by opponents
    dev_cards_bought_this_turn: int = 0
    knights_played: int = 0
    vp_cards_known: int = 0
    longest_road_len: int = 0
    ports: set[PortType] = field(default_factory=set)
    played_dev_this_turn: bool = False
    free_roads_remaining: int = 0

    def clone(self) -> "PlayerState":
        return PlayerState(
            color=self.color,
            hand=self.hand.copy(),
            settlements=self.settlements.copy(),
            cities=self.cities.copy(),
            roads=self.roads.copy(),
            dev_cards_known=self.dev_cards_known.copy(),
            dev_cards_total=self.dev_cards_total,
            dev_cards_bought_this_turn=self.dev_cards_bought_this_turn,
            knights_played=self.knights_played,
            vp_cards_known=self.vp_cards_known,
            longest_road_len=self.longest_road_len,
            ports=self.ports.copy(),
            played_dev_this_turn=self.played_dev_this_turn,
            free_roads_remaining=self.free_roads_remaining,
        )

    @property
    def total_cards(self) -> int:
        return sum(self.hand.values())

    def can_afford(self, cost_key: str) -> bool:
        cost = BUILD_COSTS[cost_key]
        return all(self.hand[r] >= n for r, n in cost.items())

    def maritime_rate(self, resource: Resource) -> int:
        if resource in self.ports:
            return 2
        if "3:1" in self.ports:
            return 3
        return 4


class IllegalActionError(ValueError):
    """Raised when an event violates 4-player base Catan rules in strict mode."""


class GameState:
    """Mutable 4-player base Catan state with fast clone() and exact rule enforcement."""

    def __init__(self, graph: BoardGraph, seat_order: Optional[list[Color]] = None) -> None:
        self.graph = graph
        self.seat_order: list[Color] = list(seat_order) if seat_order else list(COLORS)
        self.players: dict[Color, PlayerState] = {c: PlayerState(color=c) for c in self.seat_order}
        self.bank: dict[Resource, int] = {r: BANK_RESOURCE_START for r in RESOURCES}
        self.dev_deck_remaining: int = sum(INITIAL_DEV_DECK_COUNTS.values())
        self.dev_deck_counts: dict[DevCardType, int] = INITIAL_DEV_DECK_COUNTS.copy()
        self.robber_hex: int = graph.initial_robber_hex
        self.longest_road_owner: Optional[Color] = None
        self.longest_road_best: int = 4  # must reach >= 5 to claim
        self.largest_army_owner: Optional[Color] = None
        self.largest_army_best: int = 2  # must reach >= 3 to claim
        self.turn: int = 0
        self.active_player: Color = self.seat_order[0]
        self.phase: str = "setup"  # "setup" | "main" | "game_over"
        self.winner: Optional[Color] = None
        self.last_roll: Optional[int] = None
        # O(1) vertex/edge occupancy lookup tables
        self.vertex_owner: dict[int, tuple[Color, str]] = {}  # vid -> (color, "s"|"c")
        self.edge_owner: dict[int, Color] = {}
        # Track setup state for strict validation
        self.setup_settlements_placed: dict[Color, int] = {c: 0 for c in self.seat_order}
        self.setup_roads_placed: dict[Color, int] = {c: 0 for c in self.seat_order}
        self.last_setup_vertex: dict[Color, int] = {}

    def clone(self) -> "GameState":
        gs = GameState.__new__(GameState)
        gs.graph = self.graph
        gs.seat_order = self.seat_order  # immutable order
        gs.players = {c: p.clone() for c, p in self.players.items()}
        gs.bank = self.bank.copy()
        gs.dev_deck_remaining = self.dev_deck_remaining
        gs.dev_deck_counts = self.dev_deck_counts.copy()
        gs.robber_hex = self.robber_hex
        gs.longest_road_owner = self.longest_road_owner
        gs.longest_road_best = self.longest_road_best
        gs.largest_army_owner = self.largest_army_owner
        gs.largest_army_best = self.largest_army_best
        gs.turn = self.turn
        gs.active_player = self.active_player
        gs.phase = self.phase
        gs.winner = self.winner
        gs.last_roll = self.last_roll
        gs.vertex_owner = self.vertex_owner.copy()
        gs.edge_owner = self.edge_owner.copy()
        gs.setup_settlements_placed = self.setup_settlements_placed.copy()
        gs.setup_roads_placed = self.setup_roads_placed.copy()
        gs.last_setup_vertex = self.last_setup_vertex.copy()
        return gs

    def public_vp(self, color: Color) -> int:
        p = self.players[color]
        vp = len(p.settlements) + 2 * len(p.cities)
        if self.longest_road_owner == color:
            vp += 2
        if self.largest_army_owner == color:
            vp += 2
        return vp

    def total_vp(self, color: Color) -> int:
        return self.public_vp(color) + self.players[color].vp_cards_known

    def pip_production(self, color: Color) -> dict[Resource, int]:
        p = self.players[color]
        prod: dict[Resource, int] = {r: 0 for r in RESOURCES}
        for vid in p.settlements:
            for hid in self.graph.vertex_to_hexes[vid]:
                h = self.graph.hex_by_id[hid]
                if h.terrain != "desert" and h.number is not None:
                    prod[h.terrain] += hex_pips(h.number)
        for vid in p.cities:
            for hid in self.graph.vertex_to_hexes[vid]:
                h = self.graph.hex_by_id[hid]
                if h.terrain != "desert" and h.number is not None:
                    prod[h.terrain] += 2 * hex_pips(h.number)
        return prod

    def effective_production_rates(self, color: Color, include_robber: bool = True) -> dict[Resource, float]:
        """Exact 2d6 expected resource cards gained per roll for this player."""
        p = self.players[color]
        rates: dict[Resource, float] = {r: 0.0 for r in RESOURCES}
        for vid in p.settlements:
            for hid in self.graph.vertex_to_hexes[vid]:
                if include_robber and hid == self.robber_hex:
                    continue
                h = self.graph.hex_by_id[hid]
                if h.terrain != "desert" and h.number is not None:
                    rates[h.terrain] += hex_pips(h.number) / 36.0
        for vid in p.cities:
            for hid in self.graph.vertex_to_hexes[vid]:
                if include_robber and hid == self.robber_hex:
                    continue
                h = self.graph.hex_by_id[hid]
                if h.terrain != "desert" and h.number is not None:
                    rates[h.terrain] += (2.0 * hex_pips(h.number)) / 36.0
        return rates

    def remaining_vp_probability(self) -> float:
        """Exact conditional probability that an unrevealed dev card is a Victory Point card."""
        unrevealed_held = sum(
            max(0, pl.dev_cards_total - sum(pl.dev_cards_known.values()))
            for pl in self.players.values()
        )
        total_unrevealed = self.dev_deck_remaining + unrevealed_held
        if total_unrevealed <= 0:
            return 0.0
        return max(0.0, min(1.0, self.dev_deck_counts.get("vp", 0) / float(total_unrevealed)))

    def board_snapshot(self) -> BoardSnapshot:
        settlements: dict[int, Color] = {}
        cities: dict[int, Color] = {}
        for vid, (c, kind) in self.vertex_owner.items():
            if kind == "s":
                settlements[vid] = c
            else:
                cities[vid] = c
        return BoardSnapshot(
            robber_hex=self.robber_hex,
            settlements=settlements,
            cities=cities,
            roads=dict(self.edge_owner),
        )

    def _pay_to_bank(self, color: Color, cost: dict[Resource, int], strict: bool) -> None:
        p = self.players[color]
        for r, n in cost.items():
            if p.hand[r] < n:
                if strict:
                    raise IllegalActionError(
                        f"{color} cannot afford {n} {r} (has {p.hand[r]})"
                    )
                paid = p.hand[r]
                p.hand[r] = 0
                self.bank[r] += paid
            else:
                p.hand[r] -= n
                self.bank[r] += n

    def _take_from_bank(self, color: Color, resource: Resource, count: int) -> int:
        actual = min(count, self.bank[resource])
        if actual <= 0:
            return 0
        self.bank[resource] -= actual
        self.players[color].hand[resource] += actual
        return actual

    def _recompute_longest_road(self, check_colors: Optional[list[Color]] = None) -> None:
        colors_to_check = check_colors if check_colors is not None else self.seat_order
        for c in colors_to_check:
            p = self.players[c]
            opp_verts = {vid for vid, (owner, _) in self.vertex_owner.items() if owner != c}
            p.longest_road_len = longest_road_length(self.graph, p.roads, opp_verts)

        max_len = max(self.players[c].longest_road_len for c in self.seat_order)
        if max_len < 5:
            self.longest_road_owner = None
            self.longest_road_best = 4
            return

        leaders = [c for c in self.seat_order if self.players[c].longest_road_len == max_len]
        if len(leaders) == 1:
            self.longest_road_owner = leaders[0]
            self.longest_road_best = max_len
        else:
            # Existing holder keeps on tie; if split caused drop and nobody holds, no owner
            if self.longest_road_owner in leaders:
                self.longest_road_best = max_len
            else:
                self.longest_road_owner = None
                self.longest_road_best = max_len

    def _update_largest_army(self, color: Color) -> None:
        knights = self.players[color].knights_played
        if knights >= 3 and knights > self.largest_army_best:
            self.largest_army_owner = color
            self.largest_army_best = knights

    def is_vertex_open_for_settlement(self, vid: int) -> bool:
        if vid in self.vertex_owner:
            return False
        for nbr in self.graph.vertex_to_vertices[vid]:
            if nbr in self.vertex_owner:
                return False
        return True

    def is_vertex_connected(self, color: Color, vid: int) -> bool:
        p = self.players[color]
        return any(eid in p.roads for eid in self.graph.vertex_to_edges[vid])

    def legal_setup_settlements(self) -> list[int]:
        return [vid for vid in self.graph.vertex_coords if self.is_vertex_open_for_settlement(vid)]

    def legal_setup_roads(self, vertex_id: int) -> list[int]:
        return [eid for eid in self.graph.vertex_to_edges[vertex_id] if eid not in self.edge_owner]

    def legal_settlements(self, color: Color) -> list[int]:
        p = self.players[color]
        if len(p.settlements) >= MAX_SETTLEMENTS:
            return []
        return [
            vid
            for vid in self.graph.vertex_coords
            if self.is_vertex_open_for_settlement(vid) and self.is_vertex_connected(color, vid)
        ]

    def legal_cities(self, color: Color) -> list[int]:
        p = self.players[color]
        if len(p.cities) >= MAX_CITIES:
            return []
        return sorted(p.settlements)

    def legal_roads(self, color: Color) -> list[int]:
        p = self.players[color]
        if len(p.roads) >= MAX_ROADS:
            return []
        candidates: set[int] = set()
        # From own settlements/cities
        for vid in p.settlements | p.cities:
            for eid in self.graph.vertex_to_edges[vid]:
                if eid not in self.edge_owner:
                    candidates.add(eid)
        # From own roads (unless blocked by opponent settlement/city at shared vertex)
        for road_eid in p.roads:
            for vid in self.graph.edge_to_vertices[road_eid]:
                occupant = self.vertex_owner.get(vid)
                if occupant is not None and occupant[0] != color:
                    continue
                for eid in self.graph.vertex_to_edges[vid]:
                    if eid not in self.edge_owner:
                        candidates.add(eid)
        return sorted(candidates)

    def legal_robber_targets(self, actor: Color) -> list[tuple[int, Optional[Color]]]:
        """Return all legal (hex_id, victim_or_None) choices excluding current robber hex."""
        targets: list[tuple[int, Optional[Color]]] = []
        for h in self.graph.hexes:
            if h.id == self.robber_hex:
                continue
            opponents: set[Color] = set()
            for vid in self.graph.hex_to_vertices[h.id]:
                occ = self.vertex_owner.get(vid)
                if occ is not None and occ[0] != actor:
                    if self.players[occ[0]].total_cards > 0:
                        opponents.add(occ[0])
            if opponents:
                for opp in sorted(opponents):
                    targets.append((h.id, opp))
            else:
                targets.append((h.id, None))
        return targets

    def legal_maritime_trades(self, color: Color) -> list[tuple[Resource, int, Resource]]:
        p = self.players[color]
        trades: list[tuple[Resource, int, Resource]] = []
        for give_r in RESOURCES:
            rate = p.maritime_rate(give_r)
            if p.hand[give_r] >= rate:
                for recv_r in RESOURCES:
                    if recv_r != give_r and self.bank[recv_r] > 0:
                        trades.append((give_r, rate, recv_r))
        return trades

    def distribute_roll(self, total: int) -> dict[Color, dict[Resource, int]]:
        """Apply base Catan dice roll distribution honoring robber and bank shortage."""
        self.last_roll = total
        gains: dict[Color, dict[Resource, int]] = {c: _empty_hand() for c in self.seat_order}
        if total == 7:
            return gains

        # Compute total demand per resource first (official bank shortage rule)
        demand_by_res: dict[Resource, dict[Color, int]] = {r: {} for r in RESOURCES}
        for h in self.graph.hexes:
            if h.id == self.robber_hex or h.terrain == "desert" or h.number != total:
                continue
            res: Resource = h.terrain
            for vid in self.graph.hex_to_vertices[h.id]:
                occ = self.vertex_owner.get(vid)
                if occ is not None:
                    owner, kind = occ
                    amt = 2 if kind == "c" else 1
                    demand_by_res[res][owner] = demand_by_res[res].get(owner, 0) + amt

        for res, per_player in demand_by_res.items():
            if not per_player:
                continue
            total_demand = sum(per_player.values())
            if total_demand <= self.bank[res]:
                for c, amt in per_player.items():
                    self.bank[res] -= amt
                    self.players[c].hand[res] += amt
                    gains[c][res] += amt
            elif len(per_player) == 1:
                # Single player gets whatever remains in the bank
                only_player = next(iter(per_player))
                amt = self._take_from_bank(only_player, res, per_player[only_player])
                gains[only_player][res] += amt
            # Otherwise multiple players demand more than bank holds -> none distributed
        return gains

    def apply_action_dict(self, actor: Color, action: dict[str, Any], strict: bool = False) -> None:
        """Apply a lightweight action dict (used by evaluator & rollouts)."""
        kind = action["kind"]
        p = self.players[actor]
        if kind == "build_settlement":
            vid = action["vertex_id"]
            self._pay_to_bank(actor, BUILD_COSTS["settlement"], strict)
            p.settlements.add(vid)
            self.vertex_owner[vid] = (actor, "s")
            port = self.graph.port_by_vertex.get(vid)
            if port is not None:
                p.ports.add(port)
            # Check if placing splits any opponent's road
            affected = [
                occ_c
                for eid in self.graph.vertex_to_edges[vid]
                if (occ_c := self.edge_owner.get(eid)) is not None and occ_c != actor
            ]
            if affected:
                self._recompute_longest_road(list(set(affected)))
        elif kind == "build_city":
            vid = action["vertex_id"]
            self._pay_to_bank(actor, BUILD_COSTS["city"], strict)
            p.settlements.discard(vid)
            p.cities.add(vid)
            self.vertex_owner[vid] = (actor, "c")
        elif kind == "build_road":
            eid = action["edge_id"]
            if not action.get("free", False):
                self._pay_to_bank(actor, BUILD_COSTS["road"], strict)
            p.roads.add(eid)
            self.edge_owner[eid] = actor
            self._recompute_longest_road([actor])
        elif kind == "buy_dev_card":
            self._pay_to_bank(actor, BUILD_COSTS["dev_card"], strict)
            if self.dev_deck_remaining > 0:
                self.dev_deck_remaining -= 1
                p.dev_cards_total += 1
                p.dev_cards_bought_this_turn += 1
                card = action.get("card")
                if card:
                    p.dev_cards_known[card] += 1
                    if self.dev_deck_counts.get(card, 0) > 0:
                        self.dev_deck_counts[card] -= 1
                    if card == "vp":
                        p.vp_cards_known += 1
        elif kind == "play_knight":
            p.knights_played += 1
            if p.dev_cards_total > 0:
                p.dev_cards_total -= 1
            if p.dev_cards_known["knight"] > 0:
                p.dev_cards_known["knight"] -= 1
            self._update_largest_army(actor)
            if "hex_id" in action:
                self.robber_hex = action["hex_id"]
            victim = action.get("victim")
            res = action.get("resource")
            if victim and res and self.players[victim].hand[res] > 0:
                self.players[victim].hand[res] -= 1
                p.hand[res] += 1
        elif kind == "move_robber":
            self.robber_hex = action["hex_id"]
            victim = action.get("victim")
            res = action.get("resource")
            if victim and res and self.players[victim].hand[res] > 0:
                self.players[victim].hand[res] -= 1
                p.hand[res] += 1
        elif kind == "maritime_trade":
            give_r: Resource = action["give_resource"]
            give_n: int = action["give_count"]
            recv_r: Resource = action["receive_resource"]
            recv_n: int = action.get("receive_count", 1)
            self._pay_to_bank(actor, {give_r: give_n}, strict)
            self._take_from_bank(actor, recv_r, recv_n)
        elif kind == "domestic_trade":
            partner: Color = action["partner"]
            give_d: dict[Resource, int] = action["give"]
            recv_d: dict[Resource, int] = action["receive"]
            self.execute_domestic_trade(actor, partner, give_d, recv_d, strict=strict)
        elif kind == "end_turn":
            p.dev_cards_bought_this_turn = 0
            p.played_dev_this_turn = False
            idx = (self.seat_order.index(self.active_player) + 1) % len(self.seat_order)
            self.active_player = self.seat_order[idx]
            self.turn += 1

        if self.total_vp(actor) >= 10:
            self.phase = "game_over"
            self.winner = actor

    def execute_domestic_trade(
        self,
        actor: Color,
        partner: Color,
        give: dict[Resource, int],
        receive: dict[Resource, int],
        strict: bool = True,
    ) -> None:
        pa = self.players[actor]
        pb = self.players[partner]
        for r, n in give.items():
            if n <= 0:
                continue
            if pa.hand[r] < n:
                if strict:
                    raise IllegalActionError(
                        f"{actor} lacks {n} {r} for trade with {partner} (has {pa.hand[r]})"
                    )
                xfer = pa.hand[r]
                pa.hand[r] = 0
                pb.hand[r] += xfer
            else:
                pa.hand[r] -= n
                pb.hand[r] += n
        for r, n in receive.items():
            if n <= 0:
                continue
            if pb.hand[r] < n:
                if strict:
                    raise IllegalActionError(
                        f"{partner} lacks {n} {r} for trade with {actor} (has {pb.hand[r]})"
                    )
                xfer = pb.hand[r]
                pb.hand[r] = 0
                pa.hand[r] += xfer
            else:
                pb.hand[r] -= n
                pa.hand[r] += n

    def apply_event(self, event: MatchEvent, strict: bool = True) -> dict[str, Any]:
        """Apply a canonical MatchEvent to this GameState. Returns metadata dict."""
        etype = event.type
        actor = event.actor
        p = self.players[actor]
        info: dict[str, Any] = {}

        if etype == "setup_settlement":
            vid = event.vertex_id
            if strict and not self.is_vertex_open_for_settlement(vid):
                raise IllegalActionError(f"Illegal setup settlement at vertex {vid} by {actor}")
            p.settlements.add(vid)
            self.vertex_owner[vid] = (actor, "s")
            self.setup_settlements_placed[actor] += 1
            self.last_setup_vertex[actor] = vid
            port = self.graph.port_by_vertex.get(vid)
            if port is not None:
                p.ports.add(port)
            self.active_player = actor
            self.phase = "setup"
            if event.round_num == 2:
                # Grant starting resources from adjacent non-desert hexes
                gains: dict[Resource, int] = _empty_hand()
                for hid in self.graph.vertex_to_hexes[vid]:
                    h = self.graph.hex_by_id[hid]
                    if h.terrain != "desert":
                        taken = self._take_from_bank(actor, h.terrain, 1)
                        gains[h.terrain] += taken
                info["starting_gains"] = gains

        elif etype == "setup_road":
            eid = event.edge_id
            if strict:
                if eid in self.edge_owner:
                    raise IllegalActionError(f"Edge {eid} already occupied")
                last_v = self.last_setup_vertex.get(actor)
                if last_v is not None and last_v not in self.graph.edge_to_vertices[eid]:
                    raise IllegalActionError(
                        f"Setup road {eid} does not touch setup settlement {last_v}"
                    )
            p.roads.add(eid)
            self.edge_owner[eid] = actor
            self.setup_roads_placed[actor] += 1
            self._recompute_longest_road([actor])
            if all(self.setup_roads_placed[c] >= 2 for c in self.seat_order):
                self.phase = "main"

        elif etype == "roll_dice":
            self.phase = "main"
            self.active_player = actor
            gains = self.distribute_roll(event.total)
            info["gains"] = gains

        elif etype == "discard":
            self._pay_to_bank(actor, event.cards, strict=strict)

        elif etype == "move_robber":
            if strict and event.hex_id == self.robber_hex:
                raise IllegalActionError(f"Robber must move off hex {self.robber_hex}")
            self.robber_hex = event.hex_id

        elif etype == "steal":
            victim = self.players[event.victim]
            if event.resource is not None:
                if victim.hand[event.resource] <= 0:
                    if strict:
                        raise IllegalActionError(
                            f"{event.victim} has no {event.resource} to steal"
                        )
                else:
                    victim.hand[event.resource] -= 1
                    p.hand[event.resource] += 1
            else:
                # Unknown stolen resource: leave exact distribution to Bayesian belief tracker;
                # in tolerant state replay, pick the modal resource with a turn-rotating tie-break
                # instead of systematically draining wood first.
                offset = (self.turn + len(victim.roads)) % len(RESOURCES)
                rotated = RESOURCES[offset:] + RESOURCES[:offset]
                best_r = max(rotated, key=lambda r: victim.hand[r])
                if victim.hand[best_r] > 0:
                    victim.hand[best_r] -= 1
                    p.hand[best_r] += 1

        elif etype == "build_road":
            eid = event.edge_id
            if strict:
                if eid in self.edge_owner:
                    raise IllegalActionError(f"Edge {eid} already occupied")
                if len(p.roads) >= MAX_ROADS:
                    raise IllegalActionError(f"{actor} reached road limit")
                if eid not in self.legal_roads(actor):
                    raise IllegalActionError(f"Edge {eid} is not legally connected for {actor}")
            if not event.free:
                if p.free_roads_remaining > 0:
                    p.free_roads_remaining -= 1
                else:
                    self._pay_to_bank(actor, BUILD_COSTS["road"], strict=strict)
            p.roads.add(eid)
            self.edge_owner[eid] = actor
            self._recompute_longest_road([actor])

        elif etype == "build_settlement":
            vid = event.vertex_id
            if strict:
                if len(p.settlements) >= MAX_SETTLEMENTS:
                    raise IllegalActionError(f"{actor} reached settlement limit")
                if not self.is_vertex_open_for_settlement(vid):
                    raise IllegalActionError(f"Vertex {vid} blocked by occupancy/distance rule")
                if not self.is_vertex_connected(actor, vid):
                    raise IllegalActionError(f"Vertex {vid} not connected to {actor} road")
            self._pay_to_bank(actor, BUILD_COSTS["settlement"], strict=strict)
            p.settlements.add(vid)
            self.vertex_owner[vid] = (actor, "s")
            port = self.graph.port_by_vertex.get(vid)
            if port is not None:
                p.ports.add(port)
            # Settlement may split an opponent's longest road!
            affected = [
                occ_c
                for eid in self.graph.vertex_to_edges[vid]
                if (occ_c := self.edge_owner.get(eid)) is not None and occ_c != actor
            ]
            if affected:
                self._recompute_longest_road(list(set(affected)))

        elif etype == "build_city":
            vid = event.vertex_id
            if strict:
                if vid not in p.settlements:
                    raise IllegalActionError(f"{actor} does not have a settlement at vertex {vid}")
                if len(p.cities) >= MAX_CITIES:
                    raise IllegalActionError(f"{actor} reached city limit")
            self._pay_to_bank(actor, BUILD_COSTS["city"], strict=strict)
            p.settlements.remove(vid)
            p.cities.add(vid)
            self.vertex_owner[vid] = (actor, "c")

        elif etype == "buy_dev_card":
            if strict and self.dev_deck_remaining <= 0:
                raise IllegalActionError("Development card deck is empty")
            self._pay_to_bank(actor, BUILD_COSTS["dev_card"], strict=strict)
            if self.dev_deck_remaining > 0:
                self.dev_deck_remaining -= 1
            p.dev_cards_total += 1
            p.dev_cards_bought_this_turn += 1
            if event.card is not None:
                p.dev_cards_known[event.card] += 1
                if self.dev_deck_counts.get(event.card, 0) > 0:
                    self.dev_deck_counts[event.card] -= 1
                if event.card == "vp":
                    p.vp_cards_known += 1

        elif etype == "play_dev_card":
            card = event.card
            if strict and p.played_dev_this_turn and card != "vp":
                raise IllegalActionError(f"{actor} already played a dev card this turn")
            if strict and p.dev_cards_total <= 0:
                raise IllegalActionError(f"{actor} has no dev card to play")
            was_known = p.dev_cards_known[card] > 0
            if was_known:
                p.dev_cards_known[card] -= 1
            elif self.dev_deck_counts.get(card, 0) > 0:
                self.dev_deck_counts[card] -= 1
            if p.dev_cards_total > 0 and card != "vp":
                p.dev_cards_total -= 1
            if card != "vp":
                p.played_dev_this_turn = True

            if card == "knight":
                p.knights_played += 1
                self._update_largest_army(actor)
            elif card == "road_building":
                p.free_roads_remaining += 2
            elif card == "year_of_plenty":
                for res in event.resources_taken or []:
                    self._take_from_bank(actor, res, 1)
            elif card == "monopoly" and event.monopoly_resource:
                res = event.monopoly_resource
                total_stolen = 0
                for other_c in self.seat_order:
                    if other_c == actor:
                        continue
                    amt = self.players[other_c].hand[res]
                    if event.monopoly_gains and other_c in event.monopoly_gains:
                        want = event.monopoly_gains[other_c]
                        amt = min(amt, want) if strict else want
                        if not strict:
                            self.players[other_c].hand[res] = max(
                                0, self.players[other_c].hand[res] - want
                            )
                        else:
                            self.players[other_c].hand[res] -= amt
                    else:
                        self.players[other_c].hand[res] = 0
                    total_stolen += amt
                p.hand[res] += total_stolen

        elif etype == "maritime_trade":
            if strict:
                expected_rate = p.maritime_rate(event.give_resource)
                if event.give_count < expected_rate:
                    raise IllegalActionError(
                        f"{actor} rate for {event.give_resource} is {expected_rate}:1, got {event.give_count}"
                    )
            self._pay_to_bank(actor, {event.give_resource: event.give_count}, strict=strict)
            self._take_from_bank(actor, event.receive_resource, event.receive_count)

        elif etype == "trade_execute":
            self.execute_domestic_trade(
                actor, event.partner, event.give, event.receive, strict=strict
            )

        elif etype == "end_turn":
            p.dev_cards_bought_this_turn = 0
            p.played_dev_this_turn = False
            p.free_roads_remaining = 0
            idx = (self.seat_order.index(actor) + 1) % len(self.seat_order)
            self.active_player = self.seat_order[idx]
            self.turn = max(self.turn, event.turn + 1)

        elif etype == "game_over":
            self.phase = "game_over"
            self.winner = event.winner

        # Automatically detect 10 VP win on main-phase scoring events
        if self.phase == "main" and self.total_vp(actor) >= 10:
            self.phase = "game_over"
            self.winner = actor

        # Events like trade_offer, trade_response, trade_cancel, chat_message don't mutate board
        return info
