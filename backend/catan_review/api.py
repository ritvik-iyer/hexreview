"""FastAPI server for HexReview local post-game match review."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from .analyzer import analyze_match
from .cae_adapter import get_cae_engine
from .coach import CoachService
from .colonist_adapter import detect_and_normalize
from .schema import (
    AccountSummary,
    CoachRequest,
    CoachResponse,
    MatchListItem,
    MatchTrace,
    MatchUpdateRequest,
    ReviewReport,
)
from .storage import MatchStorage

load_dotenv()

MAX_IMPORT_BYTES = 20 * 1024 * 1024  # 20 MB
DEMO_FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "sample_4p_match.json"


class AnalysisJobTracker:
    """Thread-safe tracker for live match analysis progress (supports SSE and background imports)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: Optional[dict[str, Any]] = None

    def start(self, match_id: str, title: str) -> str:
        job_id = uuid.uuid4().hex[:10]
        with self._lock:
            self._active = {
                "active": True,
                "job_id": job_id,
                "match_id": match_id,
                "title": title,
                "stage": "opening",
                "percent": 1,
                "message": "Starting deep engine analysis...",
                "started_at": time.perf_counter(),
            }
        return job_id

    def update(self, job_id: str, stage: str, percent: int, message: str) -> None:
        with self._lock:
            if self._active is not None and self._active.get("job_id") == job_id:
                self._active["stage"] = stage
                self._active["percent"] = max(int(self._active["percent"]), min(100, int(percent)))
                self._active["message"] = message

    def finish(self, job_id: str) -> None:
        with self._lock:
            if self._active is not None and self._active.get("job_id") == job_id:
                self._active = None

    def fail(self, job_id: str, error_msg: str) -> None:
        with self._lock:
            if self._active is not None and self._active.get("job_id") == job_id:
                self._active = None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            if self._active is None:
                return {"active": False}
            started = float(self._active.get("started_at", time.perf_counter()))
            return {
                "active": True,
                "job_id": self._active["job_id"],
                "match_id": self._active["match_id"],
                "title": self._active["title"],
                "stage": self._active["stage"],
                "percent": self._active["percent"],
                "message": self._active["message"],
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }


coach_service = CoachService()
storage = MatchStorage()
job_tracker = AnalysisJobTracker()


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(
    title="HexReview API",
    version="0.4.1",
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


async def _run_tracked_analysis(trace: MatchTrace) -> ReviewReport:
    """Run deep analysis in a worker thread while broadcasting live progress to job_tracker."""
    job_id = job_tracker.start(trace.match_id, trace.title or f"Match {trace.match_id}")

    def on_progress(stage: str, percent: int, message: str) -> None:
        job_tracker.update(job_id, stage, percent, message)

    try:
        report = await asyncio.to_thread(analyze_match, trace, coach_service.mode, on_progress)
        job_tracker.update(job_id, "finalize", 99, "Saving match report...")
        report = await coach_service.enrich_report_with_table_talk(report)
        storage.save_match(trace, report)
        job_tracker.finish(job_id)
        return report
    except Exception as exc:
        job_tracker.fail(job_id, str(exc))
        raise


def _stream_analysis_response(trace: MatchTrace) -> StreamingResponse:
    """Return an SSE stream yielding live progress updates and the final ReviewReport."""

    async def event_gen() -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        job_id = job_tracker.start(trace.match_id, trace.title or f"Match {trace.match_id}")
        t0 = time.perf_counter()

        def on_progress(stage: str, percent: int, message: str) -> None:
            job_tracker.update(job_id, stage, percent, message)
            ev = {
                "type": "progress",
                "stage": stage,
                "percent": percent,
                "message": message,
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            }
            loop.call_soon_threadsafe(queue.put_nowait, ev)

        async def worker() -> None:
            try:
                on_progress("opening", 1, "Starting deep engine analysis...")
                report = await asyncio.to_thread(analyze_match, trace, coach_service.mode, on_progress)
                on_progress("finalize", 99, "Finalizing table-talk & saving match...")
                report = await coach_service.enrich_report_with_table_talk(report)
                storage.save_match(trace, report)
                job_tracker.finish(job_id)
                await queue.put({"type": "complete", "report": report.model_dump()})
            except Exception as exc:
                job_tracker.fail(job_id, str(exc))
                await queue.put({"type": "error", "detail": str(exc)})

        task = asyncio.create_task(worker())
        try:
            while True:
                ev = await queue.get()
                yield f"data: {json.dumps(ev)}\n\n"
                if ev["type"] in ("complete", "error"):
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _load_demo_trace() -> MatchTrace:
    if not DEMO_FIXTURE_PATH.is_file():
        raise HTTPException(status_code=404, detail="Bundled sample match fixture not found.")
    try:
        payload = json.loads(DEMO_FIXTURE_PATH.read_text(encoding="utf-8"))
        return detect_and_normalize(payload)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load sample match: {exc}") from exc


@app.get("/api/health")
def health() -> dict[str, Any]:
    cae = get_cae_engine()
    return {
        "status": "ok",
        "storage": "sqlite",
        "engine_version": "2.0-cae",
        "engine_available": cae is not None,
        "engine_elites": cae.elites_count if cae is not None else 0,
        "coach_mode": coach_service.mode,
        "llm_provider": coach_service.active_provider,
        "llm_model": coach_service.active_model,
        "matches_count": storage.count_matches(),
        "accounts_count": len(storage.list_accounts()),
    }


@app.get("/api/analysis/progress")
def analysis_progress() -> dict[str, Any]:
    """Return live progress for any currently running match analysis job."""
    return job_tracker.snapshot()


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
    trace = _load_demo_trace()
    return await _run_tracked_analysis(trace)


@app.post("/api/matches/demo/stream")
async def load_demo_match_stream() -> StreamingResponse:
    """Stream live analysis progress and final ReviewReport for the bundled sample match."""
    trace = _load_demo_trace()
    return _stream_analysis_response(trace)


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

    return await _run_tracked_analysis(trace)


@app.get("/api/matches/{match_id}/review", response_model=ReviewReport)
async def get_review(match_id: str, reanalyze: bool = Query(default=False)) -> ReviewReport:
    if not reanalyze:
        cached = storage.load_report(match_id)
        if cached is not None:
            return cached
    trace = storage.load_trace(match_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
    return await _run_tracked_analysis(trace)


@app.post("/api/matches/{match_id}/reanalyze/stream")
async def reanalyze_match_stream(match_id: str) -> StreamingResponse:
    """Re-analyze a stored match with live SSE progress updates."""
    trace = storage.load_trace(match_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
    return _stream_analysis_response(trace)


@app.post("/api/matches/{match_id}/analyze-social", response_model=ReviewReport)
async def analyze_social_talk(match_id: str) -> ReviewReport:
    """Re-run board-context LLM table-talk analysis on a stored match and persist to SQLite."""
    report = storage.load_report(match_id)
    trace = storage.load_trace(match_id)
    if report is None:
        if trace is None:
            raise HTTPException(status_code=404, detail=f"Match '{match_id}' not found")
        report = await _run_tracked_analysis(trace)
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
        report = await _run_tracked_analysis(trace)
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
