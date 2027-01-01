"""Provider-agnostic LLM Coach & board-context Table-Talk analyzer with zero-config local Ollama detection."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Literal, Optional

import httpx

from .schema import (
    ChatAnalysisEntry,
    ChatEntry,
    CoachResponse,
    ReviewReport,
    TableTalkReport,
    TurnSnapshot,
)

_OLLAMA_MODEL_PREFERENCE = (
    "gemma4:26b",
    "qwen3.8:27b",
    "gemma4:31b",
    "gemma4:12b",
    "qwen3.5:9b",
    "gemma4:e4b",
    "gemma4",
    "qwen3.5",
    "qwen3",
    "qwen2.5:7b",
    "llama3.1:8b",
    "llama3.1",
    "gemma3",
    "llama3.2",
)

_ALLOWED_TACTICS = {
    "threat_redirection",
    "coalition_building",
    "deal_negotiation",
    "robber_diplomacy",
    "misdirection_or_bluff",
    "information_leak",
    "de_escalation",
    "embargo_rallying",
    "tilt_or_emotional",
    "casual_banter",
}

_ALLOWED_EFFECTIVENESS = {"strong", "neutral", "backfired", "missed_opportunity"}

_RE_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_RE_GEMMA_THOUGHT = re.compile(r"<\|channel>thought.*?<channel\|>", re.DOTALL | re.IGNORECASE)


def _strip_thinking_tags(text: str) -> str:
    """Remove internal reasoning blocks emitted by thinking models (Qwen3/Gemma4)."""
    cleaned = _RE_THINK_BLOCK.sub("", text)
    cleaned = _RE_GEMMA_THOUGHT.sub("", cleaned)
    return cleaned.strip()


def _pick_preferred_ollama_model(installed: list[str]) -> Optional[str]:
    if not installed:
        return None
    for pref in _OLLAMA_MODEL_PREFERENCE:
        for m in installed:
            if m == pref or m.startswith(pref + ":"):
                return m
    return installed[0]


def _extract_json_object(text: str) -> Optional[dict]:
    cleaned = _strip_thinking_tags(text)
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start >= 0 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    return None


class CoachService:
    """Generates turn-anchored coaching and LLM table-talk social-engineering critiques."""

    def __init__(self) -> None:
        self.provider: str = os.getenv("LLM_PROVIDER", "auto").strip().lower()
        self.api_key: str = os.getenv("LLM_API_KEY", "").strip()
        self.model: str = os.getenv("LLM_MODEL", "").strip()
        self.base_url: str = os.getenv("LLM_BASE_URL", "").strip()
        self._ollama_cache_ts: float = 0.0
        self._ollama_cached_model: Optional[str] = None

    def _ollama_root(self) -> str:
        if self.base_url:
            root = self.base_url.rstrip("/")
            if root.endswith("/v1"):
                root = root[:-3]
            return root
        return "http://localhost:11434"

    def _detect_local_ollama(self, force: bool = False) -> Optional[str]:
        if self.provider in ("none", "openai", "anthropic", "gemini"):
            return None
        now = time.monotonic()
        if not force and self._ollama_cache_ts > 0 and (now - self._ollama_cache_ts) < 60.0:
            return self._ollama_cached_model
        self._ollama_cache_ts = now
        try:
            with httpx.Client(timeout=0.4) as client:
                resp = client.get(f"{self._ollama_root()}/api/tags")
                if resp.status_code != 200:
                    self._ollama_cached_model = None
                    return None
                data = resp.json()
                models = [
                    str(m.get("name", "")).strip()
                    for m in (data.get("models") or [])
                    if isinstance(m, dict) and m.get("name")
                ]
                if not models:
                    self._ollama_cached_model = None
                    return None
                if self.model and any(m == self.model or m.startswith(self.model + ":") for m in models):
                    self._ollama_cached_model = self.model
                else:
                    self._ollama_cached_model = _pick_preferred_ollama_model(models)
                return self._ollama_cached_model
        except Exception:
            self._ollama_cached_model = None
            return None

    @property
    def active_provider(self) -> str:
        if self.provider == "none":
            return "none"
        if self.provider in ("openai", "anthropic", "gemini"):
            return self.provider if self.api_key else "none"
        if self.provider == "ollama":
            return "ollama"
        # auto mode
        if self._detect_local_ollama():
            return "ollama"
        return "none"

    @property
    def active_model(self) -> Optional[str]:
        prov = self.active_provider
        if prov == "none":
            return None
        if prov == "ollama":
            detected = self._detect_local_ollama()
            return self.model or detected or "gemma4:26b"
        if prov == "openai":
            return self.model or "gpt-4o-mini"
        if prov == "anthropic":
            return self.model or "claude-3-5-sonnet-latest"
        if prov == "gemini":
            return self.model or "gemini-2.5-flash"
        return self.model or None

    @property
    def mode(self) -> Literal["llm", "local_engine"]:
        if self.active_provider != "none":
            return "llm"
        return "local_engine"

    def _build_turn_context(self, report: ReviewReport, turn: int) -> tuple[Optional[TurnSnapshot], str]:
        snap = next((t for t in report.timeline if t.turn == turn), None)
        if snap is None and report.timeline:
            snap = report.timeline[-1]
        if snap is None:
            return None, "No turn data available."

        pov = report.match_meta.pov_color
        name_map = {p.color: p.name for p in report.match_meta.players}
        lines = [
            f"Match: {report.match_meta.title} | POV: {name_map[pov]} ({pov})",
            f"Turn {snap.turn} ({snap.phase}), active: {name_map[snap.active_player]}, roll: {snap.roll_total}",
            "Win probabilities: "
            + ", ".join(
                f"{name_map[c]}={snap.win_probs[c]*100:.1f}% ({snap.win_prob_deltas[c]*100:+.1f}%)"
                for c in snap.win_probs
            ),
            "Public VP / Hand totals: "
            + ", ".join(
                f"{name_map[c]}: {ps.public_vp} VP, {ps.total_cards} cards, {ps.knights_played}K, road={ps.longest_road_len}"
                for c, ps in snap.players_state.items()
            ),
        ]
        if snap.key_moment:
            lines.append(
                f"Key Moment [{snap.key_moment.category}/{snap.key_moment.severity}]: {snap.key_moment.headline}"
            )
        if snap.alternatives:
            lines.append(
                "Engine alternatives: "
                + "; ".join(
                    f"{a.label} ({a.win_prob*100:.1f}%, {a.win_prob_delta*100:+.1f}% vs actual)"
                    for a in snap.alternatives
                )
            )
        trades_here = [t for t in report.social_analysis.trades if t.turn == snap.turn]
        for t in trades_here:
            lines.append(
                f"Trade [{t.classification}]: {t.explanation} | 4P Δ: "
                + ", ".join(f"{name_map[c]} {t.win_prob_delta[c]*100:+.1f}%" for c in t.win_prob_delta)
            )
        missed_here = [m for m in report.social_analysis.missed_trades if m.turn == snap.turn]
        for m in missed_here:
            lines.append(f"Missed trade: {m.explanation}")
        robs_here = [r for r in report.social_analysis.robber_events if r.turn == snap.turn]
        for r in robs_here:
            lines.append(f"Robber: {r.explanation}")
        if snap.chat_messages:
            lines.append(
                "Chat this turn: "
                + " | ".join(f'{m.actor_name}: "{m.text}"' for m in snap.chat_messages)
            )
        return snap, "\n".join(lines)

    async def _call_llm(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 2048,
        temperature: float = 0.3,
        json_mode: bool = False,
    ) -> Optional[str]:
        prov = self.active_provider
        model = self.active_model
        if prov == "none" or not model:
            return None
        try:
            async with httpx.AsyncClient(timeout=90.0) as client:
                if prov in ("openai", "ollama"):
                    url = (
                        self.base_url.rstrip("/")
                        if self.base_url
                        else ("http://localhost:11434/v1" if prov == "ollama" else "https://api.openai.com/v1")
                    ) + "/chat/completions"
                    headers = {"Content-Type": "application/json"}
                    if self.api_key:
                        headers["Authorization"] = f"Bearer {self.api_key}"
                    req_body: dict = {
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                    }
                    if json_mode:
                        req_body["response_format"] = {"type": "json_object"}
                    resp = await client.post(url, headers=headers, json=req_body)
                    resp.raise_for_status()
                    data = resp.json()
                    cleaned = _strip_thinking_tags(data["choices"][0]["message"]["content"])
                    return cleaned or None

                if prov == "anthropic":
                    url = (self.base_url.rstrip("/") if self.base_url else "https://api.anthropic.com") + "/v1/messages"
                    resp = await client.post(
                        url,
                        headers={
                            "x-api-key": self.api_key,
                            "anthropic-version": "2023-06-01",
                            "Content-Type": "application/json",
                        },
                        json={
                            "model": model,
                            "max_tokens": max_tokens,
                            "system": system_prompt,
                            "messages": [{"role": "user", "content": user_prompt}],
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    cleaned = _strip_thinking_tags(data["content"][0]["text"])
                    return cleaned or None

                if prov == "gemini":
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.api_key}"
                    resp = await client.post(
                        url,
                        json={
                            "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    cleaned = _strip_thinking_tags(data["candidates"][0]["content"]["parts"][0]["text"])
                    return cleaned or None
        except Exception:
            return None
        return None

    def _build_chat_board_context(
        self,
        msg: ChatEntry,
        report: ReviewReport,
        name_map: dict[str, str],
    ) -> tuple[str, str]:
        snap = next((t for t in report.timeline if t.turn == msg.turn), None)
        if snap is None and report.timeline:
            snap = min(report.timeline, key=lambda t: abs(t.turn - msg.turn))

        if snap is not None:
            leader = max(snap.win_probs.keys(), key=lambda c: snap.win_probs[c])
            sp = snap.players_state.get(msg.actor)
            ld = snap.players_state.get(leader)
            board_ctx = (
                f"Leader: {name_map[leader]} ({ld.public_vp if ld else '?'} VP, {snap.win_probs[leader]*100:.1f}% win prob) · "
                f"Speaker {msg.actor_name}: {sp.public_vp if sp else '?'} VP, {snap.win_probs.get(msg.actor, 0)*100:.1f}% win prob, "
                f"{sp.total_cards if sp else '?'} cards · Robber on hex {snap.board_state.robber_hex}"
            )
        else:
            board_ctx = f"Turn {msg.turn} board snapshot unavailable"

        outcomes: list[str] = []
        for tr in report.social_analysis.trades:
            if msg.turn <= tr.turn <= msg.turn + 2:
                if tr.status == "executed" and tr.partner:
                    outcomes.append(
                        f"T{tr.turn} trade executed ({name_map[tr.proposer]} ↔ {name_map[tr.partner]}, {tr.classification.replace('_', ' ')})"
                    )
                else:
                    outcomes.append(f"T{tr.turn} trade by {name_map[tr.proposer]} {tr.status}")
        for rob in report.social_analysis.robber_events:
            if msg.turn <= rob.turn <= msg.turn + 2:
                vic_txt = name_map[rob.chosen_victim] if rob.chosen_victim else "nobody"
                outcomes.append(f"T{rob.turn} {name_map[rob.actor]} robbed {vic_txt} (H{rob.chosen_hex})")

        follow_up = "; ".join(outcomes[:4]) if outcomes else "No trades or robber moves in next 2 turns."
        return board_ctx, follow_up

    async def analyze_table_talk(self, report: ReviewReport) -> TableTalkReport:
        """Analyze every table chat message against exact board state & subsequent actions via LLM."""
        name_map = {p.color: p.name for p in report.match_meta.players}
        pov = report.match_meta.pov_color
        all_chat: list[ChatEntry] = []
        for snap in report.timeline:
            all_chat.extend(snap.chat_messages)
        all_chat.sort(key=lambda m: (m.turn, m.seq))

        if not all_chat:
            return TableTalkReport(
                status="no_chat",
                model_used=None,
                overall_assessment="No table chat messages were recorded in this match.",
                entries=[],
            )

        selected = all_chat[:25]
        factual_entries: list[ChatAnalysisEntry] = []
        payload_items: list[dict] = []
        for i, msg in enumerate(selected):
            board_ctx, follow_up = self._build_chat_board_context(msg, report, name_map)
            factual_entries.append(
                ChatAnalysisEntry(
                    turn=msg.turn,
                    actor=msg.actor,
                    actor_name=msg.actor_name,
                    text=msg.text,
                    tactic="unclassified",
                    effectiveness="neutral",
                    board_context=board_ctx,
                    follow_up_outcome=follow_up,
                    analysis="",
                )
            )
            payload_items.append(
                {
                    "index": i,
                    "turn": msg.turn,
                    "speaker": msg.actor_name,
                    "is_pov_user": (msg.actor == pov),
                    "text": msg.text,
                    "board_state": board_ctx,
                    "next_2_turns_outcome": follow_up,
                }
            )

        if self.mode != "llm":
            return TableTalkReport(
                status="llm_unavailable",
                model_used=None,
                overall_assessment=(
                    "No LLM connected yet. Install Ollama on macOS "
                    "(brew install ollama && ollama pull gemma4:26b, or gemma4:12b on 16 GB) "
                    "to analyze table talk, threat redirection, bluffing, and coalition dynamics against live board state."
                ),
                entries=factual_entries,
            )

        system_prompt = (
            "You are a Grandmaster 4-player Settlers of Catan coach specializing in table talk, "
            "coalition politics, bluffing, threat redirection, and social engineering. "
            "Evaluate EACH chat message strictly relative to the provided board state, who the real "
            "win-probability leader is, and what trades/robber moves actually happened in the next 2 turns. "
            "Return ONLY valid JSON matching this exact schema:\n"
            "{\n"
            '  "overall_assessment": "2-3 crisp sentences summarizing the table politics and POV social engineering",\n'
            '  "entries": [\n'
            "    {\n"
            '      "index": 0,\n'
            '      "tactic": "one of: threat_redirection | coalition_building | deal_negotiation | robber_diplomacy | misdirection_or_bluff | information_leak | de_escalation | embargo_rallying | tilt_or_emotional | casual_banter",\n'
            '      "effectiveness": "one of: strong | neutral | backfired | missed_opportunity",\n'
            '      "analysis": "1-2 concise sentences grounded in the board state and follow-up outcome"\n'
            "    }\n"
            "  ]\n"
            "}"
        )
        user_prompt = json.dumps(
            {
                "match": report.match_meta.title,
                "pov_player": name_map[pov],
                "winner": report.summary.winner_name,
                "messages": payload_items,
            },
            indent=2,
        )

        raw = await self._call_llm(system_prompt, user_prompt, max_tokens=4096, temperature=0.2, json_mode=True)
        parsed = _extract_json_object(raw) if raw else None
        if not parsed:
            return TableTalkReport(
                status="llm_unavailable",
                model_used=f"{self.active_provider}/{self.active_model}",
                overall_assessment=(
                    f"Connected to {self.active_provider}/{self.active_model}, but the model did not return "
                    "valid structured JSON for table talk. Try clicking Re-analyze or pulling gemma4:26b."
                ),
                entries=factual_entries,
            )

        by_idx: dict[int, dict] = {}
        for item in parsed.get("entries") or []:
            if isinstance(item, dict) and isinstance(item.get("index"), int):
                by_idx[item["index"]] = item

        for i, entry in enumerate(factual_entries):
            ai = by_idx.get(i)
            if not ai:
                continue
            tactic = str(ai.get("tactic", "casual_banter")).strip().lower()
            entry.tactic = tactic if tactic in _ALLOWED_TACTICS else "casual_banter"
            eff = str(ai.get("effectiveness", "neutral")).strip().lower()
            entry.effectiveness = eff if eff in _ALLOWED_EFFECTIVENESS else "neutral"  # type: ignore[assignment]
            entry.analysis = str(ai.get("analysis", "")).strip()

        overall = str(parsed.get("overall_assessment") or "Table-talk analysis completed.").strip()
        return TableTalkReport(
            status="analyzed",
            model_used=f"{self.active_provider}/{self.active_model}",
            overall_assessment=overall,
            entries=factual_entries,
        )

    async def enrich_report_with_table_talk(self, report: ReviewReport) -> ReviewReport:
        tt = await self.analyze_table_talk(report)
        report.social_analysis.table_dynamics.table_talk = tt
        if tt.status == "analyzed":
            report.social_analysis.table_dynamics.chat_deals_detected = [
                f'Turn {e.turn} — {e.actor_name} [{e.tactic.replace("_", " ")}]: "{e.text}"'
                for e in tt.entries
                if e.tactic != "casual_banter"
            ][:12]
        else:
            report.social_analysis.table_dynamics.chat_deals_detected = []
        return report

    def suggested_questions_for_turn(self, report: ReviewReport, turn: int) -> list[str]:
        qs: list[str] = []
        trades_here = [t for t in report.social_analysis.trades if t.turn == turn]
        missed_here = [m for m in report.social_analysis.missed_trades if m.turn == turn]
        robs_here = [r for r in report.social_analysis.robber_events if r.turn == turn]
        snap = next((t for t in report.timeline if t.turn == turn), None)

        if trades_here:
            qs.append("Why did that trade shift the 4-player win probabilities this way?")
        if robs_here:
            qs.append("Who should have been blocked by the robber on this turn?")
        if missed_here:
            qs.append("What trade could I have offered instead of going to the bank or passing?")
        if snap and snap.phase == "setup":
            qs.append("How did my opening placements compare to the top alternatives?")
        if len(qs) < 3:
            qs.append("What was the strongest engine alternative on this turn?")
        if len(qs) < 3:
            qs.append("How much did dice luck vs decision-making affect this game?")
        if len(qs) < 3:
            qs.append("Who was the real table leader at this point and why?")
        return qs[:3]

    async def answer_question(self, report: ReviewReport, turn: int, question: str) -> CoachResponse:
        snap, ctx = self._build_turn_context(report, turn)
        system = (
            "You are an expert 4-player Settlers of Catan coach reviewing a completed match. "
            "Ground EVERY claim strictly in the provided simulator numbers, win probabilities, "
            "public hand beliefs, trade lifecycles, and chat log. Be concise (3-5 sentences), "
            "concrete, and focused on 4-player table equity and decision quality."
        )
        llm_reply = await self._call_llm(system, f"{ctx}\n\nStudent Question: {question}")
        if llm_reply:
            return CoachResponse(
                turn=turn,
                answer=llm_reply,
                mode="llm",
                suggested_questions=self.suggested_questions_for_turn(report, turn),
            )

        answer = self._local_answer(report, snap, question)
        return CoachResponse(
            turn=turn,
            answer=answer,
            mode="local_engine",
            suggested_questions=self.suggested_questions_for_turn(report, turn),
        )

    def _local_answer(self, report: ReviewReport, snap: Optional[TurnSnapshot], question: str) -> str:
        low = question.lower()
        pov = report.match_meta.pov_color
        name_map = {p.color: p.name for p in report.match_meta.players}

        if snap is None:
            return "No turn snapshot was found for this match."

        if any(k in low for k in ("placement", "opening", "draft", "first settlement", "second settlement")):
            pov_picks = [p for p in report.placements if p.is_pov]
            if pov_picks:
                parts = []
                for pk in pov_picks:
                    alt = pk.top_alternatives[0] if pk.top_alternatives else None
                    alt_str = (
                        f" (best was V{alt.vertex_id} at {alt.pips} pips, {abs(pk.win_prob_delta)*100:.1f}% higher CRN win prob)"
                        if alt and alt.vertex_id != pk.vertex_id
                        else " (top available spot)"
                    )
                    parts.append(f"Round {pk.round_num} V{pk.vertex_id} graded {pk.grade}: {pk.pips} pips{alt_str}")
                return "Opening draft breakdown: " + " · ".join(parts) + "."

        if any(k in low for k in ("trade", "offer", "feed", "leader", "deal", "negotiate")):
            here = [t for t in report.social_analysis.trades if t.turn == snap.turn]
            if not here:
                pov_trades = [t for t in report.social_analysis.trades if t.involves_pov and t.status == "executed"]
                if pov_trades:
                    t = min(pov_trades, key=lambda x: abs(x.turn - snap.turn))
                    delta_str = ", ".join(f"{name_map[c]} {d*100:+.1f}%" for c, d in t.win_prob_delta.items())
                    return (
                        f"No trade executed directly on Turn {snap.turn}. The closest key trade was Turn {t.turn} "
                        f"[{t.classification.replace('_', ' ')}]: {t.explanation} Full 4P ΔP_win: {delta_str}."
                    )
            else:
                t = here[0]
                delta_str = ", ".join(f"{name_map[c]} {d*100:+.1f}%" for c, d in t.win_prob_delta.items())
                scarcity = f" {t.scarcity_note}" if t.scarcity_note else ""
                return f"Turn {t.turn} trade [{t.classification.replace('_', ' ')}]: {t.explanation} Full 4P equity shift: {delta_str}.{scarcity}"

            missed = [m for m in report.social_analysis.missed_trades if m.turn == snap.turn]
            if missed:
                return f"Missed trade opportunity on Turn {snap.turn}: {missed[0].explanation}"

        if any(k in low for k in ("rob", "robber", "block", "revenge", "steal", "knight")):
            robs = [r for r in report.social_analysis.robber_events if r.turn == snap.turn]
            if not robs:
                pov_robs = [r for r in report.social_analysis.robber_events if r.actor == pov]
                if pov_robs:
                    r = min(pov_robs, key=lambda x: abs(x.turn - snap.turn))
                    return f"No robber move on Turn {snap.turn}. Closest POV robber play was Turn {r.turn}: {r.explanation}"
            else:
                r = robs[0]
                extra = f" Nearby chat: {r.linked_chat_deal}." if r.linked_chat_deal else ""
                return f"Turn {r.turn} robber evaluation: {r.explanation}{extra}"

        if any(k in low for k in ("luck", "dice", "roll", "rng", "seven", "7")):
            pov_luck = next((p for p in report.luck_stats.player_luck if p.color == pov), None)
            if pov_luck:
                lead_luck = max(report.luck_stats.player_luck, key=lambda x: x.delta_cards)
                return (
                    f"Across {report.luck_stats.total_rolls} rolls, you collected {pov_luck.actual_cards} cards vs "
                    f"{pov_luck.expected_cards:.1f} unblocked expected ({pov_luck.delta_cards:+.1f} cards, with {pov_luck.seven_out_losses} lost to 7-outs). "
                    f"Luckiest player was {lead_luck.name} at {lead_luck.delta_cards:+.1f} cards vs expected."
                )

        leader = max(snap.win_probs.keys(), key=lambda c: snap.win_probs[c])
        pov_p = snap.win_probs[pov] * 100
        pov_d = snap.win_prob_deltas[pov] * 100
        resp = (
            f"On Turn {snap.turn} ({name_map[snap.active_player]}'s turn"
            f"{', roll ' + str(snap.roll_total) if snap.roll_total else ''}), "
            f"your win probability stands at {pov_p:.1f}% ({pov_d:+.1f}% this turn). "
            f"The simulation leader is {name_map[leader]} at {snap.win_probs[leader]*100:.1f}%."
        )
        if snap.key_moment:
            resp += f" Flagged moment: {snap.key_moment.headline}."
        if snap.alternatives:
            best = snap.alternatives[0]
            resp += f" Top alternative: {best.label} ({best.win_prob_delta*100:+.1f}% vs actual) — {best.description}"
        elif snap.coach_note:
            resp += f" {snap.coach_note}"
        return resp


def generate_turn_coach_note(
    snap: TurnSnapshot,
    name_map: dict[str, str],
    pov_color: str,
    trades_here: list,
    missed_here: list,
    robs_here: list,
) -> str:
    """Create a concise, specific coaching annotation for each timeline turn."""
    if snap.phase == "game_over":
        leader = max(snap.win_probs.keys(), key=lambda c: snap.win_probs[c])
        return f"Game concluded — {name_map[leader]} reached 10 VP."
    if trades_here:
        t = trades_here[0]
        if t.involves_pov and t.status == "executed":
            return t.explanation + (f" {t.scarcity_note}" if t.scarcity_note else "")
    if robs_here:
        r = robs_here[0]
        if r.actor == pov_color and (r.is_revenge_rob or r.win_prob_delta <= -0.025):
            return r.explanation
    if missed_here:
        return missed_here[0].explanation
    if snap.alternatives and snap.alternatives[0].win_prob_delta >= 0.03:
        best = snap.alternatives[0]
        return f"Consider {best.label} ({best.win_prob_delta*100:+.1f}% est. win prob): {best.description}"
    if snap.active_player == pov_color and snap.win_prob_deltas[pov_color] >= 0.04:
        return f"Strong tempo turn (+{snap.win_prob_deltas[pov_color]*100:.1f}% win prob)."
    if snap.roll_total == 7:
        return "7 rolled — robber control and hand-size discipline drive the swing here."
    return f"Active: {name_map[snap.active_player]}. Your win prob: {snap.win_probs[pov_color]*100:.1f}% ({snap.win_prob_deltas[pov_color]*100:+.1f}%)."
