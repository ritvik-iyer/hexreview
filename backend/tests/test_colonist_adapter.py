"""Tests for Colonist.io raw capture adapter normalization, live MessagePack state-diff replay, and diagnostics."""

import json
from pathlib import Path

from catan_review.analyzer import analyze_match
from catan_review.colonist_adapter import (
    COLONIST_SCHEMA_MAP,
    _build_live_board_and_maps,
    detect_and_normalize,
)

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def test_raw_colonist_capture_normalizes_and_analyzes():
    raw = json.loads((FIXTURES_DIR / "sample_colonist_raw.json").read_text())
    trace = detect_and_normalize(raw)

    assert trace.schema_version == "1.0"
    assert trace.source == "colonist_ws"
    assert len(trace.board.hexes) == 19
    assert len(trace.board.ports) == 9
    assert len(trace.players) == 4
    assert any(ev.type == "chat_message" for ev in trace.events)
    assert any(ev.type == "trade_execute" for ev in trace.events)

    report = analyze_match(trace)
    assert report.match_meta.source == "colonist_ws"
    assert report.match_meta.capture_warning is None
    assert len(report.timeline) > 10
    assert any(t.status == "executed" for t in report.social_analysis.trades)
    assert report.summary.key_moments_count >= 1


def test_colonist_dev_card_wire_ids_match_protocol():
    dev_map = COLONIST_SCHEMA_MAP["dev_card_id_to_type"]
    assert dev_map[11] == "knight"
    assert dev_map[12] == "vp"
    assert dev_map[13] == "monopoly"
    assert dev_map[14] == "road_building"
    assert dev_map[15] == "year_of_plenty"


def test_colonist_live_coordinate_bijection():
    live = json.loads((FIXTURES_DIR / "sample_colonist_live_msgpack.json").read_text())
    snap_frame = next(
        f for f in live["ws_frames"] if f["payload"].get("data", {}).get("type") == 4
    )
    gs = snap_frame["payload"]["data"]["payload"]["gameState"]
    board, hex_map, corner_map, edge_map = _build_live_board_and_maps(
        gs["mapState"], gs["mechanicRobberState"]
    )

    assert len(board.hexes) == 19
    assert len(set(hex_map.values())) == 19
    assert len(set(corner_map.values())) == 54
    assert len(set(edge_map.values())) == 72
    assert len(board.ports) == 9
    assert len({p.edge_id for p in board.ports}) == 9


def test_colonist_live_msgpack_full_replay_and_analysis():
    live = json.loads((FIXTURES_DIR / "sample_colonist_live_msgpack.json").read_text())
    trace = detect_and_normalize(live)

    assert trace.schema_version == "1.0"
    assert trace.source == "colonist_ws"
    assert len(trace.players) == 4
    # Color ID 4 (green) must map cleanly to a unique canonical slot without colliding on "red"
    assert len({p.color for p in trace.players}) == 4
    assert {p.name for p in trace.players} == {"Alex", "Maya", "Jordan", "Sam"}

    event_types = {ev.type for ev in trace.events}
    assert "setup_settlement" in event_types
    assert "setup_road" in event_types
    assert "roll_dice" in event_types
    assert "trade_offer" in event_types
    assert "trade_execute" in event_types
    assert "move_robber" in event_types
    assert "chat_message" in event_types
    assert "game_over" in event_types

    setup_s = [ev for ev in trace.events if ev.type == "setup_settlement"]
    setup_r = [ev for ev in trace.events if ev.type == "setup_road"]
    assert [ev.turn for ev in setup_s] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert [ev.turn for ev in setup_r] == [0, 1, 2, 3, 4, 5, 6, 7]

    first_roll = next(ev for ev in trace.events if ev.type == "roll_dice")
    assert first_roll.turn == 8

    # Every end_turn actor must match the roller of that turn (no phantom duplicate end_turn)
    rollers_by_turn = {ev.turn: ev.actor for ev in trace.events if ev.type == "roll_dice"}
    for ev in trace.events:
        if ev.type == "end_turn" and ev.turn in rollers_by_turn:
            assert ev.actor == rollers_by_turn[ev.turn]

    # Verify move_robber always receives victim backfill where steal follows
    rob_moves = [ev for ev in trace.events if ev.type == "move_robber"]
    assert len(rob_moves) >= 1
    assert any(rm.victim is not None for rm in rob_moves)

    report = analyze_match(trace)
    assert report.match_meta.capture_warning is None
    assert report.summary.overall_grade != "—"
    assert len(report.placements) == 8
    assert [p.turn for p in report.placements] == [0, 1, 2, 3, 4, 5, 6, 7]
    for idx in range(8):
        snap = report.timeline[idx]
        assert snap.phase == "setup"
        total_s = sum(p.settlements_count for p in snap.players_state.values())
        total_r = sum(p.roads_count for p in snap.players_state.values())
        assert total_s == idx + 1
        assert total_r == idx + 1
    assert len(report.timeline) > 10
    assert report.luck_stats.total_rolls > 5


