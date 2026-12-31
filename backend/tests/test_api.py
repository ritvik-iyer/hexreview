"""Integration tests for FastAPI match review endpoints."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from catan_review.api import app

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def test_api_end_to_end_flow():
    with TestClient(app) as client:
        # Health check
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        # Seeded sample match appears in list
        m_list = client.get("/api/matches")
        assert m_list.status_code == 200
        items = m_list.json()
        assert len(items) >= 1
        assert any(i["match_id"] == "sample-4p-001" for i in items)

        # Fetch sample review report
        rep = client.get("/api/matches/sample-4p-001/review")
        assert rep.status_code == 200
        rep_data = rep.json()
        assert rep_data["match_meta"]["match_id"] == "sample-4p-001"
        assert len(rep_data["geometry"]["hexes"]) == 19

        # Ask Coach grounded question anchored to Turn 73 leader-feed trade
        lf_trade = next(t for t in rep_data["social_analysis"]["trades"] if t["classification"] == "leader_feeding")
        coach = client.post(
            "/api/matches/sample-4p-001/coach",
            json={"turn": lf_trade["turn"], "question": "Why did that trade shift win probability so much?"},
        )
        assert coach.status_code == 200
        coach_data = coach.json()
        assert len(coach_data["answer"]) > 20
        assert len(coach_data["suggested_questions"]) == 3

        # Import raw Colonist capture JSON
        raw_colonist = json.loads((FIXTURES_DIR / "sample_colonist_raw.json").read_text())
        raw_colonist["metadata"]["gameId"] = "test-api-raw-99"
        imp = client.post("/api/matches/import", json=raw_colonist)
        assert imp.status_code == 200
        imp_data = imp.json()
        assert imp_data["match_meta"]["match_id"] == "test-api-raw-99"

        # Cleanup imported match
        dl = client.delete("/api/matches/test-api-raw-99")
        assert dl.status_code == 200
