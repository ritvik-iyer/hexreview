"""Integration tests for FastAPI match review endpoints including clean empty DB, multi-account API, and table-talk analysis."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from catan_review import api as api_module
from catan_review.coach import CoachService
from catan_review.storage import MatchStorage

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def test_api_end_to_end_flow(tmp_path: Path, monkeypatch):
    # Isolated empty SQLite DB and offline CoachService for deterministic testing
    monkeypatch.setenv("HEXREVIEW_PLAYOUT_SCALE", "0.12")
    test_store = MatchStorage(data_dir=str(tmp_path / "clean_api.db"))
    monkeypatch.setattr(api_module, "storage", test_store)
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setattr(api_module, "coach_service", CoachService())

    with TestClient(api_module.app) as client:
        # Fresh DB starts strictly EMPTY (no dummy games seeded)
        h = client.get("/api/health")
        assert h.status_code == 200
        h_json = h.json()
        assert h_json["status"] == "ok"
        assert h_json["storage"] == "sqlite"
        assert h_json["matches_count"] == 0
        assert h_json["accounts_count"] == 0
        assert h_json["llm_provider"] == "none"

        assert client.get("/api/matches").json() == []
        assert client.get("/api/accounts").json() == []

        # Explicitly import two fixture matches
        t1 = json.loads((FIXTURES_DIR / "sample_4p_match.json").read_text())
        t2 = json.loads((FIXTURES_DIR / "sample_4p_match_alt.json").read_text())
        assert client.post("/api/matches/import", json=t1).status_code == 200
        assert client.post("/api/matches/import", json=t2).status_code == 200

        items = client.get("/api/matches").json()
        ids = {i["match_id"] for i in items}
        assert ids == {"sample-4p-001", "sample-4p-002"}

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

        # Fetch sample review report including table_talk field
        rep = client.get("/api/matches/sample-4p-001/review")
        assert rep.status_code == 200
        rep_data = rep.json()
        assert rep_data["match_meta"]["match_id"] == "sample-4p-001"
        assert rep_data["match_meta"]["pov_account"] == "Alex"
        assert len(rep_data["geometry"]["hexes"]) == 19
        assert rep_data["social_analysis"]["table_dynamics"]["table_talk"] is not None
        assert rep_data["social_analysis"]["table_dynamics"]["table_talk"]["status"] in (
            "llm_unavailable",
            "no_chat",
            "analyzed",
        )

        # Trigger POST /api/matches/{id}/analyze-social endpoint
        soc = client.post("/api/matches/sample-4p-001/analyze-social")
        assert soc.status_code == 200
        assert soc.json()["social_analysis"]["table_dynamics"]["table_talk"] is not None

        # Ask Coach grounded question anchored to leader-feed trade (or turn 10 fallback)
        lf_trade = next(
            (t for t in rep_data["social_analysis"]["trades"] if t["classification"] == "leader_feeding"),
            None,
        )
        anchor_turn = lf_trade["turn"] if lf_trade else 10
        coach = client.post(
            "/api/matches/sample-4p-001/coach",
            json={"turn": anchor_turn, "question": "Why did that trade shift win probability so much?"},
        )
        assert coach.status_code == 200
        coach_data = coach.json()
        assert len(coach_data["answer"]) > 20
        assert len(coach_data["suggested_questions"]) == 3

        # Stream Coach SSE endpoint with multi-turn history
        stream_resp = client.post(
            "/api/matches/sample-4p-001/coach/stream",
            json={
                "turn": anchor_turn,
                "question": "Compare my opening placements.",
                "history": [
                    {"role": "user", "text": "Why did that trade shift win probability so much?"},
                    {"role": "assistant", "text": coach_data["answer"]},
                ],
            },
        )
        assert stream_resp.status_code == 200
        assert stream_resp.headers["content-type"].startswith("text/event-stream")
        sse_events = [
            json.loads(line[5:].strip())
            for line in stream_resp.text.splitlines()
            if line.startswith("data:")
        ]
        assert any(ev["type"] == "delta" and len(ev["delta"]) > 10 for ev in sse_events)
        assert sse_events[-1]["type"] == "done"
        assert sse_events[-1]["mode"] == "local_engine"
        assert len(sse_events[-1]["suggested_questions"]) == 3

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


def test_api_demo_endpoint_and_import_size_limit(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HEXREVIEW_PLAYOUT_SCALE", "0.12")
    test_store = MatchStorage(data_dir=str(tmp_path / "demo_api.db"))
    monkeypatch.setattr(api_module, "storage", test_store)
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setattr(api_module, "coach_service", CoachService())

    with TestClient(api_module.app) as client:
        assert client.get("/api/matches").json() == []

        demo = client.post("/api/matches/demo")
        assert demo.status_code == 200
        demo_data = demo.json()
        assert demo_data["match_meta"]["match_id"] == "sample-4p-001"
        assert len(client.get("/api/matches").json()) == 1

        # Reject oversized payloads with 413
        monkeypatch.setattr(api_module, "MAX_IMPORT_BYTES", 512)
        huge = {"pad": "x" * 1024}
        resp = client.post("/api/matches/import", json=huge)
        assert resp.status_code == 413

        # Reject malformed JSON with 400
        bad = client.post(
            "/api/matches/import",
            content=b"{not-json",
            headers={"Content-Type": "application/json"},
        )
        assert bad.status_code == 400

