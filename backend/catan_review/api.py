"""FastAPI server for CatanReview local post-game match review."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .analyzer import analyze_match
from .coach import CoachService
from .colonist_adapter import detect_and_normalize
from .schema import CoachRequest, CoachResponse, MatchListItem, ReviewReport
from .storage import MatchStorage

load_dotenv()

coach_service = CoachService()
storage = MatchStorage()


@asynccontextmanager
async def lifespan(app: FastAPI):
    storage.seed_sample_if_empty(lambda trace: analyze_match(trace, coach_mode=coach_service.mode))
    yield


app = FastAPI(
    title="CatanReview API",
    version="0.1.0",
    description="Local-first Colonist.io 4-player base Catan post-game match review API",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^(http://(localhost|127\.0\.0\.1)(:\d+)?|chrome-extension://.*)$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "coach_mode": coach_service.mode,
        "llm_provider": coach_service.provider,
        "matches_count": len(storage.list_matches()),
    }


@app.get("/api/matches", response_model=list[MatchListItem])
def list_matches() -> list[MatchListItem]:
    storage.seed_sample_if_empty(lambda trace: analyze_match(trace, coach_mode=coach_service.mode))
    return storage.list_matches()


@app.post("/api/matches/import", response_model=ReviewReport)
def import_match(payload: dict[str, Any]) -> ReviewReport:
    try:
        trace = detect_and_normalize(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid match payload: {exc}") from exc

    storage.save_trace(trace)
    report = analyze_match(trace, coach_mode=coach_service.mode)
    storage.save_report(report)
    return report


@app.get("/api/matches/{match_id}/review", response_model=ReviewReport)
def get_review(match_id: str, reanalyze: bool = Query(default=False)) -> ReviewReport:
    if not reanalyze:
        cached = storage.load_report(match_id)
        if cached is not None:
            return cached
    trace = storage.load_trace(match_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
    report = analyze_match(trace, coach_mode=coach_service.mode)
    storage.save_report(report)
    return report


@app.post("/api/matches/{match_id}/coach", response_model=CoachResponse)
async def ask_coach(match_id: str, req: CoachRequest) -> CoachResponse:
    report = storage.load_report(match_id)
    if report is None:
        trace = storage.load_trace(match_id)
        if trace is None:
            raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
        report = analyze_match(trace, coach_mode=coach_service.mode)
        storage.save_report(report)
    return await coach_service.answer_question(report, req.turn, req.question)


@app.delete("/api/matches/{match_id}")
def delete_match(match_id: str) -> dict[str, Any]:
    deleted = storage.delete_match(match_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
    return {"deleted": True, "match_id": match_id}