def test_colonist_live_dev_card_diff_decoding():
    """Verify Monopoly (13), Road Building (14), and Year of Plenty (15) diffs decode cleanly."""
    live = json.loads((FIXTURES_DIR / "sample_colonist_live_msgpack.json").read_text())
    # Keep meta + initial snapshot and inject targeted dev card diffs
    snap = next(f for f in live["ws_frames"] if f["payload"].get("data", {}).get("type") == 4)
    minimal = {
        "format": "colonist_raw",
        "metadata": {"gameId": "dev-card-test", "account": "Alex"},
        "ws_frames": [
            snap,
            # Start turn 1 with roll
            {"direction": "in", "timestamp_ms": 1000, "payload": {"id": "130", "data": {"type": 91, "payload": {"diff": {
                "currentState": {"turnState": 2, "actionState": 0, "currentTurnPlayerColor": 1},
                "diceState": {"dice1": 3, "dice2": 3, "diceThrown": True},
                "playerStates": {"2": {"resourceCards": {"cards": [5, 5]}}},
                "gameLogState": {"10": {"from": 1, "text": {"type": 10, "playerColor": 1, "firstDice": 3, "secondDice": 3}}},
            }}}}},
            # Play Monopoly (13) on ore (5); player 2 loses 2 cards
            {"direction": "in", "timestamp_ms": 1100, "payload": {"id": "130", "data": {"type": 91, "payload": {"diff": {
                "playerStates": {"2": {"resourceCards": {"cards": []}}},
                "gameLogState": {
                    "11": {"from": 1, "text": {"type": 20, "playerColor": 1, "cardEnum": 13}},
                    "12": {"from": 1, "text": {"type": 86, "playerColor": 1, "cardEnum": 5, "amountStolen": 2}},
                },
            }}}}},
            # Play Road Building (14) and place edge 0
            {"direction": "in", "timestamp_ms": 1200, "payload": {"id": "130", "data": {"type": 91, "payload": {"diff": {
                "currentState": {"actionState": 30},
                "gameLogState": {"13": {"from": 1, "text": {"type": 20, "playerColor": 1, "cardEnum": 14}}},
            }}}}},
            {"direction": "in", "timestamp_ms": 1300, "payload": {"id": "130", "data": {"type": 91, "payload": {"diff": {
                "currentState": {"actionState": 31},
                "mapState": {"tileEdgeStates": {"0": {"owner": 1}}},
            }}}}},
            # Play Year of Plenty (15) taking wood (1) + wheat (4)
            {"direction": "in", "timestamp_ms": 1400, "payload": {"id": "130", "data": {"type": 91, "payload": {"diff": {
                "gameLogState": {
                    "14": {"from": 1, "text": {"type": 20, "playerColor": 1, "cardEnum": 15}},
                    "15": {"from": 1, "text": {"type": 21, "playerColor": 1, "cardEnums": [1, 4]}},
                },
            }}}}},
        ],
        "dom_logs": [],
    }
    trace = detect_and_normalize(minimal)
    dev_plays = [ev for ev in trace.events if ev.type == "play_dev_card"]
    assert len(dev_plays) == 3
    assert dev_plays[0].card == "monopoly"
    assert dev_plays[0].monopoly_resource == "ore"
    assert dev_plays[0].monopoly_gains == {"blue": 2}
    assert dev_plays[1].card == "road_building"
    assert dev_plays[2].card == "year_of_plenty"
    assert dev_plays[2].resources_taken == ["wood", "wheat"]
    roads = [ev for ev in trace.events if ev.type == "build_road"]
    assert len(roads) == 1 and roads[0].free is True


