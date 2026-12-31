"""Tests for strict fixture replay and public-information belief tracker pruning."""

import random
from pathlib import Path

from catan_review.beliefs import PublicBeliefTracker
from catan_review.board import BoardGraph, build_standard_board_spec
from catan_review.engine import GameState
from catan_review.schema import (
    BuildRoadEvent,
    MatchTrace,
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

    # Seed blue with 1 wood and 1 brick, orange with 0 cards
    state.players["blue"].hand = {"wood": 1, "brick": 1, "sheep": 0, "wheat": 0, "ore": 0}
    for w in tracker.worlds:
        w.hands["blue"] = {"wood": 1, "brick": 1, "sheep": 0, "wheat": 0, "ore": 0}

    # Unknown steal from blue by orange (POV cannot observe which card)
    steal_ev = StealEvent(seq=1, turn=10, actor="orange", victim="blue", resource=None)
    tracker.observe(steal_ev, {}, state)
    assert not tracker.is_exact("blue")
    assert len(tracker.worlds) == 2

    exp_blue = tracker.expected_hand("blue")
    assert abs(exp_blue["wood"] - 0.5) < 0.01
    assert abs(exp_blue["brick"] - 0.5) < 0.01

    # Now orange builds a road (costs 1 wood + 1 brick)! If orange had 0 cards before steal,
    # suppose orange already had 1 brick beforehand -> only stealing wood is consistent!
    for w in tracker.worlds:
        w.hands["orange"]["brick"] += 1
    road_ev = BuildRoadEvent(seq=2, turn=11, actor="orange", edge_id=0, free=False)
    tracker.observe(road_ev, {}, state)

    assert tracker.is_exact("blue")
    exp_blue_after = tracker.expected_hand("blue")
    assert exp_blue_after["brick"] == 1.0
    assert exp_blue_after["wood"] == 0.0

    # Sampling hands always returns valid non-negative integer counts
    sampled = tracker.sample_hands(random.Random(42))
    assert sampled["blue"]["brick"] == 1
