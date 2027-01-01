"""Engine v2 quality, regression, noise-gating, fallback, and streaming-progress tests."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from catan_review import api as api_module
from catan_review.analyzer import analyze_match
from catan_review.board import BoardGraph, build_standard_board_spec
from catan_review.cae_adapter import board_to_cae_json, build_topology_map, get_cae_engine
from catan_review.coach import CoachService
from catan_review.engine import GameState
from catan_review.evaluator import (
    evaluate_win_probs,
    expected_turns_to_win,
    grade_from_delta,
)
from catan_review.schema import (
    BoardSpec,
    HexSpec,
    MatchTrace,
    PlayerInfo,
    PortSpec,
    RollDiceEvent,
    SetupRoadEvent,
    SetupSettlementEvent,
    TradeExecuteEvent,
)
from catan_review.storage import MatchStorage

# Exact 19-hex layout from the v0.3.0 regression case (anonymous player names only)
_SCREENSHOT_TERRAINS = [
    "brick", "wood", "wheat",
    "wood", "wood", "sheep", "ore",
    "wood", "ore", "sheep", "wheat", "brick",
    "brick", "sheep", "wheat", "desert",
    "sheep", "ore", "wheat",
]
_SCREENSHOT_NUMBERS = [
    10, 8, 3,
    9, 5, 4, 6,
    12, 6, 11, 9, 2,
    11, 3, 10, None,
    4, 8, 5,
]
_SCREENSHOT_PORT_TYPES = ["3:1", "wheat", "3:1", "brick", "sheep", "ore", "3:1", "wood", "3:1"]


def _build_screenshot_board() -> BoardSpec:
    base = build_standard_board_spec()
    hexes = [
        HexSpec(id=h.id, q=h.q, r=h.r, terrain=_SCREENSHOT_TERRAINS[i], number=_SCREENSHOT_NUMBERS[i])
        for i, h in enumerate(base.hexes)
    ]
    ports = [
        PortSpec(id=p.id, edge_id=p.edge_id, vertices=p.vertices, port_type=_SCREENSHOT_PORT_TYPES[i])
        for i, p in enumerate(base.ports)
    ]
    desert_id = next(h.id for h in hexes if h.terrain == "desert")
    return BoardSpec(hexes=hexes, ports=ports, initial_robber_hex=desert_id)


def _anon_players() -> list[PlayerInfo]:
    return [
        PlayerInfo(color="red", name="Alex", seat_index=0),
        PlayerInfo(color="blue", name="Maya", seat_index=1),
        PlayerInfo(color="orange", name="Sam", seat_index=2),
        PlayerInfo(color="white", name="Jordan", seat_index=3),
    ]


def test_cae_topology_exact_bijection():
    cae = get_cae_engine()
    assert cae is not None, "Native C++20 CAE engine must be compiled and loadable"
    assert cae.elites_count == 79

    graph = BoardGraph(build_standard_board_spec())
    topo = build_topology_map(graph, cae.topology_info)

    assert len(topo.hr_to_cae_hex) == 19
    assert len(topo.hr_to_cae_node) == 54
    assert len(topo.hr_to_cae_edge) == 72

    # Round-trip bijection checks
    for hid in range(19):
        assert topo.cae_to_hr_hex[topo.hr_to_cae_hex[hid]] == hid
    for vid in range(54):
        assert topo.cae_to_hr_node[topo.hr_to_cae_node[vid]] == vid
    for eid in range(72):
        assert topo.cae_to_hr_edge[topo.hr_to_cae_edge[eid]] == eid

    bj = board_to_cae_json(graph, topo)
    assert len(bj["hexes"]) == 19
    assert len(bj["ports"]) == 9


def test_screenshot_board_opening_regression(monkeypatch):
    """Verify Engine v2 fixes the 99% Pick #1 spike, chart/card mismatch, and buggy V8 top pick."""
    monkeypatch.setenv("HEXREVIEW_PLAYOUT_SCALE", "0.5")

    board = _build_screenshot_board()
    graph = BoardGraph(board)

    # Identify exact vertices by their adjacent hex numbers+terrains (independent of vertex numbering)
    def find_vertex(expected_combos: set[tuple[int, str]]) -> int:
        for vid, hids in graph.vertex_to_hexes.items():
            combos = {
                (graph.hex_by_id[h].number, graph.hex_by_id[h].terrain)
                for h in hids
                if graph.hex_by_id[h].number is not None
            }
            if combos == expected_combos:
                return vid
        raise AssertionError(f"Could not locate vertex with {expected_combos}")

    v_played = find_vertex({(6, "ore"), (9, "wood"), (5, "wood")})
    v_buggy_v8 = find_vertex({(8, "wood"), (5, "wood"), (10, "brick")})
    v_ows_top = {
        find_vertex({(10, "wheat"), (8, "ore"), (5, "wheat")}),
        find_vertex({(6, "ore"), (9, "wheat"), (4, "sheep")}),
        find_vertex({(3, "sheep"), (10, "wheat"), (8, "ore")}),
    }
    # Pick road edge leaving v_played toward the 2:1 wood port
    wood_port_verts = {v for p in board.ports if p.port_type == "wood" for v in p.vertices}
    e_played = next(
        (
            eid
            for eid in graph.vertex_to_edges[v_played]
            if any(
                nb in wood_port_verts
                for v in graph.edge_to_vertices[eid]
                if v != v_played
                for nb in graph.vertex_to_vertices[v]
            )
        ),
        graph.vertex_to_edges[v_played][0],
    )

    trace = MatchTrace(
        match_id="regression-opening-001",
        source="synthetic",
        created_at="2026-12-31T00:00:00Z",
        title="Opening Regression Board",
        pov_color="red",
        pov_account="Alex",
        players=_anon_players(),
        board=board,
        events=[
            SetupSettlementEvent(seq=0, turn=0, actor="red", vertex_id=v_played, round_num=1),
            SetupRoadEvent(seq=1, turn=0, actor="red", edge_id=e_played, round_num=1),
        ],
    )

    report = analyze_match(trace)
    assert report.match_meta.engine_version == "2.0-cae"
    assert report.match_meta.playouts_total > 0
    assert len(report.placements) == 1

    pick = report.placements[0]
    snap0 = report.timeline[0]

    # 1. Zero 99% spike on Turn 0: all 4 seats must have realistic opening win probabilities
    for color, wp in snap0.win_probs.items():
        assert 0.08 <= wp <= 0.48, f"Unrealistic Turn 0 win prob for {color}: {wp}"
    assert abs(sum(snap0.win_probs.values()) - 1.0) < 1e-4

    # 2. Exact chart == Placement Card consistency & 25% pre-draft anchor
    assert abs(snap0.win_probs["red"] - pick.win_prob) < 1e-3
    assert abs(snap0.win_prob_deltas["red"] - (pick.win_prob - 0.25)) < 1e-3

    # 3. Strong OWS/wheat-ore spots dominate; old buggy 8-wood/5-wood/10-brick is NOT #1
    assert len(pick.top_alternatives) >= 2
    top_vid = pick.top_alternatives[0].vertex_id
    assert top_vid != v_buggy_v8, "Old buggy wood/brick spot must not be ranked #1"
    assert top_vid in v_ows_top or any(a.vertex_id in v_ows_top for a in pick.top_alternatives[:2])

    # 4. Pure-engine road check ran without hardcoded heuristics
    assert pick.best_road_edge_id is not None
    assert pick.win_prob_se is not None


