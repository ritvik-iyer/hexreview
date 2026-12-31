"""Tests for evaluator win probabilities, placement grader, and 4P social dynamics detection."""

import time
from pathlib import Path

from catan_review.analyzer import analyze_match
from catan_review.schema import MatchTrace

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

    # Opening placements graded for all 8 snake-draft picks
    assert len(report.placements) == 8
    pov_picks = [p for p in report.placements if p.is_pov]
    assert len(pov_picks) == 2
    assert all(p.grade is not None and len(p.top_alternatives) > 0 for p in pov_picks)

    # Social dynamics detections present in sample_4p_match
    trades = report.social_analysis.trades
    assert any(t.classification == "leader_feeding" for t in trades), "Expected leader-feeding blunder"
    assert any(t.status in ("declined", "cancelled") for t in trades), "Expected declined/countered offer"
    assert any(len(t.responses) > 0 for t in trades), "Expected trade lifecycle responses"

    # Every executed trade delta sums to 0.0 across all 4 players
    for t in trades:
        if t.status == "executed":
            assert abs(sum(t.win_prob_delta.values())) < 1e-3

    # Missed mutually-beneficial trade detected
    assert len(report.social_analysis.missed_trades) >= 1

    # Revenge rob detected
    assert any(r.is_revenge_rob for r in report.social_analysis.robber_events)

    # Embargo detected
    assert report.social_analysis.table_dynamics.embargo_turn is not None

    # Counterparty names in takeaways shouldn't say Alex boosted himself on leader-feed
    for tw in report.summary.top_takeaways:
        if "leader-feeding" in tw:
            assert "boosting Maya" in tw or "boosting Jordan" in tw or "boosting Sam" in tw
            assert "boosting Alex" not in tw
