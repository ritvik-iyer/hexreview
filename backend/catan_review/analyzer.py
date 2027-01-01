"""Full match analysis orchestrator producing a complete ReviewReport."""

from __future__ import annotations

import time
from typing import Literal

from .beliefs import PublicBeliefTracker
from .board import BoardGraph, build_geometry_payload
from .coach import generate_turn_coach_note
from .engine import GameState
from .evaluator import (
    compute_dice_luck,
    evaluate_turn_alternatives,
    evaluate_win_probs,
    grade_from_delta,
    grade_opening_placements,
)
from .schema import (
    ChatEntry,
    Color,
    HighlightTarget,
    KeyMomentInfo,
    MatchMeta,
    MatchSummary,
    MatchTrace,
    PlayerSnapshot,
    RESOURCES,
    ReviewReport,
    TurnSnapshot,
)
from .social import analyze_social_dynamics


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


def analyze_match(
    trace: MatchTrace,
    coach_mode: Literal["llm", "local_engine"] = "local_engine",
) -> ReviewReport:
    """Replay a MatchTrace deterministically and return a full ReviewReport."""
    t0 = time.perf_counter()
    graph = BoardGraph(trace.board)
    geometry = build_geometry_payload(trace.board)
    seat_order = [p.color for p in sorted(trace.players, key=lambda x: x.seat_index)]
    name_map = {p.color: p.name for p in trace.players}
    pov = trace.pov_color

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

    # Step 1: Grade all 8 opening snake-draft placements
    placements = grade_opening_placements(trace, graph)

    # Step 2: Replay turn-by-turn capturing exact snapshots & belief trackers
    state = GameState(graph, seat_order=seat_order)
    beliefs = PublicBeliefTracker(seat_order, pov)

    state_by_turn_start: dict[int, GameState] = {}
    beliefs_by_turn_start: dict[int, PublicBeliefTracker] = {}
    state_after_roll_by_turn: dict[int, GameState] = {}
    turn_win_probs: dict[int, dict[Color, float]] = {}
    timeline: list[TurnSnapshot] = []
    prev_probs: dict[Color, float] = {c: 0.25 for c in seat_order}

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

            actual_highlights.extend(_event_highlights(ev))
            info = state.apply_event(ev, strict=False)
            beliefs.observe(ev, info, state)

            if ev.type == "roll_dice" and not captured_post_roll:
                # Snapshot after roll distribution (before build decisions) for alternative search
                if ev.total != 7:
                    state_after_roll_by_turn[turn] = state.clone()
                    captured_post_roll = True

        if not captured_post_roll and phase_for_turn == "main":
            state_after_roll_by_turn[turn] = state_by_turn_start[turn].clone()

        # Evaluate 4-player win probabilities at end of turn using belief-expected hands
        exp_det_hands: dict[Color, dict] = {}
        for c in seat_order:
            if c == pov:
                exp_det_hands[c] = state.players[c].hand.copy()
            else:
                exp = beliefs.expected_hand(c)
                exp_det_hands[c] = {r: int(round(exp[r])) for r in RESOURCES}

        probs = evaluate_win_probs(
            state,
            belief_hands=exp_det_hands,
            rollouts=(8 if phase_for_turn == "main" else 0),
            horizon_turns=16,
            seed=100 + turn * 11,
        )
        turn_win_probs[turn] = probs
        deltas = {c: round(probs[c] - prev_probs[c], 4) for c in seat_order}
        prev_probs = probs

        # Alternatives for POV main-phase turns
        alternatives = []
        if phase_for_turn == "main" and active_player == pov and turn in state_after_roll_by_turn:
            # Skip redundant alternatives if game already ended this turn
            if state.phase != "game_over":
                alternatives = evaluate_turn_alternatives(
                    state_after_roll_by_turn[turn],
                    state,
                    probs,
                    pov,
                    seed=100 + turn * 11,
                    actual_events=t_events,
                )

        if state.phase == "game_over":
            phase_for_turn = "game_over"

        players_snap = {
            c: _player_snapshot(state, beliefs, c, name_map[c]) for c in seat_order
        }

        timeline.append(
            TurnSnapshot(
                turn=turn,
                phase=phase_for_turn,  # type: ignore[arg-type]
                active_player=active_player,
                roll_total=roll_total,
                board_state=state.board_snapshot(),
                players_state=players_snap,
                win_probs=probs,
                win_prob_deltas=deltas,
                events=[e.model_dump() for e in t_events],
                chat_messages=turn_chat,
                actual_highlights=actual_highlights,
                alternatives=alternatives,
            )
        )

    # Step 3: Dedicated 4-Player Social & Trade Analysis
    if 0 not in state_by_turn_start:
        state_by_turn_start[0] = GameState(graph, seat_order=seat_order)
        beliefs_by_turn_start[0] = PublicBeliefTracker(seat_order, pov)

    social = analyze_social_dynamics(
        trace,
        state_by_turn_start=state_by_turn_start,
        beliefs_by_turn_start=beliefs_by_turn_start,
        all_chat=all_chat,
        turn_win_probs=turn_win_probs,
    )

    # Step 4: Dice Luck & Production Stats
    luck = compute_dice_luck(trace, graph)

    # Step 5: Tag Key Moments & Generate Concise Coach Notes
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

        # Priority: Leader-feeding / Revenge rob / Placement miss / Smart underdog / Missed trade / Solo swing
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
            if pick and pick.win_prob_delta <= -0.025:
                snap.key_moment = KeyMomentInfo(
                    category="placement",
                    severity="mistake" if pick.win_prob_delta <= -0.05 else "inaccuracy",
                    headline=f"Opening pick graded {pick.grade} ({pick.win_prob_delta*100:+.1f}% vs best)",
                    win_prob_delta=pick.win_prob_delta,
                )
                key_moments_count += 1
        elif snap.alternatives and snap.alternatives[0].win_prob_delta >= 0.045:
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

    # Step 6: Compute Aggregate Match Summary & Grades
    pov_picks = [p for p in placements if p.is_pov]
    avg_place_delta = sum(p.win_prob_delta for p in pov_picks) / len(pov_picks) if pov_picks else 0.0
    placement_grade = grade_from_delta(avg_place_delta)

    pov_main_turns = max(1, sum(1 for s in timeline if s.phase == "main" and s.active_player == pov))
    solo_penalties = sum(
        (abs(s.key_moment.win_prob_delta) * 100.0)
        for s in timeline
        if s.key_moment and s.key_moment.category == "solo" and s.key_moment.win_prob_delta < 0
    )
    avg_solo_loss = solo_penalties / pov_main_turns
    solo_score = int(max(30, min(98, round(92 - avg_solo_loss * 14.0 + max(-12, avg_place_delta * 150)))))
    social_score = social.table_dynamics.social_score
    combined = 0.50 * solo_score + 0.50 * social_score
    if combined >= 90:
        overall_grade = "A"
    elif combined >= 82:
        overall_grade = "B+"
    elif combined >= 74:
        overall_grade = "B"
    elif combined >= 64:
        overall_grade = "C+"
    elif combined >= 54:
        overall_grade = "C"
    else:
        overall_grade = "D"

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
            "Reload the CatanReview extension before joining a game on colonist.io "
            "so the initial board snapshot is recorded."
        )
        overall_grade = "—"
        placement_grade = "—"
        solo_score = 0
        social_score = 0
        takeaways = [capture_warning]

    pov_account = (trace.pov_account or name_map.get(pov) or pov).strip()
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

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
