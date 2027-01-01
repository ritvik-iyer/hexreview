"""Full match analysis orchestrator producing a complete ReviewReport."""

from __future__ import annotations

import math
import time
from typing import Any, Callable, Literal, Optional

from .beliefs import PublicBeliefTracker
from .board import BoardGraph, build_geometry_payload
from .coach import generate_turn_coach_note
from .engine import GameState
from .evaluator import (
    _scaled_playouts,
    compute_dice_luck,
    evaluate_turn_alternatives,
    evaluate_win_probs,
    grade_from_delta,
    grade_opening_placements_with_timeline,
)
from .schema import (
    AlternativeMove,
    ChatEntry,
    Color,
    HighlightTarget,
    KeyMomentInfo,
    MatchMeta,
    MatchSummary,
    MatchTrace,
    PlayerSnapshot,
    ReviewReport,
    TurnSnapshot,
)
from .social import analyze_social_dynamics

AnalysisProgressCallback = Callable[[str, int, str], None]

# Decisions that introduce new chance/information (cannot settle across them)
_CHANCE_EVENT_TYPES = frozenset({"roll_dice", "buy_dev_card", "move_robber", "steal", "discard"})


def _event_highlights(ev) -> list[HighlightTarget]:
    t = ev.type
    if t in ("setup_settlement", "build_settlement"):
        return [HighlightTarget(kind="vertex", vertex_id=ev.vertex_id, label=f"Settlement V{ev.vertex_id}")]
    if t == "build_city":
        return [HighlightTarget(kind="vertex", vertex_id=ev.vertex_id, label=f"City V{ev.vertex_id}")]
    if t in ("setup_road", "build_road"):
        return [HighlightTarget(kind="edge", edge_id=ev.edge_id, label=f"Road E{ev.edge_id}")]
    if t == "move_robber":
        return [HighlightTarget(kind="hex", hex_id=ev.hex_id, label=f"Robber H{ev.hex_id}")]
    return []


def _player_snapshot(state: GameState, beliefs: PublicBeliefTracker, color: Color, name: str) -> PlayerSnapshot:
    p = state.players[color]
    unknown_devs = max(0, p.dev_cards_total - sum(p.dev_cards_known.values()))
    est_vp = state.public_vp(color) + p.vp_cards_known + round(0.2 * unknown_devs)
    return PlayerSnapshot(
        color=color,
        name=name,
        public_vp=state.public_vp(color),
        estimated_total_vp=est_vp,
        settlements_count=len(p.settlements),
        cities_count=len(p.cities),
        roads_count=len(p.roads),
        longest_road_len=p.longest_road_len,
        has_longest_road=(state.longest_road_owner == color),
        knights_played=p.knights_played,
        has_largest_army=(state.largest_army_owner == color),
        dev_cards_held=p.dev_cards_total,
        total_cards=p.total_cards,
        hand_belief=beliefs.expected_hand(color),
        is_exact_hand=(color == beliefs.pov_color or beliefs.is_exact(color)),
        ports=sorted(p.ports),
        pip_production=state.pip_production(color),
    )


def _normalize_probs(raw: list[float], seat_order: list[Color]) -> dict[Color, float]:
    probs = {c: round(float(raw[i]), 6) for i, c in enumerate(seat_order)}
    drift = round(1.0 - sum(probs.values()), 6)
    if drift != 0.0:
        lead = max(probs.keys(), key=lambda c: probs[c])
        probs[lead] = round(probs[lead] + drift, 6)
    return probs


