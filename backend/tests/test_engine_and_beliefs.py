"""Tests for strict fixture replay, Bayesian belief weighting, and exact dev-deck VP probability."""

import random
from pathlib import Path

from catan_review.beliefs import PublicBeliefTracker
from catan_review.board import BoardGraph, build_standard_board_spec
from catan_review.engine import GameState
from catan_review.schema import (
    BuildRoadEvent,
    BuyDevCardEvent,
    MatchTrace,
    PlayDevCardEvent,
    StealEvent,
)

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def test_sample_match_replays_strictly_to_10vp():
    trace = MatchTrace.model_validate_json((FIXTURES_DIR / "sample_4p_match.json").read_text())
    graph = BoardGraph(trace.board)
    seat_order = [p.color for p in sorted(trace.players, key=lambda x: x.seat_index)]
    state = GameState(graph, seat_order=seat_order)

    for ev in trace.events:
        state.apply_event(ev, strict=True)

    assert state.phase == "game_over"
    assert state.winner is not None
    assert state.total_vp(state.winner) >= 10


def test_belief_tracker_prunes_unknown_steal_after_build():
    spec = build_standard_board_spec()
    graph = BoardGraph(spec)
    state = GameState(graph, seat_order=["red", "blue", "orange", "white"])
    tracker = PublicBeliefTracker(["red", "blue", "orange", "white"], pov_color="red")

    state.players["blue"].hand = {"wood": 1, "brick": 1, "sheep": 0, "wheat": 0, "ore": 0}
    for w in tracker.worlds:
        w.hands["blue"] = {"wood": 1, "brick": 1, "sheep": 0, "wheat": 0, "ore": 0}

    steal_ev = StealEvent(seq=1, turn=10, actor="orange", victim="blue", resource=None)
    tracker.observe(steal_ev, {}, state)
    assert not tracker.is_exact("blue")
    assert len(tracker.worlds) == 2

    exp_blue = tracker.expected_hand("blue")
    assert abs(exp_blue["wood"] - 0.5) < 0.01
    assert abs(exp_blue["brick"] - 0.5) < 0.01

    for w in tracker.worlds:
        w.hands["orange"]["brick"] += 1
    road_ev = BuildRoadEvent(seq=2, turn=11, actor="orange", edge_id=0, free=False)
    tracker.observe(road_ev, {}, state)

    assert tracker.is_exact("blue")
    exp_blue_after = tracker.expected_hand("blue")
    assert exp_blue_after["brick"] == 1.0
    assert exp_blue_after["wood"] == 0.0

    sampled = tracker.sample_hands(random.Random(42))
    assert sampled["blue"]["brick"] == 1


def test_bayesian_belief_weighting_and_posterior_probability():
    tracker = PublicBeliefTracker(["red", "blue", "orange", "white"], pov_color="red")
    spec = build_standard_board_spec()
    graph = BoardGraph(spec)
    state = GameState(graph, seat_order=["red", "blue", "orange", "white"])

    # Blue holds 3 wood and 1 ore -> orange steals 1 card blindly
    for w in tracker.worlds:
        w.hands["blue"] = {"wood": 3, "brick": 0, "sheep": 0, "wheat": 0, "ore": 1}

    tracker.observe(StealEvent(seq=1, turn=5, actor="orange", victim="blue", resource=None), {}, state)

    exp_orange = tracker.expected_hand("orange")
    assert abs(exp_orange["wood"] - 0.75) < 1e-3
    assert abs(exp_orange["ore"] - 0.25) < 1e-3

    # Exact posterior prob orange holds ore == 0.25, wood == 0.75
    assert abs(tracker.prob_has_resource("orange", "ore") - 0.25) < 1e-3
    assert abs(tracker.prob_has_resource("orange", "wood") - 0.75) < 1e-3
    assert abs(tracker.prob_has_resource("blue", "wood", min_count=3) - 0.25) < 1e-3
    assert abs(sum(w.weight for w in tracker.worlds) - 1.0) < 1e-6


def test_hidden_opponent_dev_card_reveal_updates_vp_probability():
    spec = build_standard_board_spec()
    graph = BoardGraph(spec)
    state = GameState(graph, seat_order=["red", "blue", "orange", "white"])
    p_initial = state.remaining_vp_probability()
    assert abs(p_initial - 5.0 / 25.0) < 1e-6

    # Opponent buys 3 unknown dev cards, then reveals all 3 as Knights
    for s in range(3):
        state.players["blue"].hand = {"wood": 0, "brick": 0, "sheep": 1, "wheat": 1, "ore": 1}
        state.apply_event(BuyDevCardEvent(seq=s, turn=s + 1, actor="blue", card=None), strict=True)
    # Buying unknown cards preserves conditional VP probability (5 / 25)
    assert abs(state.remaining_vp_probability() - 5.0 / 25.0) < 1e-6

    for s in range(3):
        state.apply_event(PlayDevCardEvent(seq=10 + s * 2, turn=10 + s, actor="blue", card="knight"), strict=True)
        state.players["blue"].played_dev_this_turn = False

    # Now 3 knights are publicly eliminated from unrevealed pool -> 5 / 22 VP odds
    assert abs(state.remaining_vp_probability() - 5.0 / 22.0) < 1e-6
    assert state.dev_deck_counts["knight"] == 11