def test_empty_colonist_capture_emits_capture_warning():
    empty_capture = {
        "format": "colonist_raw",
        "metadata": {"gameId": "empty-capture-001", "account": "Alex"},
        "ws_frames": [
            {"direction": "in", "timestamp_ms": 1000, "payload": {"id": "136", "data": {"timestamp": 1000}}},
        ],
        "dom_logs": [],
    }
    trace = detect_and_normalize(empty_capture)
    assert trace.source == "colonist_dom"
    report = analyze_match(trace)
    assert report.match_meta.capture_warning is not None
    assert "No gameplay events" in report.match_meta.capture_warning
    assert report.summary.overall_grade == "—"
    assert report.summary.placement_grade == "—"
    assert report.summary.solo_score == 0
    assert report.summary.social_score == 0


def test_build_live_board_and_maps_ignores_sea_tiles():
    live = json.loads((FIXTURES_DIR / "sample_colonist_live_msgpack.json").read_text())
    snap_frame = next(
        f for f in live["ws_frames"] if f["payload"].get("data", {}).get("type") == 4
    )
    gs = snap_frame["payload"]["data"]["payload"]["gameState"]
    map_state = json.loads(json.dumps(gs["mapState"]))
    # Inject surrounding sea tiles (type=8) that Colonist may include in tileHexStates
    map_state["tileHexStates"]["900"] = {"x": 3, "y": -1, "type": 8, "diceNumber": 0}
    map_state["tileHexStates"]["901"] = {"x": -3, "y": 1, "type": 8, "diceNumber": 0}

    board, hex_map, corner_map, edge_map = _build_live_board_and_maps(
        map_state, gs["mechanicRobberState"]
    )
    assert len(board.hexes) == 19
    assert len(set(hex_map.values())) == 19
    assert "900" not in hex_map and "901" not in hex_map
    assert len(set(corner_map.values())) == 54
    assert len(set(edge_map.values())) == 72


def test_colonist_live_final_setup_road_in_turn_state_transition_diff():
    """Verify the 8th setup road arriving in the same diff as turnState=1 stays on turn 7."""
    live = json.loads((FIXTURES_DIR / "sample_colonist_live_msgpack.json").read_text())
    frames = json.loads(json.dumps(live["ws_frames"]))
    # Find the final setup road frame (8th setup road, frame 18 in fixture) and merge turnState=1 into it
    last_setup_road_idx = next(
        i
        for i in range(len(frames) - 1, -1, -1)
        if frames[i]["payload"].get("data", {}).get("type") == 91
        and "tileEdgeStates" in (frames[i]["payload"]["data"]["payload"]["diff"].get("mapState") or {})
        and frames[i]["payload"]["data"]["payload"]["diff"].get("currentState", {}).get("turnState") == 0
    )
    diff = frames[last_setup_road_idx]["payload"]["data"]["payload"]["diff"]
    diff["currentState"] = {"turnState": 1, "actionState": 0, "currentTurnPlayerColor": 1}

    capture = {
        "format": "colonist_raw",
        "metadata": {"gameId": "setup-transition-test", "account": "Alex"},
        "ws_frames": frames,
        "dom_logs": [],
    }
    trace = detect_and_normalize(capture)
    setup_s = [ev for ev in trace.events if ev.type == "setup_settlement"]
    setup_r = [ev for ev in trace.events if ev.type == "setup_road"]
    assert [ev.turn for ev in setup_s] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert [ev.turn for ev in setup_r] == [0, 1, 2, 3, 4, 5, 6, 7]
    turn8_roads = [ev for ev in trace.events if ev.type == "build_road" and ev.turn == 8]
    assert turn8_roads == []

    report = analyze_match(trace)
    turn7 = report.timeline[7]
    assert turn7.phase == "setup"
    assert sum(p.settlements_count for p in turn7.players_state.values()) == 8
    assert sum(p.roads_count for p in turn7.players_state.values()) == 8