def analyze_match(
    trace: MatchTrace,
    coach_mode: Literal["llm", "local_engine"] = "local_engine",
    progress_cb: Optional[AnalysisProgressCallback] = None,
) -> ReviewReport:
    """Replay a MatchTrace deterministically and return a full ReviewReport."""
    from .cae_adapter import (
        board_to_cae_json,
        build_cae_state_and_known,
        cae_action_to_hr_info,
        format_cae_explain,
        get_cae_engine,
        hr_event_to_cae_action,
    )

    t0 = time.perf_counter()
    graph = BoardGraph(trace.board)
    geometry = build_geometry_payload(trace.board)
    seat_order = [p.color for p in sorted(trace.players, key=lambda x: x.seat_index)]
    seat_idx = {c: i for i, c in enumerate(seat_order)}
    name_map = {p.color: p.name for p in trace.players}
    pov = trace.pov_color

    last_pct = 0

    def emit(stage: str, pct: int, message: str) -> None:
        nonlocal last_pct
        if progress_cb is None:
            return
        clamped = max(last_pct, min(100, int(pct)))
        last_pct = clamped
        try:
            progress_cb(stage, clamped, message)
        except Exception:
            pass

    def make_stage_cb(stage: str, start_pct: int, end_pct: int, label: str) -> Callable[[str, int, int], None]:
        span = max(1, end_pct - start_pct)

        def _cb(_st: str, done: int, total: int) -> None:
            frac = (float(done) / float(total)) if total > 0 else 1.0
            pct = start_pct + int(round(span * max(0.0, min(1.0, frac))))
            detail = f"{label} ({done}/{total})" if total > 1 else label
            emit(stage, pct, detail)

        return _cb

    # Group events by turn number in exact chronological sequence
    events_by_turn: dict[int, list] = {}
    all_chat: list[ChatEntry] = []
    for ev in sorted(trace.events, key=lambda e: (e.turn, e.seq)):
        events_by_turn.setdefault(ev.turn, []).append(ev)
        if ev.type == "chat_message":
            all_chat.append(
                ChatEntry(
                    seq=ev.seq,
                    turn=ev.turn,
                    actor=ev.actor,
                    actor_name=name_map[ev.actor],
                    text=ev.text,
                    timestamp_ms=ev.timestamp_ms,
                )
            )

    turn_nums = sorted(events_by_turn.keys())
    if not turn_nums:
        turn_nums = [0]

    cae = get_cae_engine()
    topo = cae.topology_map(graph) if cae is not None else None
    board_j = board_to_cae_json(graph, topo) if (cae is not None and topo is not None) else None

    # Step 1: Grade all 8 opening snake-draft placements (2% -> 54%)
    emit("opening", 2, "Evaluating opening draft placements...")
    placements, draft_probs, opening_playouts = grade_opening_placements_with_timeline(
        trace,
        graph,
        progress_cb=make_stage_cb("opening", 2, 54, "Evaluating opening draft"),
    )
    emit("opening", 54, "Opening draft complete")

    # Step 2: Replay turn-by-turn capturing exact snapshots, beliefs, and CAE batch inputs
    state = GameState(graph, seat_order=seat_order)
    beliefs = PublicBeliefTracker(seat_order, pov)

    state_by_turn_start: dict[int, GameState] = {}
    beliefs_by_turn_start: dict[int, PublicBeliefTracker] = {}
    state_after_roll_by_turn: dict[int, GameState] = {}
    played_devs_by_kind: dict[str, int] = {}

    turn_records: list[dict[str, Any]] = []
    cae_timeline_points: list[dict[str, Any]] = []
    cae_decisions_req: list[dict[str, Any]] = []
    cae_decision_meta: list[dict[str, Any]] = []

    for turn in turn_nums:
        t_events = events_by_turn.get(turn, [])
        state_by_turn_start[turn] = state.clone()
        beliefs_by_turn_start[turn] = beliefs.clone()

        active_player: Color = t_events[0].actor if t_events else state.active_player
        roll_total: int | None = None
        actual_highlights: list[HighlightTarget] = []
        turn_chat: list[ChatEntry] = []
        captured_post_roll = False
        phase_for_turn: str = "setup"
        rolled_this_turn = False
        turn_dec_indices: list[tuple[int, bool]] = []  # (idx_in_cae_decisions_req, is_chance)

        for ev in t_events:
            if ev.type == "roll_dice":
                roll_total = ev.total
                active_player = ev.actor
                phase_for_turn = "main"
            elif ev.type == "game_over":
                phase_for_turn = "game_over"
            elif ev.type in ("build_road", "build_settlement", "build_city", "buy_dev_card", "maritime_trade"):
                phase_for_turn = "main"
                if not captured_post_roll:
                    state_after_roll_by_turn[turn] = state.clone()
                    captured_post_roll = True
            elif ev.type == "chat_message":
                turn_chat.append(
                    ChatEntry(
                        seq=ev.seq,
                        turn=ev.turn,
                        actor=ev.actor,
                        actor_name=name_map[ev.actor],
                        text=ev.text,
                        timestamp_ms=ev.timestamp_ms,
                    )
                )

            # Capture POV decision points BEFORE applying the event to state
            if cae is not None and topo is not None and state.phase == "main" and ev.actor == pov:
                dec_phase: Optional[str] = None
                dec_return_phase = "main_phase"
                dec_pending_discards: Optional[list[Optional[int]]] = None
                dec_free_roads = 0
                dec_active_override = seat_idx[pov]
                is_chance = ev.type in _CHANCE_EVENT_TYPES
                cae_act: Optional[dict[str, Any]] = None

                if ev.type == "roll_dice":
                    pov_p = state.players[pov]
                    playable_knight = (
                        not pov_p.played_dev_this_turn
                        and pov_p.dev_cards_known.get("knight", 0) > 0
                    )
                    if playable_knight:
                        dec_phase = "roll_dice"
                        cae_act = {"kind": "roll_dice"}
                elif ev.type == "play_dev_card" and ev.card != "vp":
                    dec_phase = "roll_dice" if not rolled_this_turn else "main_phase"
                    cae_act = hr_event_to_cae_action(ev, topo, seat_idx)
                    if ev.card == "knight":
                        is_chance = True
                elif ev.type == "discard":
                    owed = sum(int(v) for v in ev.cards.values())
                    if owed > 0:
                        dec_phase = "discard"
                        dec_return_phase = "main_phase"
                        dec_pending_discards = [owed if c == pov else None for c in seat_order]
                        dec_active_override = seat_idx[active_player]
                        cae_act = hr_event_to_cae_action(ev, topo, seat_idx)
                elif ev.type == "build_road" and getattr(ev, "free", False):
                    free_left = max(1, state.players[pov].free_roads_remaining)
                    dec_phase = "road_building"
                    dec_free_roads = free_left
                    cae_act = hr_event_to_cae_action(ev, topo, seat_idx)
                elif ev.type in (
                    "build_settlement",
                    "build_city",
                    "build_road",
                    "buy_dev_card",
                    "maritime_trade",
                    "end_turn",
                ):
                    if rolled_this_turn:
                        dec_phase = "main_phase"
                        cae_act = hr_event_to_cae_action(ev, topo, seat_idx)

                if dec_phase is not None and cae_act is not None:
                    d_snap, d_known = build_cae_state_and_known(
                        state,
                        beliefs,
                        pov,
                        topo,
                        played_devs_by_kind,
                        phase=dec_phase,
                        return_phase=dec_return_phase,
                        pending_discards=dec_pending_discards,
                        free_roads_left=dec_free_roads,
                        active_seat_override=dec_active_override,
                    )
                    req_idx = len(cae_decisions_req)
                    # Mark previous non-chance decision on this same turn as leading into this one
                    if turn_dec_indices:
                        prev_i, prev_was_chance = turn_dec_indices[-1]
                        if not prev_was_chance:
                            cae_decisions_req[prev_i]["leads_on"] = True
                    cae_decisions_req.append(
                        {
                            "turn": turn,
                            "state_idx": req_idx,
                            "seat": seat_idx[pov],
                            "state": d_snap,
                            "known": d_known,
                            "played_action": cae_act,
                            "leads_on": False,
                        }
                    )
                    cae_decision_meta.append({"turn": turn, "event_type": ev.type})
                    turn_dec_indices.append((req_idx, is_chance))

            if ev.type == "play_dev_card":
                dk = "vp" if ev.card in ("vp", "victory_point") else ev.card
                played_devs_by_kind[dk] = played_devs_by_kind.get(dk, 0) + 1
            if ev.type == "roll_dice":
                rolled_this_turn = True

            actual_highlights.extend(_event_highlights(ev))
            info = state.apply_event(ev, strict=False)
            beliefs.observe(ev, info, state)

            if ev.type == "roll_dice" and not captured_post_roll:
                if ev.total != 7:
                    state_after_roll_by_turn[turn] = state.clone()
                    captured_post_roll = True

        if not captured_post_roll and phase_for_turn == "main":
            state_after_roll_by_turn[turn] = state_by_turn_start[turn].clone()

        if state.phase == "game_over":
            phase_for_turn = "game_over"

        players_snap = {c: _player_snapshot(state, beliefs, c, name_map[c]) for c in seat_order}
        turn_records.append(
            {
                "turn": turn,
                "phase": phase_for_turn,
                "active_player": active_player,
                "roll_total": roll_total,
                "t_events": t_events,
                "actual_highlights": actual_highlights,
                "turn_chat": turn_chat,
                "board_snap": state.board_snapshot(),
                "players_snap": players_snap,
                "state_end": state.clone(),
                "beliefs_end": beliefs.clone(),
            }
        )

        # Queue end-of-turn state for batched CAE timeline simulation
        if cae is not None and topo is not None and phase_for_turn == "main" and state.winner is None:
            has_end = any(e.type == "end_turn" for e in t_events)
            next_seat = (
                seat_idx[state.active_player]
                if has_end
                else (seat_idx[active_player] + 1) % len(seat_order)
            )
            tl_snap, tl_known = build_cae_state_and_known(
                state,
                beliefs,
                pov,
                topo,
                played_devs_by_kind,
                phase="roll_dice",
                active_seat_override=next_seat,
            )
            cae_timeline_points.append(
                {
                    "turn": turn,
                    "pov_seat": seat_idx[pov],
                    "state": tl_snap,
                    "known": tl_known,
                }
            )

    # Step 3: Evaluate Win-Probability Timeline (40% -> 65%) and POV Decisions (65% -> 88%)
    timeline_playouts = 0
    decision_playouts = 0
    turn_win_probs: dict[int, dict[Color, float]] = {}
    turn_alternatives_by_turn: dict[int, list[AlternativeMove]] = {}

    if cae is not None and topo is not None and board_j is not None:
        emit("timeline", 55, "Simulating win-probability timeline...")
        cae_tl_by_turn: dict[int, dict[Color, float]] = {}
        if cae_timeline_points:
            tl_results = cae.eval_timeline(
                {
                    "board": board_j,
                    "points": cae_timeline_points,
                    "playouts": _scaled_playouts(400, minimum=60),
                    "seed": 202,
                },
                progress_cb=make_stage_cb("timeline", 55, 65, "Simulating win-probability timeline"),
            )
            for item in tl_results:
                t_id = int(item["turn"])
                cae_tl_by_turn[t_id] = _normalize_probs(item["win_probs"], seat_order)
                timeline_playouts += int(item.get("playouts", 0))
        emit("timeline", 65, "Win-probability timeline complete")

        for rec in turn_records:
            t_id = rec["turn"]
            st_end: GameState = rec["state_end"]
            if st_end.winner is not None:
                turn_win_probs[t_id] = {c: (1.0 if c == st_end.winner else 0.0) for c in seat_order}
            elif rec["phase"] == "setup" and t_id in draft_probs:
                turn_win_probs[t_id] = draft_probs[t_id]
            elif t_id in cae_tl_by_turn:
                turn_win_probs[t_id] = cae_tl_by_turn[t_id]
            else:
                turn_win_probs[t_id] = {c: 0.25 for c in seat_order}

        # Batched POV turn-decision review
        emit("decisions", 66, "Reviewing turn decisions & alternatives...")
        if cae_decisions_req:
            dec_results = cae.review_decisions(
                {
                    "board": board_j,
                    "decisions": cae_decisions_req,
                    "first_playouts": _scaled_playouts(32, minimum=12),
                    "finalists": 3,
                    "confirm_playouts": _scaled_playouts(600, minimum=80),
                    "seed": 303,
                },
                progress_cb=make_stage_cb("decisions", 66, 88, "Reviewing turn decisions"),
            )

            # Group non-skipped decisions by match_turn and pick the primary decision to display per turn
            decs_by_turn: dict[int, list[dict[str, Any]]] = {}
            for item in dec_results:
                if item.get("skipped"):
                    continue
                decision_playouts += int(item.get("playouts", 0))
                mt = int(item.get("match_turn", 0))
                decs_by_turn.setdefault(mt, []).append(item)

            for mt, items in decs_by_turn.items():
                # Choose the most impactful decision on this turn (non-noise loss prioritized, then raw loss)
                best_dec = max(
                    items,
                    key=lambda d: (
                        0 if d.get("within_noise", True) else 1,
                        float(d.get("loss", 0.0)),
                    ),
                )
                dec_within_noise = bool(best_dec.get("within_noise", False))
                dec_loss = float(best_dec.get("loss", 0.0))
                dec_explain = format_cae_explain(best_dec.get("explain"), topo, seat_order, name_map)

                alts_out: list[AlternativeMove] = []
                for alt in best_dec.get("alternatives", []):
                    act_j = alt.get("action") or {}
                    a_id, a_lbl, a_type, a_hl = cae_action_to_hr_info(act_j, topo, seat_order, name_map)
                    alt_wp = round(float(alt.get("win_prob", 0.0)), 4)
                    raw_delta = float(alt.get("delta", 0.0))
                    # Respect whole-turn settling: if settle_turns lowered this decision's loss,
                    # don't advertise a settled/reordered move as a large mistake.
                    eff_delta = round(min(raw_delta, dec_loss) if raw_delta > 0 and dec_loss < raw_delta else raw_delta, 4)
                    alt_se = round(float(alt.get("error", 0.0)), 4)
                    alt_noise = bool(alt.get("within_noise", False)) or (dec_within_noise and eff_delta > 0)
                    is_best_alt = bool(alt.get("is_best", False))
                    reason = dec_explain if (is_best_alt and dec_explain) else None

                    if reason:
                        desc = reason
                    elif alt_noise:
                        desc = f"Statistically tied with the move played (±{alt_se*100:.1f}% SE)."
                    elif eff_delta > 0:
                        desc = f"Gained {eff_delta*100:+.1f}% (±{alt_se*100:.1f}% SE) over the move played."
                    else:
                        desc = f"Trailed the move played by {abs(eff_delta)*100:.1f}% (±{alt_se*100:.1f}% SE)."

                    alts_out.append(
                        AlternativeMove(
                            id=a_id,
                            label=a_lbl,
                            action_type=a_type,
                            win_prob=alt_wp,
                            win_prob_delta=eff_delta,
                            win_prob_se=alt_se if alt_se > 0 else None,
                            within_noise=alt_noise,
                            engine_reason=reason,
                            description=desc,
                            highlights=a_hl,
                        )
                    )
                alts_out.sort(key=lambda a: a.win_prob_delta, reverse=True)
                turn_alternatives_by_turn[mt] = alts_out[:3]
        emit("decisions", 88, "Turn decision review complete")
    else:
        # Pure-Python fallback
        total_turns_n = max(1, len(turn_records))
        for idx_r, rec in enumerate(turn_records):
            t_id = rec["turn"]
            st_end = rec["state_end"]
            b_end = rec["beliefs_end"]
            if rec["phase"] == "setup" and t_id in draft_probs:
                probs = draft_probs[t_id]
            else:
                probs = evaluate_win_probs(
                    st_end,
                    beliefs=b_end,
                    rollouts=(8 if rec["phase"] == "main" else 0),
                    horizon_turns=24,
                    seed=100 + t_id * 11,
                )
            turn_win_probs[t_id] = probs
            if (
                rec["phase"] == "main"
                and rec["active_player"] == pov
                and t_id in state_after_roll_by_turn
                and st_end.phase != "game_over"
            ):
                turn_alternatives_by_turn[t_id] = evaluate_turn_alternatives(
                    state_after_roll_by_turn[t_id],
                    st_end,
                    probs,
                    pov,
                    seed=100 + t_id * 11,
                    actual_events=rec["t_events"],
                    beliefs=b_end,
                )
            emit("timeline", 40 + int(48 * (idx_r + 1) / total_turns_n), f"Evaluating turn {t_id}...")

    # Assemble Timeline snapshots with continuous deltas anchored to 25% pre-draft
    timeline: list[TurnSnapshot] = []
    prev_probs: dict[Color, float] = {c: 0.25 for c in seat_order}
    for rec in turn_records:
        t_id = rec["turn"]
        probs = turn_win_probs[t_id]
        deltas = {c: round(probs[c] - prev_probs[c], 4) for c in seat_order}
        prev_probs = probs
        timeline.append(
            TurnSnapshot(
                turn=t_id,
                phase=rec["phase"],  # type: ignore[arg-type]
                active_player=rec["active_player"],
                roll_total=rec["roll_total"],
                board_state=rec["board_snap"],
                players_state=rec["players_snap"],
                win_probs=probs,
                win_prob_deltas=deltas,
                events=[e.model_dump() for e in rec["t_events"]],
                chat_messages=rec["turn_chat"],
                actual_highlights=rec["actual_highlights"],
                alternatives=turn_alternatives_by_turn.get(t_id, []),
            )
        )

    # Step 4: Dedicated 4-Player Social & Trade Analysis (88% -> 97%)
    emit("social", 88, "Analyzing trades, robber & missed deals...")
    if 0 not in state_by_turn_start:
        state_by_turn_start[0] = GameState(graph, seat_order=seat_order)
        beliefs_by_turn_start[0] = PublicBeliefTracker(seat_order, pov)

    social_playouts_box: list[int] = []
    social = analyze_social_dynamics(
        trace,
        state_by_turn_start=state_by_turn_start,
        beliefs_by_turn_start=beliefs_by_turn_start,
        all_chat=all_chat,
        turn_win_probs=turn_win_probs,
        progress_cb=make_stage_cb("social", 88, 97, "Analyzing trades & robber"),
        playouts_out=social_playouts_box,
    )
    social_playouts = sum(social_playouts_box)

    # Step 5: Dice Luck & Finalize (97% -> 100%)
    emit("finalize", 97, "Computing dice luck & final grades...")
    luck = compute_dice_luck(trace, graph)

    trades_by_turn: dict[int, list] = {}
    for t in social.trades:
        trades_by_turn.setdefault(t.turn, []).append(t)
    missed_by_turn: dict[int, list] = {}
    for m in social.missed_trades:
        missed_by_turn.setdefault(m.turn, []).append(m)
    robs_by_turn: dict[int, list] = {}
    for r in social.robber_events:
        robs_by_turn.setdefault(r.turn, []).append(r)

    key_moments_count = 0
    for snap in timeline:
        t_here = trades_by_turn.get(snap.turn, [])
        m_here = missed_by_turn.get(snap.turn, [])
        r_here = robs_by_turn.get(snap.turn, [])

        leader_feed = next(
            (t for t in t_here if t.involves_pov and t.classification == "leader_feeding"), None
        )
        smart_trade = next(
            (t for t in t_here if t.involves_pov and t.classification in ("smart_underdog", "brilliant_leverage")),
            None,
        )
        revenge = next((r for r in r_here if r.actor == pov and r.is_revenge_rob), None)

        if leader_feed is not None:
            snap.key_moment = KeyMomentInfo(
                category="social",
                severity="blunder",
                headline=f"Leader-feeding trade with {name_map[leader_feed.partner or leader_feed.proposer]} ({leader_feed.win_prob_delta[pov]*100:+.1f}%)",
                win_prob_delta=leader_feed.win_prob_delta[pov],
            )
            key_moments_count += 1
        elif revenge is not None:
            snap.key_moment = KeyMomentInfo(
                category="robber",
                severity="blunder",
                headline=f"Revenge rob vs {name_map[revenge.chosen_victim or pov]} ({revenge.win_prob_delta*100:+.1f}%)",
                win_prob_delta=revenge.win_prob_delta,
            )
            key_moments_count += 1
        elif smart_trade is not None:
            snap.key_moment = KeyMomentInfo(
                category="social",
                severity="brilliant",
                headline=f"{smart_trade.classification.replace('_', ' ').title()} trade ({smart_trade.win_prob_delta[pov]*100:+.1f}%)",
                win_prob_delta=smart_trade.win_prob_delta[pov],
            )
            key_moments_count += 1
        elif m_here:
            snap.key_moment = KeyMomentInfo(
                category="social",
                severity="inaccuracy",
                headline=f"Missed 1:1 trade with {name_map[m_here[0].partner]} (+{m_here[0].pov_delta*100:.1f}% est.)",
                win_prob_delta=-m_here[0].pov_delta,
            )
            key_moments_count += 1
        elif snap.phase == "setup":
            pick = next((p for p in placements if p.turn == snap.turn and p.is_pov), None)
            if pick and not pick.within_noise and pick.win_prob_delta <= -0.025:
                snap.key_moment = KeyMomentInfo(
                    category="placement",
                    severity="mistake" if pick.win_prob_delta <= -0.05 else "inaccuracy",
                    headline=f"Opening pick graded {pick.grade} ({pick.win_prob_delta*100:+.1f}% vs best)",
                    win_prob_delta=pick.win_prob_delta,
                )
                key_moments_count += 1
        elif (
            snap.alternatives
            and not snap.alternatives[0].within_noise
            and snap.alternatives[0].win_prob_delta >= 0.045
        ):
            best_alt = snap.alternatives[0]
            snap.key_moment = KeyMomentInfo(
                category="solo",
                severity="mistake" if best_alt.win_prob_delta >= 0.08 else "inaccuracy",
                headline=f"Missed {best_alt.label} (+{best_alt.win_prob_delta*100:.1f}%)",
                win_prob_delta=-best_alt.win_prob_delta,
            )
            key_moments_count += 1
        elif snap.active_player == pov and snap.win_prob_deltas[pov] >= 0.07:
            snap.key_moment = KeyMomentInfo(
                category="solo",
                severity="good",
                headline=f"Momentum swing (+{snap.win_prob_deltas[pov]*100:.1f}% win prob)",
                win_prob_delta=snap.win_prob_deltas[pov],
            )
            key_moments_count += 1

        snap.coach_note = generate_turn_coach_note(snap, name_map, pov, t_here, m_here, r_here)

    # Step 6: Compute Equity-Preserved Accuracy Scores & Grades (ignoring within-noise ties)
    pov_picks = [p for p in placements if p.is_pov]
    if pov_picks:
        effective_pick_deltas = [0.0 if p.within_noise else p.win_prob_delta for p in pov_picks]
        avg_place_delta = sum(effective_pick_deltas) / len(effective_pick_deltas)
        all_picks_noise_or_best = all(p.within_noise or p.win_prob_delta >= -0.005 for p in pov_picks)
        placement_grade = grade_from_delta(avg_place_delta, within_noise=all_picks_noise_or_best)
    else:
        placement_grade = grade_from_delta(0.0)

    solo_losses: list[float] = [
        0.0 if p.within_noise else abs(min(0.0, p.win_prob_delta)) for p in pov_picks
    ]
    for s in timeline:
        if s.phase == "main" and s.active_player == pov and s.alternatives:
            top_a = s.alternatives[0]
            solo_losses.append(0.0 if top_a.within_noise else max(0.0, top_a.win_prob_delta))
    mean_solo_loss = sum(solo_losses) / max(1, len(solo_losses))
    solo_score = int(max(0, min(100, round(100.0 * math.exp(-7.5 * mean_solo_loss)))))

    social_score = social.table_dynamics.social_score
    has_social_events = (
        any(t.involves_pov and t.status == "executed" for t in social.trades)
        or any(r.actor == pov for r in social.robber_events)
        or len(social.missed_trades) > 0
    )
    combined = (0.50 * solo_score + 0.50 * social_score) if has_social_events else float(solo_score)
    if combined >= 95:
        overall_grade = "A+"
    elif combined >= 90:
        overall_grade = "A"
    elif combined >= 83:
        overall_grade = "B+"
    elif combined >= 75:
        overall_grade = "B"
    elif combined >= 67:
        overall_grade = "C+"
    elif combined >= 58:
        overall_grade = "C"
    elif combined >= 48:
        overall_grade = "D"
    else:
        overall_grade = "F"

    pov_luck = next((p for p in luck.player_luck if p.color == pov), None)
    dice_delta = pov_luck.delta_cards if pov_luck else 0.0
    winner = state.winner or max(seat_order, key=lambda c: state.total_vp(c))
    leader_feed_count = sum(
        1 for t in social.trades if t.involves_pov and t.classification == "leader_feeding"
    )

    takeaways: list[str] = []
    if leader_feed_count > 0:
        lf = next(t for t in social.trades if t.involves_pov and t.classification == "leader_feeding")
        lf_other = lf.proposer if lf.partner == pov else (lf.partner or lf.proposer)
        takeaways.append(
            f"Turn {lf.turn} leader-feeding trade cost you {lf.win_prob_delta[pov]*100:+.1f}% while boosting {name_map[lf_other]} {lf.win_prob_delta[lf_other]*100:+.1f}%."
        )
    rev_robs = [r for r in social.robber_events if r.actor == pov and r.is_revenge_rob]
    if rev_robs:
        takeaways.append(
            f"Turn {rev_robs[0].turn} revenge rob hit {name_map[rev_robs[0].chosen_victim or pov]} instead of the true table leader ({rev_robs[0].win_prob_delta*100:+.1f}%)."
        )
    if social.missed_trades:
        mt = social.missed_trades[0]
        takeaways.append(
            f"Turn {mt.turn}: missed a mutually beneficial 1 {mt.suggested_give} → 1 {mt.suggested_receive} with non-leader {name_map[mt.partner]} (+{mt.pov_delta*100:.1f}% est.)."
        )
    smart_deals = [t for t in social.trades if t.involves_pov and t.classification == "smart_underdog"]
    if smart_deals and len(takeaways) < 3:
        sd = smart_deals[0]
        sd_other = sd.proposer if sd.partner == pov else (sd.partner or sd.proposer)
        takeaways.append(
            f"Turn {sd.turn}: great 2:1 underdog trade with {name_map[sd_other]} (+{sd.win_prob_delta[pov]*100:.1f}% equity gain)."
        )
    if len(takeaways) < 3 and pov_luck is not None:
        takeaways.append(
            f"Dice luck ran {pov_luck.delta_cards:+.1f} cards vs expected ({pov_luck.actual_cards} collected vs {pov_luck.expected_cards:.1f} expected)."
        )

    has_gameplay = any(
        e.type in ("setup_settlement", "roll_dice", "build_settlement", "build_road", "build_city")
        for e in trace.events
    )
    capture_warning: str | None = None
    if not has_gameplay:
        capture_warning = (
            "No gameplay events were decoded from this capture. "
            "Reload the HexReview extension before joining a game on colonist.io "
            "so the initial board snapshot is recorded."
        )
        overall_grade = "—"
        placement_grade = "—"
        solo_score = 0
        social_score = 0
        takeaways = [capture_warning]

    pov_account = (trace.pov_account or name_map.get(pov) or pov).strip()
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    total_playouts = opening_playouts + timeline_playouts + decision_playouts + social_playouts
    engine_ver = "2.0-cae" if cae is not None else "2.0-py"

    emit("finalize", 100, "Analysis complete")

    return ReviewReport(
        match_meta=MatchMeta(
            match_id=trace.match_id,
            title=trace.title or f"Match {trace.match_id}",
            source=trace.source,
            created_at=trace.created_at,
            pov_color=pov,
            pov_account=pov_account,
            players=trace.players,
            analysis_ms=elapsed_ms,
            coach_mode=coach_mode,
            capture_warning=capture_warning,
            engine_version=engine_ver,
            playouts_total=total_playouts,
        ),
        geometry=geometry,
        summary=MatchSummary(
            overall_grade=overall_grade,
            placement_grade=placement_grade,
            solo_score=solo_score,
            social_score=social_score,
            dice_luck_delta=round(dice_delta, 2),
            winner=winner,
            winner_name=name_map[winner],
            total_turns=len(timeline),
            pov_final_vp=state.total_vp(pov),
            key_moments_count=key_moments_count,
            leader_feeding_count=leader_feed_count,
            missed_trades_count=len(social.missed_trades),
            top_takeaways=takeaways[:3],
        ),
        timeline=timeline,
        placements=placements,
        social_analysis=social,
        luck_stats=luck,
    )