def test_leader_feeding_trade_detected_by_cae(monkeypatch):
    """Giving a 9-VP leader their winning 10th-VP city ore on their turn must show huge leader boost & POV collapse."""
    monkeypatch.setenv("HEXREVIEW_PLAYOUT_SCALE", "0.5")
    board = build_standard_board_spec()
    graph = BoardGraph(board)

    v_red1, v_red2 = 17, 18
    v_blue1, v_blue2 = 44, 45
    v_org1, v_org2 = 14, 8
    v_wht1, v_wht2 = 36, 25

    def first_edge(vid: int) -> int:
        return graph.vertex_to_edges[vid][0]

    events = [
        SetupSettlementEvent(seq=0, turn=0, actor="red", vertex_id=v_red1, round_num=1),
        SetupRoadEvent(seq=1, turn=0, actor="red", edge_id=first_edge(v_red1), round_num=1),
        SetupSettlementEvent(seq=2, turn=1, actor="blue", vertex_id=v_blue1, round_num=1),
        SetupRoadEvent(seq=3, turn=1, actor="blue", edge_id=first_edge(v_blue1), round_num=1),
        SetupSettlementEvent(seq=4, turn=2, actor="orange", vertex_id=v_org1, round_num=1),
        SetupRoadEvent(seq=5, turn=2, actor="orange", edge_id=first_edge(v_org1), round_num=1),
        SetupSettlementEvent(seq=6, turn=3, actor="white", vertex_id=v_wht1, round_num=1),
        SetupRoadEvent(seq=7, turn=3, actor="white", edge_id=first_edge(v_wht1), round_num=1),
        SetupSettlementEvent(seq=8, turn=4, actor="white", vertex_id=v_wht2, round_num=2),
        SetupRoadEvent(seq=9, turn=4, actor="white", edge_id=first_edge(v_wht2), round_num=2),
        SetupSettlementEvent(seq=10, turn=5, actor="orange", vertex_id=v_org2, round_num=2),
        SetupRoadEvent(seq=11, turn=5, actor="orange", edge_id=first_edge(v_org2), round_num=2),
        SetupSettlementEvent(seq=12, turn=6, actor="blue", vertex_id=v_blue2, round_num=2),
        SetupRoadEvent(seq=13, turn=6, actor="blue", edge_id=first_edge(v_blue2), round_num=2),
        SetupSettlementEvent(seq=14, turn=7, actor="red", vertex_id=v_red2, round_num=2),
        SetupRoadEvent(seq=15, turn=7, actor="red", edge_id=first_edge(v_red2), round_num=2),
    ]

    from catan_review.cae_adapter import build_cae_state_and_known

    cae = get_cae_engine()
    assert cae is not None
    topo = cae.topology_map(graph)
    bj = board_to_cae_json(graph, topo)

    st = GameState(graph, seat_order=["red", "blue", "orange", "white"])
    for ev in events:
        st.apply_event(ev, strict=False)
    st.phase = "main"
    st.active_player = "blue"

    # Blue at 9 VP (2 cities + 3 settlements + LA = 9 VP), needs 1 ore to win on the spot!
    st.players["blue"].settlements.discard(v_blue1)
    st.players["blue"].cities.add(v_blue1)
    st.vertex_owner[v_blue1] = ("blue", "c")
    st.players["blue"].knights_played = 3
    st.largest_army_owner = "blue"
    st.largest_army_best = 3
    for v in [v for v in range(54) if st.is_vertex_open_for_settlement(v)][:3]:
        st.players["blue"].settlements.add(v)
        st.vertex_owner[v] = ("blue", "s")
    st.players["blue"].settlements.discard(v_blue2)
    st.players["blue"].cities.add(v_blue2)
    st.vertex_owner[v_blue2] = ("blue", "c")
    assert st.public_vp("blue") == 9

    # Red also at 9 VP (2 cities + 3 settlements + LR = 9 VP) holding city cards to win next turn!
    st.players["red"].settlements.discard(v_red1)
    st.players["red"].cities.add(v_red1)
    st.vertex_owner[v_red1] = ("red", "c")
    st.players["red"].settlements.discard(v_red2)
    st.players["red"].cities.add(v_red2)
    st.vertex_owner[v_red2] = ("red", "c")
    for v in [v for v in range(54) if st.is_vertex_open_for_settlement(v)][:3]:
        st.players["red"].settlements.add(v)
        st.vertex_owner[v] = ("red", "s")
    st.longest_road_owner = "red"
    st.longest_road_best = 5
    st.players["red"].longest_road_len = 5
    assert st.public_vp("red") == 9

    # Blue has 0 sheep so cannot buy a dev card; only Red holds ore; trading Red's ore lets Blue win immediately!
    st.players["blue"].hand = {"wood": 1, "brick": 0, "sheep": 0, "wheat": 2, "ore": 2}
    st.players["red"].hand = {"wood": 0, "brick": 0, "sheep": 0, "wheat": 2, "ore": 3}
    st.players["orange"].hand = {"wood": 1, "brick": 1, "sheep": 0, "wheat": 0, "ore": 0}
    st.players["white"].hand = {"wood": 0, "brick": 1, "sheep": 1, "wheat": 0, "ore": 0}

    base_snap, base_kn = build_cae_state_and_known(
        st, None, "red", topo, {}, phase="main_phase", active_seat_override=1
    )
    st_after = st.clone()
    st_after.execute_domestic_trade("blue", "red", {"wood": 1}, {"ore": 1}, strict=False)
    alt_snap, alt_kn = build_cae_state_and_known(
        st_after, None, "red", topo, {}, phase="main_phase", active_seat_override=1
    )

    res = cae.eval_paired_states(
        {
            "board": bj,
            "playouts": 200,
            "seed": 505,
            "pairs": [
                {
                    "id": "lf-check",
                    "seat": 0,
                    "observer_seat": 0,
                    "base_state": base_snap,
                    "known": base_kn,
                    "alt_states": [{"state": alt_snap, "known": alt_kn}],
                }
            ],
        }
    )
    deltas = res[0]["alternatives"][0]["deltas"]
    # Feeding the 9-VP leader their winning 10th-VP city ore must boost Blue massively and collapse Red
    assert deltas[1] > 0.25, f"Expected blue equity boost > +25%, got {deltas[1]*100:+.1f}%"
    assert deltas[0] < -0.25, f"Expected red equity loss < -25%, got {deltas[0]*100:+.1f}%"


