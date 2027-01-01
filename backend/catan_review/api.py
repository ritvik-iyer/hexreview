"""FastAPI server for HexReview local post-game match review."""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from .analyzer import analyze_match
from .coach import CoachService
from .colonist_adapter import detect_and_normalize
from .schema import (
    AccountSummary,
    CoachRequest,
    CoachResponse,
    MatchListItem,
    MatchUpdateRequest,
    ReviewReport,
)
from .storage import MatchStorage

load_dotenv()

MAX_IMPORT_BYTES = 20 * 1024 * 1024  # 20 MB
DEMO_FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "sample_4p_match.json"

coach_service = CoachService()
storage = MatchStorage()


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(
    title="HexReview API",
    version="0.3.0",
    description="Unofficial local-first post-game match review API for 4-player hex strategy games on Colonist.io",
    lifespan=lifespan,
)

_extra_origins = [
    o.strip() for o in os.getenv("HEXREVIEW_CORS_ORIGINS", "").split(",") if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_extra_origins,
    allow_origin_regex=r"^(http://(localhost|127\.0\.0\.1)(:\d+)?|chrome-extension://.*)$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "storage": "sqlite",
        "coach_mode": coach_service.mode,
        "llm_provider": coach_service.active_provider,
        "llm_model": coach_service.active_model,
        "matches_count": storage.count_matches(),
        "accounts_count": len(storage.list_accounts()),
    }


@app.get("/api/accounts", response_model=list[AccountSummary])
def list_accounts() -> list[AccountSummary]:
    return storage.list_accounts()


@app.get("/api/matches", response_model=list[MatchListItem])
def list_matches(
    account: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
) -> list[MatchListItem]:
    return storage.list_matches(account=account, search=search)


@app.post("/api/matches/demo", response_model=ReviewReport)
async def load_demo_match() -> ReviewReport:
    """Opt-in endpoint to analyze and save the bundled synthetic sample match."""
    if not DEMO_FIXTURE_PATH.is_file():
        raise HTTPException(status_code=404, detail="Bundled sample match fixture not found.")
    try:
        payload = json.loads(DEMO_FIXTURE_PATH.read_text(encoding="utf-8"))
        trace = detect_and_normalize(payload)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load sample match: {exc}") from exc

    report = analyze_match(trace, coach_mode=coach_service.mode)
    report = await coach_service.enrich_report_with_table_talk(report)
    storage.save_match(trace, report)
    return report


@app.post("/api/matches/import", response_model=ReviewReport)
async def import_match(request: Request) -> ReviewReport:
    cl_header = request.headers.get("content-length")
    if cl_header:
        try:
            if int(cl_header) > MAX_IMPORT_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Match payload exceeds {MAX_IMPORT_BYTES // (1024 * 1024)} MB limit.",
                )
        except ValueError:
            pass

    raw = await request.body()
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Match payload exceeds {MAX_IMPORT_BYTES // (1024 * 1024)} MB limit.",
        )

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid match payload: expected a JSON object.")

    try:
        trace = detect_and_normalize(payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid match payload: {exc}") from exc

    report = analyze_match(trace, coach_mode=coach_service.mode)
    report = await coach_service.enrich_report_with_table_talk(report)
    storage.save_match(trace, report)
    return report


@app.get("/api/matches/{match_id}/review", response_model=ReviewReport)
async def get_review(match_id: str, reanalyze: bool = Query(default=False)) -> ReviewReport:
    if not reanalyze:
        cached = storage.load_report(match_id)
        if cached is not None:
            return cached
    trace = storage.load_trace(match_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
    report = analyze_match(trace, coach_mode=coach_service.mode)
    report = await coach_service.enrich_report_with_table_talk(report)
    storage.save_match(trace, report)
    return report


@app.post("/api/matches/{match_id}/analyze-social", response_model=ReviewReport)
async def analyze_social_talk(match_id: str) -> ReviewReport:
    """Re-run board-context LLM table-talk analysis on a stored match and persist to SQLite."""
    report = storage.load_report(match_id)
    trace = storage.load_trace(match_id)
    if report is None:
        if trace is None:
            raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
        report = analyze_match(trace, coach_mode=coach_service.mode)
    report = await coach_service.enrich_report_with_table_talk(report)
    report.match_meta.coach_mode = coach_service.mode
    if trace is not None:
        storage.save_match(trace, report)
    else:
        storage.save_report(report)
    return report


@app.patch("/api/matches/{match_id}", response_model=MatchListItem)
def update_match(match_id: str, req: MatchUpdateRequest) -> MatchListItem:
    updated = storage.update_match_meta(
        match_id,
        pov_account=req.pov_account,
        title=req.title,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
    return updated


async def _load_or_analyze_report(match_id: str) -> ReviewReport:
    report = storage.load_report(match_id)
    if report is None:
        trace = storage.load_trace(match_id)
        if trace is None:
            raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
        report = analyze_match(trace, coach_mode=coach_service.mode)
        report = await coach_service.enrich_report_with_table_talk(report)
        storage.save_match(trace, report)
    return report


@app.post("/api/matches/{match_id}/coach", response_model=CoachResponse)
async def ask_coach(match_id: str, req: CoachRequest) -> CoachResponse:
    report = await _load_or_analyze_report(match_id)
    return await coach_service.answer_question(
        report,
        req.turn,
        req.question,
        history=[m.model_dump() for m in req.history],
    )


@app.post("/api/matches/{match_id}/coach/stream")
async def ask_coach_stream(match_id: str, req: CoachRequest) -> StreamingResponse:
    report = await _load_or_analyze_report(match_id)
    history = [m.model_dump() for m in req.history]

    async def event_gen():
        async for ev in coach_service.stream_answer_question(
            report, req.turn, req.question, history=history
        ):
            yield f"data: {json.dumps(ev)}\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.delete("/api/matches/{match_id}")
def delete_match(match_id: str) -> dict[str, Any]:
    deleted = storage.delete_match(match_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
    return {"deleted": True, "match_id": match_id}
