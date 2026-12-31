"""Tests for Colonist.io raw capture adapter normalization and analysis."""

import json
from pathlib import Path

from catan_review.analyzer import analyze_match
from catan_review.colonist_adapter import detect_and_normalize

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
    assert len(report.timeline) > 10
    assert report.summary.leader_feeding_count >= 1