def test_noise_gating_and_grade_from_delta():
    # Within statistical noise never penalizes a player with mistake/blunder grades
    assert grade_from_delta(-0.035, se=0.025, within_noise=True) == "A"
    assert grade_from_delta(0.0, se=0.0, played_is_best=True) == "A+"
    # Clear significant losses outside noise are graded strictly
    assert grade_from_delta(-0.14, se=0.018, within_noise=False) in ("D", "F")
    assert grade_from_delta(-0.085, se=0.015, within_noise=False) in ("C", "D")


def test_python_fallback_fixes_setup_spike_and_lr_printer(monkeypatch):
    """Ensure the Python fallback (HEXREVIEW_ENGINE=python) also has no 99% setup spike or infinite LR bug."""
    monkeypatch.setenv("HEXREVIEW_ENGINE", "python")
    assert get_cae_engine() is None

    board = _build_screenshot_board()
    graph = BoardGraph(board)
    state = GameState(graph, seat_order=["red", "blue", "orange", "white"])

    # Place Pick #1 only (still in setup phase!)
    v17 = 17
    e17 = graph.vertex_to_edges[v17][0]
    state.apply_event(SetupSettlementEvent(seq=0, turn=0, actor="red", vertex_id=v17, round_num=1), strict=False)
    state.apply_event(SetupRoadEvent(seq=1, turn=0, actor="red", edge_id=e17, round_num=1), strict=False)

    probs = evaluate_win_probs(state, rollouts=0, seed=42)
    assert abs(sum(probs.values()) - 1.0) < 1e-4
    for c, p in probs.items():
        assert 0.10 <= p <= 0.50, f"Fallback setup win prob spiked for {c}: {p}"

    # Verify LR one-time bonus does NOT act as infinite VP printer:
    # A player with only wood+brick (0 wheat/ore) at 4 roads must NOT have faster T_win than a player with strong OWS+cities
    st_lr = GameState(graph, seat_order=["red", "blue", "orange", "white"])
    st_lr.phase = "main"
    # Red: pure wood/brick road spot with 3 roads already
    v_wb = next(
        v for v in graph.vertex_to_hexes
        if {graph.hex_by_id[h].terrain for h in graph.vertex_to_hexes[v]} <= {"wood", "brick"}
        and len(graph.vertex_to_hexes[v]) == 3
    )
    st_lr.players["red"].settlements.add(v_wb)
    st_lr.vertex_owner[v_wb] = ("red", "s")
    st_lr.players["red"].longest_road_len = 4
    st_lr.players["red"].roads = set(list(range(4)))

    # Blue: strong OWS city + settlement (3 VP)
    v_ows = next(
        v for v in graph.vertex_to_hexes
        if {"ore", "wheat", "sheep"}.issubset({graph.hex_by_id[h].terrain for h in graph.vertex_to_hexes[v]})
    )
    st_lr.players["blue"].cities.add(v_ows)
    st_lr.vertex_owner[v_ows] = ("blue", "c")
    v_extra = next(v for v in range(54) if st_lr.is_vertex_open_for_settlement(v))
    st_lr.players["blue"].settlements.add(v_extra)
    st_lr.vertex_owner[v_extra] = ("blue", "s")

    assert expected_turns_to_win(st_lr, "blue") < expected_turns_to_win(st_lr, "red")


