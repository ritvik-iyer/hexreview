"""Integration tests for FastAPI match review endpoints including SQLite library and multi-account API."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from catan_review.api import app

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def test_api_end_to_end_flow():
    with TestClient(app) as client:
        # Health check reports sqlite storage and seeded matches/accounts
        h = client.get("/api/health")
        assert h.status_code == 200
        h_json = h.json()
        assert h_json["status"] == "ok"
        assert h_json["storage"] == "sqlite"
        assert h_json["matches_count"] >= 2
        assert h_json["accounts_count"] >= 2

        # Seeded sample matches appear in list
        m_list = client.get("/api/matches")
        assert m_list.status_code == 200
        items = m_list.json()
        ids = {i["match_id"] for i in items}
        assert "sample-4p-001" in ids
        assert "sample-4p-002" in ids

        # Account summary endpoint
        accts = client.get("/api/accounts")
        assert accts.status_code == 200
        acct_names = {a["account"] for a in accts.json()}
        assert "Alex" in acct_names
        assert "Alex_Alt" in acct_names

        # Filter matches by account
        alex_only = client.get("/api/matches", params={"account": "Alex"})
        assert alex_only.status_code == 200
        assert all(m["pov_account"].lower() == "alex" for m in alex_only.json())
        assert any(m["match_id"] == "sample-4p-001" for m in alex_only.json())

        # Fetch sample review report
        rep = client.get("/api/matches/sample-4p-001/review")
        assert rep.status_code == 200
        rep_data = rep.json()
        assert rep_data["match_meta"]["match_id"] == "sample-4p-001"
        assert rep_data["match_meta"]["pov_account"] == "Alex"
        assert len(rep_data["geometry"]["hexes"]) == 19

        # Ask Coach grounded question anchored to leader-feed trade
        lf_trade = next(t for t in rep_data["social_analysis"]["trades"] if t["classification"] == "leader_feeding")
        coach = client.post(
            "/api/matches/sample-4p-001/coach",
            json={"turn": lf_trade["turn"], "question": "Why did that trade shift win probability so much?"},
        )
        assert coach.status_code == 200
        coach_data = coach.json()
        assert len(coach_data["answer"]) > 20
        assert len(coach_data["suggested_questions"]) == 3

        # Import raw Colonist capture JSON with account_override
        raw_colonist = json.loads((FIXTURES_DIR / "sample_colonist_raw.json").read_text())
        raw_colonist["metadata"]["gameId"] = "test-api-raw-99"
        raw_colonist["account_override"] = "Alex_Test"
        imp = client.post("/api/matches/import", json=raw_colonist)
        assert imp.status_code == 200
        imp_data = imp.json()
        assert imp_data["match_meta"]["match_id"] == "test-api-raw-99"
        assert imp_data["match_meta"]["pov_account"] == "Alex_Test"

        # PATCH metadata to rename account tag
        patched = client.patch(
            "/api/matches/test-api-raw-99",
            json={"pov_account": "Alex_Main", "title": "Updated Test Match"},
        )
        assert patched.status_code == 200
        p_json = patched.json()
        assert p_json["pov_account"] == "Alex_Main"
        assert p_json["title"] == "Updated Test Match"

        # Cleanup imported match
        dl = client.delete("/api/matches/test-api-raw-99")
        assert dl.status_code == 200

        # Import live Colonist MessagePack wire-format capture
        live_colonist = json.loads((FIXTURES_DIR / "sample_colonist_live_msgpack.json").read_text())
        live_colonist["metadata"]["gameId"] = "test-api-live-100"
        live_imp = client.post("/api/matches/import", json=live_colonist)
        assert live_imp.status_code == 200
        live_data = live_imp.json()
        assert live_data["match_meta"]["match_id"] == "test-api-live-100"
        assert live_data["match_meta"]["source"] == "colonist_ws"
        assert live_data["match_meta"]["capture_warning"] is None
        assert live_data["summary"]["total_turns"] > 10
        assert live_data["summary"]["overall_grade"] != "—"

        dl_live = client.delete("/api/matches/test-api-live-100")
        assert dl_live.status_code == 200
