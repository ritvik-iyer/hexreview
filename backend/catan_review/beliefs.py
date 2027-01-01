"""Public-information Bayesian hand belief tracker with weighted variant pruning."""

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
    weight: float = 1.0

    def clone(self) -> "_World":
        return _World(
            hands={c: h.copy() for c, h in self.hands.items()},
            weight=self.weight,
        )

    def signature(self) -> tuple:
        return tuple(
            (c, tuple(self.hands[c][r] for r in RESOURCES)) for c in sorted(self.hands.keys())
        )


def _normalize_weights(worlds: list[_World]) -> list[_World]:
    if not worlds:
        return []
    total = sum(max(0.0, w.weight) for w in worlds)
    if total <= 0.0:
        uniform = 1.0 / float(len(worlds))
        for w in worlds:
            w.weight = uniform
        return worlds
    inv = 1.0 / total
    for w in worlds:
        w.weight = max(0.0, w.weight) * inv
    return worlds


class PublicBeliefTracker:
    """Tracks exact known resources plus probability-weighted robber steal beliefs.

    Never reads hidden cards that POV could not legitimately observe.
    Maintains up to MAX_VARIANTS consistent weighted world hypotheses, merging
    identical states by summing probability mass and conditioning weights via
    Bayes' rule whenever players build, trade, discard, or play monopoly.
    """

    def __init__(self, seat_order: list[Color], pov_color: Color) -> None:
        self.seat_order = list(seat_order)
        self.pov_color = pov_color
        self.worlds: list[_World] = [_World(hands={c: _empty_int() for c in seat_order}, weight=1.0)]

    def clone(self) -> "PublicBeliefTracker":
        t = PublicBeliefTracker.__new__(PublicBeliefTracker)
        t.seat_order = self.seat_order
        t.pov_color = self.pov_color
        t.worlds = [w.clone() for w in self.worlds]
        return t

    def _dedupe_and_cap(self, worlds: list[_World]) -> list[_World]:
        merged: dict[tuple, _World] = {}
        for w in worlds:
            sig = w.signature()
            existing = merged.get(sig)
            if existing is None:
                merged[sig] = w.clone()
            else:
                existing.weight += w.weight
        unique = sorted(merged.values(), key=lambda w: w.weight, reverse=True)
        if len(unique) > MAX_VARIANTS:
            unique = unique[:MAX_VARIANTS]
        return _normalize_weights(unique)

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
            self.worlds = _normalize_weights(surviving)
        else:
            # Contradiction tolerance: clamp instead of crashing
            for w in self.worlds:
                for r, n in cost.items():
                    w.hands[actor][r] = max(0, w.hands[actor][r] - n)
            self.worlds = _normalize_weights(self.worlds)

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
            known_res = event.resource
            if known_res is not None:
                surviving: list[_World] = []
                for w in self.worlds:
                    cnt = w.hands[victim][known_res]
                    if cnt > 0:
                        nw = w.clone()
                        nw.hands[victim][known_res] -= 1
                        nw.hands[actor][known_res] += 1
                        surviving.append(nw)
                if surviving:
                    self.worlds = _normalize_weights(surviving)
                else:
                    for w in self.worlds:
                        if w.hands[victim][known_res] > 0:
                            w.hands[victim][known_res] -= 1
                        w.hands[actor][known_res] += 1
                    self.worlds = _normalize_weights(self.worlds)
            else:
                # Unknown steal between two opponents: exact combinatorial draw probability
                expanded: list[_World] = []
                for w in self.worlds:
                    total_cards = sum(w.hands[victim].values())
                    if total_cards <= 0:
                        expanded.append(w.clone())
                        continue
                    for r in RESOURCES:
                        cnt = w.hands[victim][r]
                        if cnt <= 0:
                            continue
                        nw = w.clone()
                        nw.hands[victim][r] -= 1
                        nw.hands[actor][r] += 1
                        nw.weight = w.weight * (cnt / float(total_cards))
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
                        self.worlds = _normalize_weights(surviving)
                    else:
                        for w in self.worlds:
                            total = 0
                            for c, amt in event.monopoly_gains.items():
                                if c != actor:
                                    w.hands[c][res] = max(0, w.hands[c][res] - amt)
                                    total += amt
                            w.hands[actor][res] += total
                        self.worlds = _normalize_weights(self.worlds)
                else:
                    for w in self.worlds:
                        total = 0
                        for c in self.seat_order:
                            if c != actor:
                                total += w.hands[c][res]
                                w.hands[c][res] = 0
                        w.hands[actor][res] += total
                    self.worlds = _normalize_weights(self.worlds)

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
                self.worlds = _normalize_weights(surviving)
            else:
                for w in self.worlds:
                    for r, n in event.give.items():
                        w.hands[actor][r] = max(0, w.hands[actor][r] - n)
                        w.hands[event.partner][r] += n
                    for r, n in event.receive.items():
                        w.hands[event.partner][r] = max(0, w.hands[event.partner][r] - n)
                        w.hands[actor][r] += n
                self.worlds = _normalize_weights(self.worlds)

        # Always keep POV hand pinned cleanly to true state (since POV knows own hand)
        pov_hand = state_after.players[self.pov_color].hand
        for w in self.worlds:
            w.hands[self.pov_color] = pov_hand.copy()

    def expected_hand(self, color: Color) -> dict[Resource, float]:
        if not self.worlds:
            return _empty_float()
        totals = _empty_float()
        for w in self.worlds:
            wt = w.weight
            for r in RESOURCES:
                totals[r] += wt * w.hands[color][r]
        return {r: round(totals[r], 3) for r in RESOURCES}

    def prob_has_resource(self, color: Color, resource: Resource, min_count: int = 1) -> float:
        """Exact posterior probability that `color` holds at least `min_count` of `resource`."""
        if not self.worlds:
            return 0.0
        return round(
            sum(w.weight for w in self.worlds if w.hands[color][resource] >= min_count),
            4,
        )

    def most_likely_hands(self) -> dict[Color, dict[Resource, int]]:
        """Return integer hands from the highest-probability consistent world."""
        if not self.worlds:
            return {c: _empty_int() for c in self.seat_order}
        best = max(self.worlds, key=lambda w: w.weight)
        return {c: h.copy() for c, h in best.hands.items()}

    def is_exact(self, color: Color) -> bool:
        if len(self.worlds) <= 1:
            return True
        first = self.worlds[0].hands[color]
        return all(w.hands[color] == first for w in self.worlds[1:])

    def sample_hands(self, rng: random.Random) -> dict[Color, dict[Resource, int]]:
        if len(self.worlds) == 1:
            return {c: h.copy() for c, h in self.worlds[0].hands.items()}
        weights = [max(0.0, w.weight) for w in self.worlds]
        chosen = rng.choices(self.worlds, weights=weights, k=1)[0]
        return {c: h.copy() for c, h in chosen.hands.items()}