def test_colonist_live_end_game_state_players_and_log_type_45_winner():
    """Verify endGameState.players winningPlayer + hidden VP and type=45 resolve exact winner."""
    live = json.loads((FIXTURES_DIR / "sample_colonist_live_msgpack.json").read_text())
    snap = next(f for f in live["ws_frames"] if f["payload"].get("data", {}).get("type") == 4)

    # Case 1: endGameState.players reveals hidden VP cards making player 3 winner despite public tie
    capture_end_players = {
        "format": "colonist_raw",
        "metadata": {"gameId": "endstate-players-test", "account": "Alex"},
        "ws_frames": [
            snap,
            {"direction": "in", "timestamp_ms": 1000, "payload": {"id": "130", "data": {"type": 91, "payload": {"diff": {
                "currentState": {"turnState": 2, "actionState": 0, "currentTurnPlayerColor": 1},
                "diceState": {"dice1": 3, "dice2": 4, "diceThrown": True},
                "gameLogState": {"10": {"from": 1, "text": {"type": 10, "playerColor": 1, "firstDice": 3, "secondDice": 4}}},
            }}}}},
            {"direction": "in", "timestamp_ms": 2000, "payload": {"id": "130", "data": {"type": 91, "payload": {"diff": {
                "playerStates": {
                    "1": {"victoryPointsState": {"0": 8}},
                    "2": {"victoryPointsState": {"0": 8}},
                    "3": {"victoryPointsState": {"0": 8}},
                    "4": {"victoryPointsState": {"0": 6}},
                },
                "endGameState": {
                    "players": {
                        "1": {"color": 1, "rank": 2, "winningPlayer": False, "victoryPoints": {"0": 8}},
                        "2": {"color": 2, "rank": 3, "winningPlayer": False, "victoryPoints": {"0": 8}},
                        "3": {"color": 3, "rank": 1, "winningPlayer": True, "victoryPoints": {"0": 5, "1": 1, "2": 1, "4": 1}},
                        "4": {"color": 4, "rank": 4, "winningPlayer": False, "victoryPoints": {"0": 6}},
                    }
                },
            }}}}},
        ],
        "dom_logs": [],
    }
    trace1 = detect_and_normalize(capture_end_players)
    go1 = next(ev for ev in trace1.events if ev.type == "game_over")
    assert go1.winner == "orange"
    assert go1.final_vp["orange"] == 10

    # Case 2: gameLogState type=45 resolves explicit winner even without endGameState
    capture_log45 = {
        "format": "colonist_raw",
        "metadata": {"gameId": "log45-winner-test", "account": "Alex"},
        "ws_frames": [
            snap,
            {"direction": "in", "timestamp_ms": 1000, "payload": {"id": "130", "data": {"type": 91, "payload": {"diff": {
                "currentState": {"turnState": 2, "actionState": 0, "currentTurnPlayerColor": 1},
                "diceState": {"dice1": 2, "dice2": 5, "diceThrown": True},
                "gameLogState": {"10": {"from": 1, "text": {"type": 10, "playerColor": 1, "firstDice": 2, "secondDice": 5}}},
            }}}}},
            {"direction": "in", "timestamp_ms": 2000, "payload": {"id": "130", "data": {"type": 91, "payload": {"diff": {
                "playerStates": {
                    "1": {"victoryPointsState": {"0": 8}},
                    "2": {"victoryPointsState": {"0": 8}},
                },
                "gameLogState": {"11": {"from": 2, "text": {"type": 45, "playerColor": 2}}},
            }}}}},
        ],
        "dom_logs": [],
    }
    trace2 = detect_and_normalize(capture_log45)
    go2 = next(ev for ev in trace2.events if ev.type == "game_over")
    assert go2.winner == "blue"
