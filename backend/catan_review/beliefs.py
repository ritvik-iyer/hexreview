"""Public-information hand belief tracker with bounded variant pruning."""

from __future__ import annotations

import random
from dataclasses import dataclass

from .engine import BUILD_COSTS, GameState
from .schema import Color, MatchEvent, RESOURCES, Resource

MAX_VARIANTS = 64


def _empty_float() -> dict[Resource, float]:
    return {"wood": 0.0, "brick": 0.0, "sheep": 0.0, "wheat": 0.0, "ore": 0.0}


def _empty_int() -> dict[Resource, int]:
    return {"wood": 0, "brick": 0, "sheep": 0, "wheat": 0, "ore": 0}


@dataclass
class _World:
    hands: dict[Color, dict[Resource, int]]

    def clone(self) -> "_World":
        return _World(hands={c: h.copy() for c, h in self.hands.items()})

    def signature(self) -> tuple:
        return tuple(
            (c, tuple(self.hands[c][r] for r in RESOURCES)) for c in sorted(self.hands.keys())
        )


class PublicBeliefTracker:
    """Tracks exact known resources plus uncertain robber steals from POV's perspective.

    Never reads hidden cards that POV could not legitimately observe.
    Maintains up to MAX_VARIANTS consistent world hypotheses, pruning impossible
    branches whenever players build, trade, discard, or play monopoly.
    """

    def __init__(self, seat_order: list[Color], pov_color: Color) -> None:
        self.seat_order = list(seat_order)
        self.pov_color = pov_color
        self.worlds: list[_World] = [_World(hands={c: _empty_int() for c in seat_order})]

    def clone(self) -> "PublicBeliefTracker":
        t = PublicBeliefTracker.__new__(PublicBeliefTracker)
        t.seat_order = self.seat_order
        t.pov_color = self.pov_color
        t.worlds = [w.clone() for w in self.worlds]
        return t

    def _dedupe_and_cap(self, worlds: list[_World]) -> list[_World]:
        seen: set[tuple] = set()
        unique: list[_World] = []
        for w in worlds:
            sig = w.signature()
            if sig not in seen:
                seen.add(sig)
                unique.append(w)
        if len(unique) > MAX_VARIANTS:
            # Deterministic stride sampling keeps diverse hypotheses without bias
            step = len(unique) / MAX_VARIANTS
            unique = [unique[int(i * step)] for i in range(MAX_VARIANTS)]
        return unique

    def _apply_spend(self, actor: Color, cost: dict[Resource, int]) -> None:
        surviving: list[_World] = []
        for w in self.worlds:
            h = w.hands[actor]
            if all(h[r] >= n for r, n in cost.items()):
                nw = w.clone()
                for r, n in cost.items():
                    nw.hands[actor][r] -= n
                surviving.append(nw)
        if surviving:
            self.worlds = surviving
        else:
            # Contradiction tolerance: clamp instead of crashing
            for w in self.worlds:
                for r, n in cost.items():
                    w.hands[actor][r] = max(0, w.hands[actor][r] - n)

    def _apply_gain(self, actor: Color, gains: dict[Resource, int]) -> None:
        for w in self.worlds:
            for r, n in gains.items():
                if n > 0:
                    w.hands[actor][r] += n

    def observe(self, event: MatchEvent, engine_info: dict, state_after: GameState) -> None:
        etype = event.type
        actor = event.actor

        if etype == "setup_settlement" and event.round_num == 2:
            gains = engine_info.get("starting_gains")
            if gains:
                self._apply_gain(actor, gains)

        elif etype == "roll_dice":
            gains_by_player = engine_info.get("gains", {})
            for c, g in gains_by_player.items():
                self._apply_gain(c, g)

        elif etype == "discard":
            self._apply_spend(actor, event.cards)

        elif etype == "steal":
            victim = event.victim
            # POV knows exact stolen card when POV is thief or victim
            known_res = event.resource
            if known_res is not None:
                surviving: list[_World] = []
                for w in self.worlds:
                    if w.hands[victim][known_res] > 0:
                        nw = w.clone()
                        nw.hands[victim][known_res] -= 1
                        nw.hands[actor][known_res] += 1
                        surviving.append(nw)
                if surviving:
                    self.worlds = surviving
                else:
                    for w in self.worlds:
                        if w.hands[victim][known_res] > 0:
                            w.hands[victim][known_res] -= 1
                        w.hands[actor][known_res] += 1
            else:
                # Unknown steal between two opponents: branch over possible resources
                expanded: list[_World] = []
                for w in self.worlds:
                    candidates = [r for r in RESOURCES if w.hands[victim][r] > 0]
                    if not candidates:
                        expanded.append(w)
                        continue
                    for r in candidates:
                        nw = w.clone()
                        nw.hands[victim][r] -= 1
                        nw.hands[actor][r] += 1
                        expanded.append(nw)
                self.worlds = self._dedupe_and_cap(expanded)

        elif etype == "build_road":
            if not event.free:
                self._apply_spend(actor, BUILD_COSTS["road"])

        elif etype == "build_settlement":
            self._apply_spend(actor, BUILD_COSTS["settlement"])

        elif etype == "build_city":
            self._apply_spend(actor, BUILD_COSTS["city"])

        elif etype == "buy_dev_card":
            self._apply_spend(actor, BUILD_COSTS["dev_card"])

        elif etype == "play_dev_card":
            if event.card == "year_of_plenty" and event.resources_taken:
                g = _empty_int()
                for r in event.resources_taken:
                    g[r] += 1
                self._apply_gain(actor, g)
            elif event.card == "monopoly" and event.monopoly_resource:
                res = event.monopoly_resource
                if event.monopoly_gains:
                    surviving = []
                    for w in self.worlds:
                        ok = all(
                            w.hands[c][res] == event.monopoly_gains.get(c, 0)
                            for c in self.seat_order
                            if c != actor and c in event.monopoly_gains
                        )
                        if ok:
                            nw = w.clone()
                            gained = 0
                            for c in self.seat_order:
                                if c != actor:
                                    gained += nw.hands[c][res]
                                    nw.hands[c][res] = 0
                            nw.hands[actor][res] += gained
                            surviving.append(nw)
                    if surviving:
                        self.worlds = surviving
                    else:
                        for w in self.worlds:
                            total = 0
                            for c, amt in event.monopoly_gains.items():
                                if c != actor:
                                    w.hands[c][res] = max(0, w.hands[c][res] - amt)
                                    total += amt
                            w.hands[actor][res] += total
                else:
                    for w in self.worlds:
                        total = 0
                        for c in self.seat_order:
                            if c != actor:
                                total += w.hands[c][res]
                                w.hands[c][res] = 0
                        w.hands[actor][res] += total

        elif etype == "maritime_trade":
            self._apply_spend(actor, {event.give_resource: event.give_count})
            self._apply_gain(actor, {event.receive_resource: event.receive_count})

        elif etype == "trade_execute":
            surviving = []
            for w in self.worlds:
                ha = w.hands[actor]
                hb = w.hands[event.partner]
                if all(ha[r] >= n for r, n in event.give.items()) and all(
                    hb[r] >= n for r, n in event.receive.items()
                ):
                    nw = w.clone()
                    for r, n in event.give.items():
                        nw.hands[actor][r] -= n
                        nw.hands[event.partner][r] += n
                    for r, n in event.receive.items():
                        nw.hands[event.partner][r] -= n
                        nw.hands[actor][r] += n
                    surviving.append(nw)
            if surviving:
                self.worlds = surviving
            else:
                for w in self.worlds:
                    for r, n in event.give.items():
                        w.hands[actor][r] = max(0, w.hands[actor][r] - n)
                        w.hands[event.partner][r] += n
                    for r, n in event.receive.items():
                        w.hands[event.partner][r] = max(0, w.hands[event.partner][r] - n)
                        w.hands[actor][r] += n

        # Always keep POV hand pinned cleanly to true state (since POV knows own hand)
        pov_hand = state_after.players[self.pov_color].hand
        for w in self.worlds:
            w.hands[self.pov_color] = pov_hand.copy()

    def expected_hand(self, color: Color) -> dict[Resource, float]:
        if not self.worlds:
            return _empty_float()
        totals = _empty_float()
        n = float(len(self.worlds))
        for w in self.worlds:
            for r in RESOURCES:
                totals[r] += w.hands[color][r]
        return {r: round(totals[r] / n, 3) for r in RESOURCES}

    def is_exact(self, color: Color) -> bool:
        if len(self.worlds) <= 1:
            return True
        first = self.worlds[0].hands[color]
        return all(w.hands[color] == first for w in self.worlds[1:])

    def sample_hands(self, rng: random.Random) -> dict[Color, dict[Resource, int]]:
        w = rng.choice(self.worlds)
        return {c: h.copy() for c, h in w.hands.items()}