def test_api_streaming_progress_and_health_engine_v2(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HEXREVIEW_PLAYOUT_SCALE", "0.12")
    monkeypatch.setenv("LLM_PROVIDER", "none")

    test_store = MatchStorage(data_dir=str(tmp_path / "stream_api.db"))
    monkeypatch.setattr(api_module, "storage", test_store)
    monkeypatch.setattr(api_module, "coach_service", CoachService())

    with TestClient(api_module.app) as client:
        health = client.get("/api/health").json()
        assert health["engine_version"] == "2.0-cae"
        assert health["engine_elites"] == 79

        idle_prog = client.get("/api/analysis/progress").json()
        assert idle_prog["active"] is False

        # Stream demo analysis and check monotonic progress + complete report
        resp = client.post("/api/matches/demo/stream")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")

        events = [
            json.loads(line[5:].strip())
            for line in resp.text.splitlines()
            if line.startswith("data:")
        ]
        prog_events = [e for e in events if e.get("type") == "progress"]
        assert len(prog_events) >= 4
        pcts = [int(e["percent"]) for e in prog_events]
        assert pcts == sorted(pcts), f"Progress must be monotonic, got {pcts}"
        assert pcts[-1] >= 95

        assert events[-1]["type"] == "complete"
        rep = events[-1]["report"]
        assert rep["match_meta"]["engine_version"] == "2.0-cae"
        assert rep["match_meta"]["playouts_total"] > 0
        assert len(rep["placements"]) == 8

        # Stream re-analyze on stored match
        re_resp = client.post("/api/matches/sample-4p-001/reanalyze/stream")
        assert re_resp.status_code == 200
        re_events = [
            json.loads(line[5:].strip())
            for line in re_resp.text.splitlines()
            if line.startswith("data:")
        ]
        assert any(e.get("type") == "progress" for e in re_events)
        assert re_events[-1]["type"] == "complete"
        assert re_events[-1]["report"]["match_meta"]["match_id"] == "sample-4p-001"
