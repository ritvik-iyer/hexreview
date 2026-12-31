"""Local filesystem storage for MatchTrace JSONs and cached ReviewReports."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from .schema import MatchListItem, MatchTrace, ReviewReport


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


class MatchStorage:
    def __init__(self, data_dir: Optional[str] = None) -> None:
        env_dir = data_dir or os.getenv("REVIEW_DATA_DIR")
        if env_dir:
            self.base_dir = Path(env_dir)
        else:
            self.base_dir = _repo_root() / "data" / "matches"
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _trace_path(self, match_id: str) -> Path:
        safe = "".join(ch for ch in match_id if ch.isalnum() or ch in ("-", "_"))
        return self.base_dir / f"{safe}.trace.json"

    def _report_path(self, match_id: str) -> Path:
        safe = "".join(ch for ch in match_id if ch.isalnum() or ch in ("-", "_"))
        return self.base_dir / f"{safe}.report.json"

    def save_trace(self, trace: MatchTrace) -> None:
        self._trace_path(trace.match_id).write_text(trace.model_dump_json(indent=2), encoding="utf-8")

    def save_report(self, report: ReviewReport) -> None:
        self._report_path(report.match_meta.match_id).write_text(
            report.model_dump_json(indent=2), encoding="utf-8"
        )

    def load_trace(self, match_id: str) -> Optional[MatchTrace]:
        p = self._trace_path(match_id)
        if not p.exists():
            return None
        return MatchTrace.model_validate_json(p.read_text(encoding="utf-8"))

    def load_report(self, match_id: str) -> Optional[ReviewReport]:
        p = self._report_path(match_id)
        if not p.exists():
            return None
        return ReviewReport.model_validate_json(p.read_text(encoding="utf-8"))

    def delete_match(self, match_id: str) -> bool:
        tp = self._trace_path(match_id)
        rp = self._report_path(match_id)
        existed = tp.exists() or rp.exists()
        if tp.exists():
            tp.unlink()
        if rp.exists():
            rp.unlink()
        return existed

    def list_matches(self) -> list[MatchListItem]:
        items: list[MatchListItem] = []
        for rp in sorted(self.base_dir.glob("*.report.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                raw = json.loads(rp.read_text(encoding="utf-8"))
                meta = raw["match_meta"]
                summary = raw["summary"]
                items.append(
                    MatchListItem(
                        match_id=meta["match_id"],
                        title=meta["title"],
                        source=meta["source"],
                        created_at=meta["created_at"],
                        pov_color=meta["pov_color"],
                        winner=summary["winner"],
                        overall_grade=summary["overall_grade"],
                        social_score=summary["social_score"],
                        total_turns=summary["total_turns"],
                        players=meta["players"],
                    )
                )
            except Exception:
                continue
        return items

    def seed_sample_if_empty(self, analyze_fn) -> None:
        if any(self.base_dir.glob("*.trace.json")):
            return
        fixture_path = _repo_root() / "fixtures" / "sample_4p_match.json"
        if fixture_path.exists():
            trace = MatchTrace.model_validate_json(fixture_path.read_text(encoding="utf-8"))
            self.save_trace(trace)
            report = analyze_fn(trace)
            self.save_report(report)
