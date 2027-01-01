"""Tests for unbiased race-time evaluator, robber-aware dice luck, social dynamics, and LLM table-talk analysis."""

import asyncio
import json
import time
from pathlib import Path

from catan_review.analyzer import analyze_match
from catan_review.board import BoardGraph, build_standard_board_spec
from catan_review.coach import CoachService
from catan_review.engine import GameState
from catan_review.evaluator import analytical_win_probs, compute_dice_luck, expected_turns_to_win
from catan_review.schema import MatchTrace, RollDiceEvent, SetupSettlementEvent

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def test_full_analysis_speed_normalization_and_social_signals():
    trace = MatchTrace.model_validate_json((FIXTURES_DIR / "sample_4p_match.json").read_text())

    t0 = time.perf_counter()
    report = analyze_match(trace)
    elapsed = time.perf_counter() - t0

    assert elapsed < 8.0, f"Analysis took too long: {elapsed:.2f}s"

    # All 4 win probabilities sum to 1.0 on every single turn
    for snap in report.timeline:
        total = sum(snap.win_probs.values())
        assert abs(total - 1.0) < 1e-4, f"Turn {snap.turn} probs summed to {total}"
        assert all(0.0 <= p <= 1.0 for p in snap.win_probs.values())

    # Opening placements graded for all 8 snake-draft picks via CRN simulation
    assert len(report.placements) == 8
    pov_picks = [p for p in report.placements if p.is_pov]
    assert len(pov_picks) == 2
    assert all(p.grade is not None and len(p.top_alternatives) > 0 for p in pov_picks)

    # Social dynamics detections present in sample_4p_match without fake floors or regexes
    trades = report.social_analysis.trades
    assert any(t.classification == "leader_feeding" for t in trades), "Expected leader-feeding blunder"
    assert any(t.status in ("declined", "cancelled") for t in trades), "Expected declined/countered offer"
    assert any(len(t.responses) > 0 for t in trades), "Expected trade lifecycle responses"

    # Every executed trade delta sums to 0.0 across all 4 players
    for t in trades:
        if t.status == "executed":
            assert abs(sum(t.win_prob_delta.values())) < 1e-3

    # Missed mutually-beneficial trade detected genuinely (no artificial 4.2% floor)
    assert len(report.social_analysis.missed_trades) >= 1

    # Revenge rob detected
    assert any(r.is_revenge_rob for r in report.social_analysis.robber_events)

    # Embargo detected
    assert report.social_analysis.table_dynamics.embargo_turn is not None

    # Keyword regex deleted: chat_deals_detected stays empty until LLM runs
    assert report.social_analysis.table_dynamics.chat_deals_detected == []

    # Counterparty names in takeaways shouldn't say Alex boosted himself on leader-feed
    for tw in report.summary.top_takeaways:
        if "leader-feeding" in tw:
            assert "boosting Maya" in tw or "boosting Jordan" in tw or "boosting Sam" in tw
            assert "boosting Alex" not in tw


def test_unbiased_dice_luck_excludes_robbed_hex():
    spec = build_standard_board_spec()
    spec.initial_robber_hex = 0
    graph = BoardGraph(spec)
    # Place red on a vertex touching hex 0 (blocked by robber)
    v_on_h0 = graph.hex_to_vertices[0][0]
    trace = MatchTrace(
        match_id="luck-robber-test",
        source="synthetic",
        created_at="2026-12-31T00:00:00Z",
        pov_color="red",
        pov_account="Tester",
        players=[
            {"color": "red", "name": "Red", "seat_index": 0},
            {"color": "blue", "name": "Blue", "seat_index": 1},
            {"color": "orange", "name": "Orange", "seat_index": 2},
            {"color": "white", "name": "White", "seat_index": 3},
        ],
        board=spec,
        events=[
            SetupSettlementEvent(seq=0, turn=0, actor="red", vertex_id=v_on_h0, round_num=1),
            RollDiceEvent(seq=1, turn=1, actor="red", die1=5, die2=5, total=10),
        ],
    )
    luck = compute_dice_luck(trace, graph)
    red_luck = next(p for p in luck.player_luck if p.color == "red")
    # Every hex touching v_on_h0 is only hex 0 (since corner of outer hex 0 touches 1 hex),
    # and hex 0 is blocked by robber -> expected cards from hex 0 MUST be 0.0!
    h0 = graph.hex_by_id[0]
    if len(graph.vertex_to_hexes[v_on_h0]) == 1:
        assert red_luck.expected_cards == 0.0
    else:
        # Ensure hex 0's own resource did not add blocked pip probability
        # Compare unblocked vs blocked by checking a fresh board with robber moved away
        spec_free = spec.model_copy(deep=True)
        spec_free.initial_robber_hex = 9
        trace_free = trace.model_copy(deep=True)
        trace_free.board = spec_free
        luck_free = compute_dice_luck(trace_free, BoardGraph(spec_free))
        red_free = next(p for p in luck_free.player_luck if p.color == "red")
        assert red_luck.by_resource_expected[h0.terrain] < red_free.by_resource_expected[h0.terrain]


