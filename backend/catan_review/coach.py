"""Provider-agnostic LLM Coach with grounded deterministic local fallback."""

from __future__ import annotations

import os
from typing import Literal, Optional

import httpx

from .schema import CoachResponse, ReviewReport, TurnSnapshot


class CoachService:
    """Generates coaching notes and turn-anchored Q&A grounded in simulator output."""

    def __init__(self) -> None:
        self.provider: str = os.getenv("LLM_PROVIDER", "none").strip().lower()
        self.api_key: str = os.getenv("LLM_API_KEY", "").strip()
        self.model: str = os.getenv("LLM_MODEL", "").strip()
        self.base_url: str = os.getenv("LLM_BASE_URL", "").strip()

    @property
    def mode(self) -> Literal["llm", "local_engine"]:
        if self.provider == "ollama" and (self.base_url or self.model):
            return "llm"
        if self.provider in ("openai", "anthropic", "gemini") and self.api_key:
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

    async def _call_llm(self, system_prompt: str, user_prompt: str) -> Optional[str]:
        if self.mode != "llm":
            return None
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                if self.provider in ("openai", "ollama"):
                    url = (
                        self.base_url.rstrip("/")
                        if self.base_url
                        else ("http://localhost:11434/v1" if self.provider == "ollama" else "https://api.openai.com/v1")
                    ) + "/chat/completions"
                    model = self.model or ("llama3.1" if self.provider == "ollama" else "gpt-4o-mini")
                    headers = {"Content-Type": "application/json"}
                    if self.api_key:
                        headers["Authorization"] = f"Bearer {self.api_key}"
                    resp = await client.post(
                        url,
                        headers=headers,
                        json={
                            "model": model,
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                            "temperature": 0.3,
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    return data["choices"][0]["message"]["content"].strip()

                if self.provider == "anthropic":
                    url = (self.base_url.rstrip("/") if self.base_url else "https://api.anthropic.com") + "/v1/messages"
                    model = self.model or "claude-3-5-sonnet-latest"
                    resp = await client.post(
                        url,
                        headers={
                            "x-api-key": self.api_key,
                            "anthropic-version": "2023-06-01",
                            "Content-Type": "application/json",
                        },
                        json={
                            "model": model,
                            "max_tokens": 400,
                            "system": system_prompt,
                            "messages": [{"role": "user", "content": user_prompt}],
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    return data["content"][0]["text"].strip()

                if self.provider == "gemini":
                    model = self.model or "gemini-2.5-flash"
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.api_key}"
                    resp = await client.post(
                        url,
                        json={
                            "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception:
            return None
        return None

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

        # Placement question
        if any(k in low for k in ("placement", "opening", "draft", "first settlement", "second settlement")):
            pov_picks = [p for p in report.placements if p.is_pov]
            if pov_picks:
                parts = []
                for pk in pov_picks:
                    alt = pk.top_alternatives[0] if pk.top_alternatives else None
                    alt_str = (
                        f" (best was V{alt.vertex_id} at {alt.pips} pips, {abs(pk.win_prob_delta)*100:.1f}% higher est. win prob)"
                        if alt and alt.vertex_id != pk.vertex_id
                        else " (top available spot)"
                    )
                    parts.append(f"Round {pk.round_num} V{pk.vertex_id} graded {pk.grade}: {pk.pips} pips{alt_str}")
                return "Opening draft breakdown: " + " · ".join(parts) + "."

        # Trade question
        if any(k in low for k in ("trade", "offer", "feed", "leader", "deal", "negotiate")):
            here = [t for t in report.social_analysis.trades if t.turn == snap.turn]
            if not here:
                # Find closest executed trade involving POV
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

        # Robber question
        if any(k in low for k in ("rob", "robber", "block", "revenge", "steal", "knight")):
            robs = [r for r in report.social_analysis.robber_events if r.turn == snap.turn]
            if not robs:
                pov_robs = [r for r in report.social_analysis.robber_events if r.actor == pov]
                if pov_robs:
                    r = min(pov_robs, key=lambda x: abs(x.turn - snap.turn))
                    return f"No robber move on Turn {snap.turn}. Closest POV robber play was Turn {r.turn}: {r.explanation}"
            else:
                r = robs[0]
                extra = f" Linked chat: {r.linked_chat_deal}." if r.linked_chat_deal else ""
                return f"Turn {r.turn} robber evaluation: {r.explanation}{extra}"

        # Luck question
        if any(k in low for k in ("luck", "dice", "roll", "rng", "seven", "7")):
            pov_luck = next((p for p in report.luck_stats.player_luck if p.color == pov), None)
            if pov_luck:
                lead_luck = max(report.luck_stats.player_luck, key=lambda x: x.delta_cards)
                return (
                    f"Across {report.luck_stats.total_rolls} rolls, you collected {pov_luck.actual_cards} cards vs "
                    f"{pov_luck.expected_cards:.1f} expected ({pov_luck.delta_cards:+.1f} cards, with {pov_luck.seven_out_losses} lost to 7-outs). "
                    f"Luckiest player was {lead_luck.name} at {lead_luck.delta_cards:+.1f} cards vs expected."
                )

        # Default: grounded turn evaluation + alternatives + leader context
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
