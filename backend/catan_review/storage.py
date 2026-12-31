"""SQLite storage for MatchTrace records, cached ReviewReports, and multi-account summaries."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .schema import AccountSummary, MatchListItem, MatchTrace, ReviewReport


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


class MatchStorage:
    def __init__(self, data_dir: Optional[str] = None) -> None:
        env_target = data_dir or os.getenv("REVIEW_DATA_DIR")
        if env_target:
            target = Path(env_target)
            if target.suffix == ".db":
                self.db_path = target
                self.base_dir = target.parent
            else:
                self.base_dir = target
                self.db_path = target / "catan_review.db"
        else:
            self.base_dir = _repo_root() / "data"
            self.db_path = self.base_dir / "catan_review.db"

        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self._migrate_legacy_json_files()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS matches (
                    match_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    pov_color TEXT NOT NULL,
                    pov_account TEXT NOT NULL,
                    winner_color TEXT NOT NULL,
                    winner_name TEXT NOT NULL,
                    pov_won INTEGER NOT NULL DEFAULT 0,
                    overall_grade TEXT NOT NULL,
                    placement_grade TEXT NOT NULL,
                    solo_score INTEGER NOT NULL DEFAULT 0,
                    social_score INTEGER NOT NULL DEFAULT 0,
                    total_turns INTEGER NOT NULL DEFAULT 0,
                    players_json TEXT NOT NULL,
                    trace_json TEXT NOT NULL,
                    report_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_matches_pov_account ON matches (LOWER(pov_account))"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_matches_created_at ON matches (created_at DESC)"
            )

    def _migrate_legacy_json_files(self) -> None:
        """Import any legacy data/matches/*.report.json + *.trace.json files into SQLite once."""
        search_dirs = [self.base_dir]
        legacy_sub = self.base_dir / "matches"
        if legacy_sub.is_dir():
            search_dirs.append(legacy_sub)

        for d in search_dirs:
            for rp in sorted(d.glob("*.report.json")):
                stem = rp.name.removesuffix(".report.json")
                tp = d / f"{stem}.trace.json"
                if not tp.exists():
                    continue
                try:
                    raw_report = json.loads(rp.read_text(encoding="utf-8"))
                    match_id = raw_report["match_meta"]["match_id"]
                    with self._connect() as conn:
                        exists = conn.execute(
                            "SELECT 1 FROM matches WHERE match_id = ?", (match_id,)
                        ).fetchone()
                    if exists:
                        continue
                    trace_dict = json.loads(tp.read_text(encoding="utf-8"))
                    pov_color = trace_dict.get("pov_color", "red")
                    pov_name = next(
                        (p["name"] for p in trace_dict.get("players", []) if p["color"] == pov_color),
                        pov_color,
                    )
                    trace_dict.setdefault("pov_account", pov_name)
                    raw_report["match_meta"].setdefault("pov_account", trace_dict["pov_account"])

                    trace = MatchTrace.model_validate(trace_dict)
                    report = ReviewReport.model_validate(raw_report)
                    self.save_match(trace, report)
                except Exception:
                    continue

    def _row_to_list_item(self, row: sqlite3.Row) -> MatchListItem:
        return MatchListItem(
            match_id=row["match_id"],
            title=row["title"],
            source=row["source"],
            created_at=row["created_at"],
            pov_color=row["pov_color"],
            pov_account=row["pov_account"],
            winner=row["winner_color"],
            winner_name=row["winner_name"],
            pov_won=bool(row["pov_won"]),
            overall_grade=row["overall_grade"],
            placement_grade=row["placement_grade"],
            solo_score=int(row["solo_score"]),
            social_score=int(row["social_score"]),
            total_turns=int(row["total_turns"]),
            players=json.loads(row["players_json"]),
        )

    def save_match(self, trace: MatchTrace, report: ReviewReport) -> None:
        meta = report.match_meta
        summary = report.summary
        pov_won = 1 if summary.winner == meta.pov_color else 0
        now_iso = datetime.now(timezone.utc).isoformat()
        pov_account = (meta.pov_account or trace.pov_account or meta.pov_color).strip()
        players_json = json.dumps([p.model_dump() for p in meta.players])

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO matches (
                    match_id, title, source, created_at, imported_at,
                    pov_color, pov_account, winner_color, winner_name, pov_won,
                    overall_grade, placement_grade, solo_score, social_score,
                    total_turns, players_json, trace_json, report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    title = excluded.title,
                    source = excluded.source,
                    created_at = excluded.created_at,
                    imported_at = excluded.imported_at,
                    pov_color = excluded.pov_color,
                    pov_account = excluded.pov_account,
                    winner_color = excluded.winner_color,
                    winner_name = excluded.winner_name,
                    pov_won = excluded.pov_won,
                    overall_grade = excluded.overall_grade,
                    placement_grade = excluded.placement_grade,
                    solo_score = excluded.solo_score,
                    social_score = excluded.social_score,
                    total_turns = excluded.total_turns,
                    players_json = excluded.players_json,
                    trace_json = excluded.trace_json,
                    report_json = excluded.report_json
                """,
                (
                    meta.match_id,
                    meta.title,
                    meta.source,
                    meta.created_at,
                    now_iso,
                    meta.pov_color,
                    pov_account,
                    summary.winner,
                    summary.winner_name,
                    pov_won,
                    summary.overall_grade,
                    summary.placement_grade,
                    int(summary.solo_score),
                    int(summary.social_score),
                    int(summary.total_turns),
                    players_json,
                    trace.model_dump_json(),
                    report.model_dump_json(),
                ),
            )

    def save_trace(self, trace: MatchTrace) -> None:
        """Update trace_json if match exists; otherwise store stub until save_report completes."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM matches WHERE match_id = ?", (trace.match_id,)
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE matches SET trace_json = ? WHERE match_id = ?",
                    (trace.model_dump_json(), trace.match_id),
                )
            else:
                self._pending_trace = getattr(self, "_pending_trace", {})
                self._pending_trace[trace.match_id] = trace

    def save_report(self, report: ReviewReport) -> None:
        match_id = report.match_meta.match_id
        pending = getattr(self, "_pending_trace", {})
        trace = pending.pop(match_id, None) or self.load_trace(match_id)
        if trace is not None:
            self.save_match(trace, report)
            return
        with self._connect() as conn:
            conn.execute(
                "UPDATE matches SET report_json = ? WHERE match_id = ?",
                (report.model_dump_json(), match_id),
            )

    def load_trace(self, match_id: str) -> Optional[MatchTrace]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT trace_json FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()
        if not row:
            return None
        return MatchTrace.model_validate_json(row["trace_json"])

    def load_report(self, match_id: str) -> Optional[ReviewReport]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT report_json FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()
        if not row:
            return None
        return ReviewReport.model_validate_json(row["report_json"])

    def update_match_meta(
        self,
        match_id: str,
        pov_account: Optional[str] = None,
        title: Optional[str] = None,
    ) -> Optional[MatchListItem]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()
            if not row:
                return None

            new_account = (
                pov_account.strip()
                if pov_account is not None and pov_account.strip()
                else row["pov_account"]
            )
            new_title = title.strip() if title is not None and title.strip() else row["title"]

            trace_dict = json.loads(row["trace_json"])
            report_dict = json.loads(row["report_json"])
            trace_dict["pov_account"] = new_account
            trace_dict["title"] = new_title
            report_dict["match_meta"]["pov_account"] = new_account
            report_dict["match_meta"]["title"] = new_title

            conn.execute(
                """
                UPDATE matches
                SET pov_account = ?, title = ?, trace_json = ?, report_json = ?
                WHERE match_id = ?
                """,
                (new_account, new_title, json.dumps(trace_dict), json.dumps(report_dict), match_id),
            )
            updated = conn.execute(
                "SELECT * FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()
            return self._row_to_list_item(updated) if updated else None

    def delete_match(self, match_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM matches WHERE match_id = ?", (match_id,))
            return cur.rowcount > 0

    def list_matches(
        self,
        account: Optional[str] = None,
        search: Optional[str] = None,
    ) -> list[MatchListItem]:
        clauses: list[str] = []
        params: list[str] = []
        if account and account.strip():
            clauses.append("LOWER(pov_account) = LOWER(?)")
            params.append(account.strip())
        if search and search.strip():
            like = f"%{search.strip().lower()}%"
            clauses.append(
                "(LOWER(title) LIKE ? OR LOWER(pov_account) LIKE ? OR LOWER(players_json) LIKE ?)"
            )
            params.extend([like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM matches {where_sql} ORDER BY created_at DESC, imported_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_list_item(r) for r in rows]

    def list_accounts(self) -> list[AccountSummary]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    MIN(pov_account) AS account,
                    COUNT(*) AS match_count,
                    SUM(pov_won) AS wins,
                    AVG(solo_score) AS avg_solo_score,
                    AVG(social_score) AS avg_social_score
                FROM matches
                GROUP BY LOWER(pov_account)
                ORDER BY match_count DESC, LOWER(MIN(pov_account)) ASC
                """
            ).fetchall()
        summaries: list[AccountSummary] = []
        for r in rows:
            count = int(r["match_count"] or 0)
            wins = int(r["wins"] or 0)
            summaries.append(
                AccountSummary(
                    account=r["account"],
                    match_count=count,
                    wins=wins,
                    win_rate=round(wins / count, 3) if count > 0 else 0.0,
                    avg_solo_score=round(float(r["avg_solo_score"] or 0.0), 1),
                    avg_social_score=round(float(r["avg_social_score"] or 0.0), 1),
                )
            )
        return summaries

    def count_matches(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM matches").fetchone()
            return int(row["cnt"]) if row else 0

    def seed_sample_if_empty(self, analyze_fn) -> None:
        if self.count_matches() > 0:
            return
        fixtures_dir = _repo_root() / "fixtures"
        for filename in ("sample_4p_match.json", "sample_4p_match_alt.json"):
            fixture_path = fixtures_dir / filename
            if fixture_path.exists():
                trace = MatchTrace.model_validate_json(fixture_path.read_text(encoding="utf-8"))
                report = analyze_fn(trace)
                self.save_match(trace, report)