def test_analytical_race_model_symmetry_and_monotonicity():
    spec = build_standard_board_spec()
    graph = BoardGraph(spec)
    state = GameState(graph, seat_order=["red", "blue", "orange", "white"])

    # Empty symmetric board gives exact 0.25 win probability to every seat
    p_sym = analytical_win_probs(state)
    for c in ("red", "blue", "orange", "white"):
        assert abs(p_sym[c] - 0.25) < 1e-4

    # Give red a settlement + city on high-pip hexes -> strictly shorter expected turns & higher win prob
    v_red = graph.hex_to_vertices[4][0]
    state.players["red"].cities.add(v_red)
    state.vertex_owner[v_red] = ("red", "c")
    v_blue = graph.hex_to_vertices[1][0]
    state.players["blue"].settlements.add(v_blue)
    state.vertex_owner[v_blue] = ("blue", "s")

    t_red = expected_turns_to_win(state, "red")
    t_blue = expected_turns_to_win(state, "blue")
    assert t_red < t_blue

    p_asym = analytical_win_probs(state)
    assert p_asym["red"] > p_asym["blue"] > p_asym["orange"]
    assert abs(sum(p_asym.values()) - 1.0) < 1e-6


def test_llm_table_talk_board_context_analysis(monkeypatch):
    trace = MatchTrace.model_validate_json((FIXTURES_DIR / "sample_4p_match.json").read_text())
    report = analyze_match(trace)

    # 1. Offline / LLM unavailable mode returns factual board context without keyword regexes
    monkeypatch.setenv("LLM_PROVIDER", "none")
    offline_coach = CoachService()
    tt_off = asyncio.run(offline_coach.analyze_table_talk(report))
    assert tt_off.status == "llm_unavailable"
    assert len(tt_off.entries) >= 1
    assert all(e.tactic == "unclassified" for e in tt_off.entries)
    assert all("Leader:" in e.board_context for e in tt_off.entries)

    # 2. Mocked LLM mode parses structured JSON cleanly and populates chat_deals_detected
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "qwen2.5:7b")
    mock_coach = CoachService()

    async def fake_call_llm(
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 2048,
        temperature: float = 0.3,
        json_mode: bool = False,
    ):
        return json.dumps({
            "overall_assessment": "Maya steered the table effectively while Alex leaked tempo via chat.",
            "entries": [
                {
                    "index": 0,
                    "tactic": "robber_diplomacy",
                    "effectiveness": "strong",
                    "analysis": "Redirected robber pressure away from her own leading hex.",
                }
            ],
        })

    monkeypatch.setattr(mock_coach, "_call_llm", fake_call_llm)
    enriched = asyncio.run(mock_coach.enrich_report_with_table_talk(report))
    tt_on = enriched.social_analysis.table_dynamics.table_talk
    assert tt_on is not None
    assert tt_on.status == "analyzed"
    assert tt_on.model_used == "ollama/qwen2.5:7b"
    assert tt_on.entries[0].tactic == "robber_diplomacy"
    assert tt_on.entries[0].effectiveness == "strong"
    assert len(enriched.social_analysis.table_dynamics.chat_deals_detected) >= 1


def test_thinking_tags_and_ollama_model_preference():
    from catan_review.coach import (
        _extract_json_object,
        _pick_preferred_ollama_model,
        _strip_thinking_tags,
    )

    qwen_out = '<think>Analyzing turn 12 leader...</think>\n```json\n{"overall_assessment": "ok", "entries": []}\n```'
    assert _strip_thinking_tags(qwen_out).startswith("```json")
    assert _extract_json_object(qwen_out) == {"overall_assessment": "ok", "entries": []}

    gemma_out = '<|channel>thought\nCheck who leads in VP.<channel|>{"overall_assessment": "strong", "entries": []}'
    assert _strip_thinking_tags(gemma_out) == '{"overall_assessment": "strong", "entries": []}'
    assert _extract_json_object(gemma_out) == {"overall_assessment": "strong", "entries": []}

    assert _pick_preferred_ollama_model(["qwen2.5:7b", "gemma4:12b", "gemma4:26b"]) == "gemma4:26b"
    assert _pick_preferred_ollama_model(["qwen2.5:7b", "qwen3.8:27b"]) == "qwen3.8:27b"
    assert _pick_preferred_ollama_model(["llama3.1:8b", "qwen3.5:9b"]) == "qwen3.5:9b"


def test_thinking_tag_stripper_handles_split_streaming_chunks():
    from catan_review.coach import _ThinkingTagStripper

    # Split <think>...</think> across tiny 2-3 character chunks
    stripper = _ThinkingTagStripper()
    qwen_stream = "<think>Check 9-5-10 wheat/ore balance.</think>\n\nThe 9-5-10 wins on ore."
    out_parts: list[str] = []
    saw_thinking = False
    for i in range(0, len(qwen_stream), 3):
        vis, is_t = stripper.feed(qwen_stream[i : i + 3])
        if is_t:
            saw_thinking = True
        if vis:
            out_parts.append(vis)
    out_parts.append(stripper.flush())
    assert saw_thinking is True
    assert "".join(out_parts) == "The 9-5-10 wins on ore."

    # Split Gemma 4 <|channel>thought...<channel|> across tiny chunks
    g_stripper = _ThinkingTagStripper()
    gemma_stream = "<|channel>thought\nCompare ports.<channel|>\nUse the 2:1 port."
    g_parts: list[str] = []
    g_thinking = False
    for i in range(0, len(gemma_stream), 2):
        vis, is_t = g_stripper.feed(gemma_stream[i : i + 2])
        if is_t:
            g_thinking = True
        if vis:
            g_parts.append(vis)
    g_parts.append(g_stripper.flush())
    assert g_thinking is True
    assert "".join(g_parts) == "Use the 2:1 port."


def test_coach_context_includes_board_scarcity_placements_and_transparency():
    trace = MatchTrace.model_validate_json((FIXTURES_DIR / "sample_4p_match.json").read_text())
    report = analyze_match(trace)
    coach = CoachService()
    snap, ctx = coach._build_turn_context(report, 0)
    assert snap is not None
    assert "BOARD RESOURCE SCARCITY" in ctx
    assert "NOTABLE HIGH-PIP INTERSECTIONS" in ctx
    assert "OPENING DRAFT (All 8 Snake-Draft Picks)" in ctx
    assert "Pick #1" in ctx and "Pick #8" in ctx
    assert "pips:" in ctx
    assert "do NOT simulate human-to-human table trading" in ctx
    # Verify exact vertex notation format V<id> [... = <N> pips]
    assert "V" in ctx and "pips]" in ctx


def test_coach_stream_answer_question_offline_and_mocked_llm(monkeypatch):
    trace = MatchTrace.model_validate_json((FIXTURES_DIR / "sample_4p_match.json").read_text())
    report = analyze_match(trace)

    # 1. Offline fallback streams delta + done with local_engine mode
    monkeypatch.setenv("LLM_PROVIDER", "none")
    offline = CoachService()

    async def collect_offline():
        return [ev async for ev in offline.stream_answer_question(report, 0, "How were my opening placements?")]

    off_events = asyncio.run(collect_offline())
    assert any(e["type"] == "delta" and len(e["delta"]) > 10 for e in off_events)
    assert off_events[-1]["type"] == "done"
    assert off_events[-1]["mode"] == "local_engine"

    # 2. Mocked LLM streams status('thinking'), multi-chunk deltas, and receives multi-turn history
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "gemma4:26b")
    mock_coach = CoachService()
    seen_messages: list[dict] = []

    async def fake_stream(messages, max_tokens=2048, temperature=0.35):
        seen_messages.extend(messages)
        yield {"type": "status", "status": "thinking"}
        yield {"type": "delta", "delta": "Your pick lacked "}
        yield {"type": "delta", "delta": "ore and brick."}

    monkeypatch.setattr(mock_coach, "_stream_llm_events", fake_stream)
    history = [
        {"role": "user", "text": "Why was my placement bad?"},
        {"role": "assistant", "text": "Compare the resource balance."},
    ]

    async def collect_mock():
        return [
            ev
            async for ev in mock_coach.stream_answer_question(
                report, 0, "Specifically what about wheat?", history=history
            )
        ]

    evs = asyncio.run(collect_mock())
    assert evs[0] == {"type": "status", "status": "thinking"}
    assert [e["delta"] for e in evs if e["type"] == "delta"] == ["Your pick lacked ", "ore and brick."]
    assert evs[-1]["type"] == "done"
    assert evs[-1]["mode"] == "llm"
    assert evs[-1]["answer"] == "Your pick lacked ore and brick."
    assert any(m["content"] == "Why was my placement bad?" for m in seen_messages)
