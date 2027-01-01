"""4-player social dynamics analyzer: CAE paired playouts for trades, robber threat, and missed deals."""

from __future__ import annotations

import math
import random
import zlib
from typing import Any, Callable, Optional

from .beliefs import PublicBeliefTracker
from .board import hex_pips
from .engine import BUILD_COSTS, GameState
from .evaluator import (
    _rollout_turn,
    _scaled_playouts,
    analytical_win_probs,
    evaluate_win_probs,
)
from .schema import (
    ChatEntry,
    Color,
    MatchTrace,
    MissedTradeAlert,
    OpponentDynamics,
    RESOURCES,
    Resource,
    RobberAnalysis,
    SocialAnalysis,
    TableDynamics,
    TradeAnalysis,
    TradeClass,
    TradeLifecycleResponse,
)

ProgressCb = Callable[[str, int, int], None]


def _fmt_bundle(bundle: dict[Resource, int]) -> str:
    parts = [f"{n} {r}" for r, n in bundle.items() if n > 0]
    return ", ".join(parts) if parts else "nothing"


def _effective_vp(state: GameState, color: Color) -> float:
    p = state.players[color]
    unknown_devs = max(0, p.dev_cards_total - sum(p.dev_cards_known.values()))
    return state.public_vp(color) + p.vp_cards_known + unknown_devs * state.remaining_vp_probability()


def _classify_trade(
    actor: Color,
    partner: Color,
    give: dict[Resource, int],
    receive: dict[Resource, int],
    deltas: dict[Color, float],
    state_before: GameState,
    is_on_actor_turn: bool,
    status: str,
) -> TradeClass:
    if status != "executed":
        return "declined_offer"

    d_actor = deltas[actor]
    d_partner = deltas[partner]
    give_n = sum(give.values())
    recv_n = sum(receive.values())

    others = [c for c in state_before.seat_order if c != actor]
    leader_vp = max(_effective_vp(state_before, c) for c in others)
    partner_vp = _effective_vp(state_before, partner)
    actor_vp = _effective_vp(state_before, actor)
    min_vp = min(_effective_vp(state_before, c) for c in state_before.seat_order)

    if (
        partner_vp >= 5.0
        and partner_vp >= leader_vp - 1.0
        and (d_partner >= 0.045 or (d_actor <= -0.015 and d_partner >= 0.025))
    ) or (partner_vp >= 5.0 and d_partner >= 0.050 and d_actor <= -0.020):
        return "leader_feeding"

    if give_n > recv_n and d_actor >= 0.010 and partner_vp <= min_vp + 1.5 and partner_vp <= actor_vp:
        return "smart_underdog"

    if d_actor >= 0.040 and d_actor >= d_partner:
        return "brilliant_leverage"

    if d_actor >= 0.010:
        return "good"

    if d_actor <= -0.025:
        return "overpay"

    if not is_on_actor_turn and d_actor <= -0.012 and partner_vp >= 6.5:
        return "leader_feeding"

    return "fair"


def _scarcity_note(state: GameState, give: dict[Resource, int], receive: dict[Resource, int]) -> Optional[str]:
    board_pips = state.graph.resource_pips
    give_n = sum(give.values())
    recv_n = sum(receive.values())
    for r, n in give.items():
        if n > 0 and board_pips[r] <= 10 and give_n >= recv_n:
            return (
                f"Scarcity alert: {r} only has {board_pips[r]} total pips on the board — "
                f"check if you could demand 2:1 or a non-block."
            )
    return None


def _chat_within_window(all_chat: list[ChatEntry], turn: int, window: int = 2) -> list[ChatEntry]:
    return [c for c in all_chat if abs(c.turn - turn) <= window]


def _raw_chat_context(all_chat: list[ChatEntry], turn: int, window: int = 1) -> Optional[str]:
    """Attach raw nearby chronological chat without keyword filtering; LLM interprets meaning."""
    nearby = _chat_within_window(all_chat, turn, window=window)
    if not nearby:
        return None
    msg = nearby[-1]
    return f'Turn {msg.turn} — {msg.actor_name}: "{msg.text}"'


def _finish_current_main_phase_fallback(sim: GameState, actor: Color, rng: random.Random) -> None:
    """Finish the already-rolled main phase without rolling a second time (Python fallback)."""
    if sim.phase == "game_over":
        return
    sim.active_player = actor
    _rollout_turn(sim, rng, skip_roll=True)


def _evaluate_robber_target_crn(
    state: GameState,
    beliefs: PublicBeliefTracker,
    actor: Color,
    hid: int,
    vic: Optional[Color],
    active_player: Color,
    already_rolled: bool = True,
    rollouts: int = 8,
    horizon_turns: int = 24,
    seed: int = 0,
) -> float:
    """Fallback evaluator for a robber placement averaging victim steal over Bayesian hands."""
    if state.winner is not None:
        return 1.0 if state.winner == actor else 0.0
    total_p = 0.0
    for i in range(rollouts):
        rng = random.Random(seed * 1009 + i * 37)
        sim = state.clone()
        sampled = beliefs.sample_hands(rng)
        for c, h in sampled.items():
            if c != beliefs.pov_color:
                sim.players[c].hand = h
        sim.robber_hex = hid
        if vic is not None:
            vh = sim.players[vic].hand
            pool = [r for r in RESOURCES for _ in range(vh[r])]
            if pool:
                stolen = rng.choice(pool)
                vh[stolen] -= 1
                sim.players[actor].hand[stolen] += 1
        if already_rolled:
            _finish_current_main_phase_fallback(sim, active_player, rng)
        for _ in range(horizon_turns):
            if sim.phase == "game_over":
                break
            _rollout_turn(sim, rng)
        if sim.winner is not None:
            total_p += 1.0 if sim.winner == actor else 0.0
        else:
            total_p += analytical_win_probs(sim)[actor]
    return total_p / float(max(1, rollouts))


def _adjust_known_for_trade(
    base_known: list[list[int]],
    seat_idx: dict[Color, int],
    pov: Color,
    proposer: Color,
    partner: Color,
    give: dict[Resource, int],
    receive: dict[Resource, int],
    post_snap_players: list[dict[str, Any]],
) -> list[list[int]]:
    """Update the known-hand matrix after a public domestic trade while preserving lower bounds."""
    out = [list(row) for row in base_known]
    pi = seat_idx[proposer]
    qi = seat_idx[partner]
    pov_i = seat_idx[pov]
    for r_idx, r in enumerate(RESOURCES):
        g = int(give.get(r, 0))
        rc = int(receive.get(r, 0))
        out[pi][r_idx] = max(0, out[pi][r_idx] - g + rc)
        out[qi][r_idx] = max(0, out[qi][r_idx] - rc + g)
    for s in range(len(out)):
        real_res = post_snap_players[s]["resources"]
        if s == pov_i:
            out[s] = list(real_res)
        else:
            out[s] = [max(0, min(out[s][r_i], int(real_res[r_i]))) for r_i in range(5)]
    return out


def _collect_missed_trade_candidates(
    state: GameState,
    beliefs: PublicBeliefTracker,
    pov: Color,
    trigger: str,
    bank_give: Optional[Resource],
    bank_receive: Optional[Resource],
) -> list[tuple[Color, Resource, Resource, float, float]]:
    """Return candidate (partner, give_r, recv_r, prob_has, exp_count) tuples."""
    pov_hand = state.players[pov].hand
    others = [c for c in state.seat_order if c != pov]
    leader = max(others, key=lambda c: _effective_vp(state, c))

    target_needs: list[Resource] = []
    if bank_receive is not None:
        target_needs.append(bank_receive)
    else:
        for b_key in ("city", "settlement", "dev_card"):
            cost = BUILD_COSTS[b_key]
            missing = [r for r, n in cost.items() if pov_hand[r] < n]
            if len(missing) == 1 and missing[0] not in target_needs:
                target_needs.append(missing[0])

    if not target_needs:
        return []

    give_candidates: list[Resource] = []
    if bank_give is not None and pov_hand[bank_give] >= 1:
        give_candidates.append(bank_give)
    give_candidates.extend(
        sorted(
            (r for r in RESOURCES if pov_hand[r] >= 2 and r not in give_candidates),
            key=lambda r: pov_hand[r],
            reverse=True,
        )
    )
    if not give_candidates:
        return []

    cands: list[tuple[Color, Resource, Resource, float, float]] = []
    for partner in others:
        if partner == leader and _effective_vp(state, partner) >= 7.0:
            continue
        exp = beliefs.expected_hand(partner)
        for recv_r in target_needs:
            prob_has = beliefs.prob_has_resource(partner, recv_r)
            if prob_has < 0.70:
                continue
            for give_r in give_candidates[:2]:
                if give_r == recv_r:
                    continue
                cands.append((partner, give_r, recv_r, prob_has, float(exp[recv_r])))
    return cands


def _dedup_robber_targets(
    targets: list[tuple[int, Optional[Color]]],
    chosen_pair: tuple[int, Optional[Color]],
) -> list[tuple[int, Optional[Color]]]:
    """Keep all opponent-occupied (hex, victim) targets, the chosen pair, and at most one empty hex."""
    out: list[tuple[int, Optional[Color]]] = []
    seen: set[tuple[int, Optional[Color]]] = set()
    kept_empty = False
    for pair in targets:
        if pair in seen:
            continue
        if pair[1] is not None or pair == chosen_pair:
            seen.add(pair)
            out.append(pair)
        elif not kept_empty:
            kept_empty = True
            seen.add(pair)
            out.append(pair)
    if chosen_pair not in seen:
        out.append(chosen_pair)
    return out


def _build_revenge_check(
    ev_turn: int,
    actor: Color,
    chosen_victim: Optional[Color],
    targets: list[tuple[int, Optional[Color]]],
    rob_history_before: list[tuple[int, Color, Color]],
    turn_win_probs: dict[int, dict[Color, float]],
    state: GameState,
    beliefs: PublicBeliefTracker,
    name_map: dict[Color, str],
    eval_seed: int,
) -> tuple[bool, Optional[str]]:
    if chosen_victim is None:
        return False, None
    recent_hit = any(
        (ev_turn - t <= 12) and (t < ev_turn) and (a == chosen_victim) and (v == actor)
        for t, a, v in rob_history_before
    )
    if not recent_hit:
        return False, None
    t_probs = turn_win_probs.get(ev_turn) or evaluate_win_probs(
        state, beliefs=beliefs, rollouts=4, horizon_turns=20, seed=eval_seed
    )
    vic_prob = t_probs.get(chosen_victim, 0.25)
    legal_victims = {v for _, v in targets if v is not None and v != chosen_victim}
    bigger_threats = [
        (c, t_probs.get(c, 0.0))
        for c in legal_victims
        if t_probs.get(c, 0.0) - vic_prob >= 0.08
    ]
    if not bigger_threats:
        return False, None
    bigger_threats.sort(key=lambda x: x[1], reverse=True)
    threat_c, threat_p = bigger_threats[0]
    ctx = (
        f"{name_map[chosen_victim]} robbed you earlier, while table leader "
        f"{name_map[threat_c]} ({threat_p*100:.1f}% win prob vs {vic_prob*100:.1f}%) "
        f"was legally robbable."
    )
    return True, ctx


def analyze_social_dynamics(
    trace: MatchTrace,
    state_by_turn_start: dict[int, GameState],
    beliefs_by_turn_start: dict[int, PublicBeliefTracker],
    all_chat: list[ChatEntry],
    turn_win_probs: dict[int, dict[Color, float]],
    progress_cb: Optional[ProgressCb] = None,
    playouts_out: Optional[list[int]] = None,
) -> SocialAnalysis:
    """Analyze every trade lifecycle, missed mutually-beneficial deals, robber politics, and table dynamics."""
    from .cae_adapter import board_to_cae_json, build_cae_state_and_known, get_cae_engine

    seat_order = [p.color for p in sorted(trace.players, key=lambda x: x.seat_index)]
    seat_idx = {c: i for i, c in enumerate(seat_order)}
    name_map = {p.color: p.name for p in trace.players}
    pov = trace.pov_color

    first_state = state_by_turn_start[0].clone()
    state = first_state.clone()
    beliefs = PublicBeliefTracker(seat_order, pov)

    trade_threads: dict[str, dict] = {}
    trade_order: list[str] = []

    rob_history: list[tuple[int, Color, Color]] = []
    robber_matrix: dict[Color, dict[Color, int]] = {
        a: {b: 0 for b in seat_order} for a in seat_order
    }
    robber_events: list[RobberAnalysis] = []
    missed_trades: list[MissedTradeAlert] = []
    missed_turns_seen: set[int] = set()

    # Exact snapshots captured during chronological replay
    pre_trade_snapshots: dict[str, tuple[GameState, PublicBeliefTracker, Color, dict[str, int]]] = {}
    pending_robbers: list[dict[str, Any]] = []
    pending_missed: list[dict[str, Any]] = []

    current_active: Color = seat_order[0]
    current_turn_built_or_traded_bank = False
    last_roll_turn_tracked = -1
    rolled_this_turn = False
    played_devs_by_kind: dict[str, int] = {}

    events = trace.events
    for idx, ev in enumerate(events):
        if ev.type == "roll_dice":
            current_active = ev.actor
            rolled_this_turn = True
            if ev.turn != last_roll_turn_tracked:
                last_roll_turn_tracked = ev.turn
                current_turn_built_or_traded_bank = False
        elif ev.type == "end_turn":
            rolled_this_turn = False

        if ev.type == "trade_offer":
            tid = ev.trade_id
            if tid not in trade_threads:
                trade_order.append(tid)
                trade_threads[tid] = {
                    "trade_id": tid,
                    "turn": ev.turn,
                    "active_player": current_active,
                    "proposer": ev.actor,
                    "partner": None,
                    "status": "declined",
                    "give": dict(ev.give),
                    "receive": dict(ev.receive),
                    "responses": [],
                }
            if ev.counter_of and ev.counter_of in trade_threads:
                trade_threads[ev.counter_of]["responses"].append(
                    TradeLifecycleResponse(
                        actor=ev.actor,
                        response="counter",
                        counter_give=dict(ev.give),
                        counter_receive=dict(ev.receive),
                    )
                )

        elif ev.type == "trade_response":
            tid = ev.trade_id
            if tid in trade_threads:
                trade_threads[tid]["responses"].append(
                    TradeLifecycleResponse(actor=ev.actor, response=ev.response)
                )

        elif ev.type == "trade_cancel":
            tid = ev.trade_id
            if tid in trade_threads and trade_threads[tid]["status"] != "executed":
                trade_threads[tid]["status"] = "cancelled"

        elif ev.type == "trade_execute":
            tid = ev.trade_id
            if tid not in trade_threads:
                trade_order.append(tid)
                trade_threads[tid] = {
                    "trade_id": tid,
                    "turn": ev.turn,
                    "active_player": current_active,
                    "proposer": ev.actor,
                    "partner": ev.partner,
                    "status": "executed",
                    "give": dict(ev.give),
                    "receive": dict(ev.receive),
                    "responses": [],
                }
            else:
                trade_threads[tid]["status"] = "executed"
                trade_threads[tid]["partner"] = ev.partner
                trade_threads[tid]["proposer"] = ev.actor
                trade_threads[tid]["give"] = dict(ev.give)
                trade_threads[tid]["receive"] = dict(ev.receive)
                trade_threads[tid]["turn"] = ev.turn
                trade_threads[tid]["active_player"] = current_active

            pre_trade_snapshots[tid] = (
                state.clone(),
                beliefs.clone(),
                current_active,
                dict(played_devs_by_kind),
            )

        elif ev.type == "move_robber":
            actor = ev.actor
            chosen_hex = ev.hex_id
            chosen_victim = ev.victim
            if chosen_victim is None and idx + 1 < len(events) and events[idx + 1].type == "steal":
                if events[idx + 1].actor == actor:
                    chosen_victim = events[idx + 1].victim

            rob_history_before = list(rob_history)
            if chosen_victim is not None:
                robber_matrix[actor][chosen_victim] += 1
                rob_history.append((ev.turn, actor, chosen_victim))

            targets = state.legal_robber_targets(actor)
            if targets:
                pending_robbers.append(
                    {
                        "turn": ev.turn,
                        "actor": actor,
                        "active_player": current_active if rolled_this_turn else actor,
                        "already_rolled": rolled_this_turn,
                        "chosen_hex": chosen_hex,
                        "chosen_victim": chosen_victim,
                        "targets": targets,
                        "state": state.clone(),
                        "beliefs": beliefs.clone(),
                        "played_devs": dict(played_devs_by_kind),
                        "rob_history_before": rob_history_before,
                    }
                )

        elif ev.type == "maritime_trade" and ev.actor == pov and ev.give_count == 4:
            current_turn_built_or_traded_bank = True
            if ev.turn not in missed_turns_seen:
                cands = _collect_missed_trade_candidates(
                    state, beliefs, pov, "bank_4_to_1", ev.give_resource, ev.receive_resource
                )
                if cands:
                    pending_missed.append(
                        {
                            "turn": ev.turn,
                            "trigger": "bank_4_to_1",
                            "bank_give": ev.give_resource,
                            "bank_receive": ev.receive_resource,
                            "state": state.clone(),
                            "beliefs": beliefs.clone(),
                            "played_devs": dict(played_devs_by_kind),
                            "candidates": cands,
                        }
                    )
                    missed_turns_seen.add(ev.turn)

        elif ev.type in ("build_road", "build_settlement", "build_city", "buy_dev_card"):
            if ev.actor == pov:
                current_turn_built_or_traded_bank = True

        elif ev.type == "end_turn" and ev.actor == pov:
            if (
                not current_turn_built_or_traded_bank
                and state.players[pov].total_cards >= 6
                and ev.turn not in missed_turns_seen
            ):
                cands = _collect_missed_trade_candidates(
                    state, beliefs, pov, "stuck_high_hand", None, None
                )
                if cands:
                    pending_missed.append(
                        {
                            "turn": ev.turn,
                            "trigger": "stuck_high_hand",
                            "bank_give": None,
                            "bank_receive": None,
                            "state": state.clone(),
                            "beliefs": beliefs.clone(),
                            "played_devs": dict(played_devs_by_kind),
                            "candidates": cands,
                        }
                    )
                    missed_turns_seen.add(ev.turn)

        if ev.type == "play_dev_card":
            dk = "vp" if ev.card in ("vp", "victory_point") else ev.card
            played_devs_by_kind[dk] = played_devs_by_kind.get(dk, 0) + 1

        info = state.apply_event(ev, strict=False)
        beliefs.observe(ev, info, state)

    cae = get_cae_engine()
    total_social_playouts = 0

    if cae is not None:
        topo = cae.topology_map(first_state.graph)
        board_j = board_to_cae_json(first_state.graph, topo)
        pairs_req: list[dict[str, Any]] = []
        pair_meta: dict[str, dict[str, Any]] = {}

        trade_playouts = _scaled_playouts(400, minimum=60)
        robber_playouts = _scaled_playouts(250, minimum=50)
        missed_playouts = _scaled_playouts(400, minimum=60)

        # 1. Queue all executed trades
        for tid in trade_order:
            th = trade_threads[tid]
            partner: Optional[Color] = th["partner"]
            if th["status"] != "executed" or partner is None or tid not in pre_trade_snapshots:
                continue
            snap, pre_beliefs, active_p, played_devs = pre_trade_snapshots[tid]
            proposer: Color = th["proposer"]
            give: dict[Resource, int] = th["give"]
            receive: dict[Resource, int] = th["receive"]
            involves_pov = proposer == pov or partner == pov or any(
                r.actor == pov for r in th["responses"]
            )
            focus_actor = pov if involves_pov else proposer

            base_snap, base_known = build_cae_state_and_known(
                snap,
                pre_beliefs,
                pov,
                topo,
                played_devs,
                phase="main_phase",
                active_seat_override=seat_idx[active_p],
            )
            after_state = snap.clone()
            after_state.execute_domestic_trade(proposer, partner, give, receive, strict=False)
            alt_snap, _ = build_cae_state_and_known(
                after_state,
                pre_beliefs,
                pov,
                topo,
                played_devs,
                phase="main_phase",
                active_seat_override=seat_idx[active_p],
            )
            alt_known = _adjust_known_for_trade(
                base_known, seat_idx, pov, proposer, partner, give, receive, alt_snap["players"]
            )

            pid = f"trade:{tid}"
            pairs_req.append(
                {
                    "id": pid,
                    "seat": seat_idx[focus_actor],
                    "observer_seat": seat_idx[pov],
                    "playouts": trade_playouts,
                    "seed_offset": 9000 + int(th["turn"]) * 29 + (zlib.crc32(tid.encode("utf-8")) % 97),
                    "base_state": base_snap,
                    "known": base_known,
                    "alt_states": [{"state": alt_snap, "known": alt_known}],
                }
            )
            pair_meta[pid] = {"kind": "trade", "tid": tid}

        # 2. Queue all robber moves (pure engine across all non-redundant legal targets)
        for r_idx, rjob in enumerate(pending_robbers):
            actor = rjob["actor"]
            chosen_pair = (rjob["chosen_hex"], rjob["chosen_victim"])
            deduped = _dedup_robber_targets(rjob["targets"], chosen_pair)
            other_targets = [t for t in deduped if t != chosen_pair]
            ret_phase = "main_phase" if rjob["already_rolled"] else "roll_dice"
            r_state: GameState = rjob["state"]
            r_beliefs: PublicBeliefTracker = rjob["beliefs"]
            r_played_devs: dict[str, int] = rjob["played_devs"]

            def _rob_snapshot_and_action(
                hid: int, vic: Optional[Color]
            ) -> tuple[dict[str, Any], list[list[int]], Optional[dict[str, Any]]]:
                sim = r_state.clone()
                sim.robber_hex = hid
                can_steal = vic is not None and sim.players[vic].total_cards > 0
                ph = "steal" if can_steal else ret_phase
                s_json, s_known = build_cae_state_and_known(
                    sim,
                    r_beliefs,
                    pov,
                    topo,
                    r_played_devs,
                    phase=ph,
                    return_phase=ret_phase,
                    active_seat_override=seat_idx[actor],
                )
                act_j = {"kind": "steal", "target": seat_idx[vic]} if can_steal and vic is not None else None
                return s_json, s_known, act_j

            base_snap, base_known, base_act = _rob_snapshot_and_action(chosen_pair[0], chosen_pair[1])
            alt_entries: list[dict[str, Any]] = []
            for hid, vic in other_targets:
                a_snap, a_known, a_act = _rob_snapshot_and_action(hid, vic)
                entry: dict[str, Any] = {"state": a_snap, "known": a_known}
                if a_act is not None:
                    entry["action"] = a_act
                alt_entries.append(entry)

            pid = f"rob:{r_idx}"
            pairs_req.append(
                {
                    "id": pid,
                    "seat": seat_idx[actor],
                    "observer_seat": seat_idx[pov],
                    "action_seat": seat_idx[actor],
                    "playouts": robber_playouts,
                    "seed_offset": 4000 + int(rjob["turn"]) * 17 + r_idx,
                    "base_state": base_snap,
                    "base_action": base_act,
                    "known": base_known,
                    "alt_states": alt_entries,
                }
            )
            pair_meta[pid] = {"kind": "robber", "r_idx": r_idx, "other_targets": other_targets}

        # 3. Queue all missed-trade candidates
        for m_idx, mjob in enumerate(pending_missed):
            m_state: GameState = mjob["state"]
            m_beliefs: PublicBeliefTracker = mjob["beliefs"]
            m_played_devs: dict[str, int] = mjob["played_devs"]
            trigger = mjob["trigger"]

            sim_base = m_state.clone()
            if trigger == "bank_4_to_1" and mjob["bank_give"] and mjob["bank_receive"]:
                sim_base.apply_action_dict(
                    pov,
                    {
                        "kind": "maritime_trade",
                        "give_resource": mjob["bank_give"],
                        "give_count": 4,
                        "receive_resource": mjob["bank_receive"],
                        "receive_count": 1,
                    },
                    strict=False,
                )
                base_phase = "main_phase"
                base_seat_override = seat_idx[pov]
            else:
                # Factually POV ended their turn without building -> next player rolls dice
                sim_base.apply_action_dict(pov, {"kind": "end_turn"}, strict=False)
                base_phase = "roll_dice"
                base_seat_override = seat_idx[sim_base.active_player]

            base_snap, base_known = build_cae_state_and_known(
                sim_base,
                m_beliefs,
                pov,
                topo,
                m_played_devs,
                phase=base_phase,
                active_seat_override=base_seat_override,
            )
            # Also get pre-trade known from un-mutated m_state for trade adjustment
            _, pre_known = build_cae_state_and_known(
                m_state,
                m_beliefs,
                pov,
                topo,
                m_played_devs,
                phase="main_phase",
                active_seat_override=seat_idx[pov],
            )

            alt_entries = []
            for partner, give_r, recv_r, _, _ in mjob["candidates"]:
                sim_alt = m_state.clone()
                sim_alt.execute_domestic_trade(pov, partner, {give_r: 1}, {recv_r: 1}, strict=False)
                a_snap, _ = build_cae_state_and_known(
                    sim_alt,
                    m_beliefs,
                    pov,
                    topo,
                    m_played_devs,
                    phase="main_phase",
                    active_seat_override=seat_idx[pov],
                )
                a_known = _adjust_known_for_trade(
                    pre_known, seat_idx, pov, pov, partner, {give_r: 1}, {recv_r: 1}, a_snap["players"]
                )
                alt_entries.append({"state": a_snap, "known": a_known})

            pid = f"missed:{m_idx}"
            pairs_req.append(
                {
                    "id": pid,
                    "seat": seat_idx[pov],
                    "observer_seat": seat_idx[pov],
                    "playouts": missed_playouts,
                    "seed_offset": 7700 + int(mjob["turn"]) * 13 + m_idx,
                    "base_state": base_snap,
                    "known": base_known,
                    "alt_states": alt_entries,
                }
            )
            pair_meta[pid] = {"kind": "missed", "m_idx": m_idx}

        # Execute all social pairs in one parallel native batch
        paired_by_id: dict[str, dict[str, Any]] = {}
        if pairs_req:
            raw_res = cae.eval_paired_states(
                {
                    "board": board_j,
                    "pairs": pairs_req,
                    "playouts": trade_playouts,
                    "seed": 404,
                },
                progress_cb=progress_cb,
            )
            for item in raw_res:
                paired_by_id[str(item["id"])] = item
                total_social_playouts += int(item.get("base_playouts", 0))
                for alt in item.get("alternatives", []):
                    total_social_playouts += int(alt.get("playouts", 0))
        elif progress_cb is not None:
            progress_cb("social", 1, 1)

        # Unpack robber results
        for r_idx, rjob in enumerate(pending_robbers):
            res = paired_by_id.get(f"rob:{r_idx}")
            if res is None:
                continue
            actor = rjob["actor"]
            a_i = seat_idx[actor]
            chosen_hex = rjob["chosen_hex"]
            chosen_victim = rjob["chosen_victim"]
            chosen_p = float(res["base_win_probs"][a_i])

            best_p = chosen_p
            opt_hex = chosen_hex
            opt_vic = chosen_victim
            best_se = 0.0
            other_targets: list[tuple[int, Optional[Color]]] = pair_meta[f"rob:{r_idx}"]["other_targets"]
            for (hid, vic), alt in zip(other_targets, res.get("alternatives", [])):
                wp = float(alt["win_probs"][a_i])
                if wp > best_p:
                    best_p = wp
                    opt_hex = hid
                    opt_vic = vic
                    best_se = float(alt.get("paired_se", 0.0))

            delta = round(chosen_p - best_p, 4)
            se_rounded = round(best_se, 4)
            is_revenge, revenge_ctx = _build_revenge_check(
                rjob["turn"],
                actor,
                chosen_victim,
                rjob["targets"],
                rjob["rob_history_before"],
                turn_win_probs,
                rjob["state"],
                rjob["beliefs"],
                name_map,
                4000 + int(rjob["turn"]) * 17,
            )
            chat_ctx = _raw_chat_context(all_chat, rjob["turn"], window=1)
            significant_loss = delta <= -0.025 and (se_rounded <= 0.0 or abs(delta) >= 1.5 * se_rounded)
            if is_revenge:
                expl = (
                    f"Revenge rob alert: blocking {name_map[chosen_victim]} on hex {chosen_hex} "
                    f"cost {abs(delta)*100:.1f}% win probability vs blocking "
                    f"{name_map[opt_vic] if opt_vic else 'hex ' + str(opt_hex)} "
                    f"on hex {opt_hex}. {revenge_ctx}"
                )
            elif significant_loss and opt_vic:
                expl = (
                    f"Suboptimal block ({delta*100:.1f}% ± {se_rounded*100:.1f}% SE): hitting "
                    f"{name_map[opt_vic]} on hex {opt_hex} yielded higher equity."
                )
            elif chosen_victim:
                expl = f"Solid robber target against {name_map[chosen_victim]} on hex {chosen_hex} (near-optimal)."
            else:
                expl = f"Blocked hex {chosen_hex} without stealing a card."

            robber_events.append(
                RobberAnalysis(
                    turn=rjob["turn"],
                    actor=actor,
                    involves_pov=(actor == pov or chosen_victim == pov),
                    chosen_hex=chosen_hex,
                    chosen_victim=chosen_victim,
                    optimal_hex=opt_hex,
                    optimal_victim=opt_vic,
                    win_prob_delta=delta,
                    win_prob_se=se_rounded if se_rounded > 0 else None,
                    is_revenge_rob=is_revenge,
                    revenge_context=revenge_ctx,
                    linked_chat_deal=chat_ctx,
                    explanation=expl,
                )
            )

        # Unpack missed-trade results
        for m_idx, mjob in enumerate(pending_missed):
            res = paired_by_id.get(f"missed:{m_idx}")
            if res is None:
                continue
            pov_i = seat_idx[pov]
            best_alert: Optional[MissedTradeAlert] = None
            m_state = mjob["state"]
            pov_cards = m_state.players[pov].total_cards
            trigger = mjob["trigger"]
            for (partner, give_r, recv_r, prob_has, exp_cnt), alt in zip(
                mjob["candidates"], res.get("alternatives", [])
            ):
                p_i = seat_idx[partner]
                dp_pov = round(float(alt["deltas"][pov_i]), 4)
                dp_part = round(float(alt["deltas"][p_i]), 4)
                se = float(alt.get("paired_se", 0.0))
                if dp_pov >= 0.015 and dp_part >= 0.005 and (se <= 0.0 or dp_pov >= 1.5 * se):
                    expl = (
                        f"{name_map[partner]} (non-leader, {m_state.public_vp(partner)} public VP) "
                        f"had {prob_has*100:.0f}% posterior odds of holding {recv_r} (~{exp_cnt:.1f} expected). "
                        f"Offering 1 {give_r} → 1 {recv_r} instead of "
                        f"{'banking 4:1' if trigger == 'bank_4_to_1' else 'ending turn on ' + str(pov_cards) + ' cards'} "
                        f"was mutually positive ({dp_pov*100:+.1f}% ± {se*100:.1f}% SE for you, "
                        f"{dp_part*100:+.1f}% for {name_map[partner]})."
                    )
                    cand = MissedTradeAlert(
                        turn=mjob["turn"],
                        reason_trigger=trigger,  # type: ignore[arg-type]
                        partner=partner,
                        suggested_give=give_r,
                        suggested_receive=recv_r,
                        pov_delta=dp_pov,
                        partner_delta=dp_part,
                        partner_has_prob=prob_has,
                        explanation=expl,
                    )
                    if best_alert is None or cand.pov_delta > best_alert.pov_delta:
                        best_alert = cand
            if best_alert is not None:
                missed_trades.append(best_alert)

        # Unpack trade results
        trade_analyses: list[TradeAnalysis] = []
        for tid in trade_order:
            th = trade_threads[tid]
            proposer = th["proposer"]
            partner = th["partner"]
            status = th["status"]
            give = th["give"]
            receive = th["receive"]
            turn = th["turn"]
            active_p = th["active_player"]
            is_on_pov_turn = active_p == pov
            involves_pov = proposer == pov or partner == pov or any(
                r.actor == pov for r in th["responses"]
            )
            deltas: dict[Color, float] = {c: 0.0 for c in seat_order}
            trade_se: Optional[float] = None
            classification: TradeClass = "declined_offer"
            scarcity: Optional[str] = None
            linked_chat = _chat_within_window(all_chat, turn, window=2)

            res = paired_by_id.get(f"trade:{tid}")
            if status == "executed" and partner is not None and tid in pre_trade_snapshots and res is not None:
                snap = pre_trade_snapshots[tid][0]
                alt = res["alternatives"][0]
                raw_deltas = alt["deltas"]
                deltas = {c: round(float(raw_deltas[seat_idx[c]]), 4) for c in seat_order}
                drift = round(sum(deltas.values()), 4)
                if drift != 0.0:
                    anchor = partner if abs(deltas[partner]) >= abs(deltas[proposer]) else proposer
                    deltas[anchor] = round(deltas[anchor] - drift, 4)
                trade_se = round(float(alt.get("paired_se", 0.0)), 4)

                focus_actor = pov if involves_pov else proposer
                focus_partner = (partner if proposer == pov else proposer) if involves_pov else partner
                f_give = give if focus_actor == proposer else receive
                f_recv = receive if focus_actor == proposer else give

                classification = _classify_trade(
                    focus_actor,
                    focus_partner,
                    f_give,
                    f_recv,
                    deltas,
                    snap,
                    is_on_actor_turn=(active_p == focus_actor),
                    status=status,
                )
                scarcity = _scarcity_note(snap, f_give, f_recv)
                explanation = _format_trade_explanation(
                    classification,
                    focus_actor,
                    focus_partner,
                    f_give,
                    f_recv,
                    deltas,
                    snap,
                    active_p,
                    is_on_pov_turn,
                    involves_pov,
                    name_map,
                )
            else:
                past_verb = {"accept": "accepted", "decline": "declined", "counter": "countered"}
                resp_summary = ", ".join(
                    f"{name_map[r.actor]} {past_verb.get(r.response, r.response)}" for r in th["responses"]
                ) or "no takers"
                explanation = (
                    f"Offer ({_fmt_bundle(give)} for {_fmt_bundle(receive)}) by {name_map[proposer]} "
                    f"was {status} ({resp_summary})."
                )

            trade_analyses.append(
                TradeAnalysis(
                    trade_id=tid,
                    turn=turn,
                    active_player=active_p,
                    proposer=proposer,
                    partner=partner,
                    status=status,  # type: ignore[arg-type]
                    give=give,
                    receive=receive,
                    responses=th["responses"],
                    is_on_pov_turn=is_on_pov_turn,
                    involves_pov=involves_pov,
                    win_prob_delta=deltas,
                    win_prob_se=trade_se,
                    classification=classification,
                    scarcity_note=scarcity,
                    explanation=explanation,
                    linked_chat=linked_chat,
                )
            )
    else:
        # --- Pure-Python fallback (only when native C++20 engine is unavailable or disabled) ---
        for rjob in pending_robbers:
            actor = rjob["actor"]
            chosen_hex = rjob["chosen_hex"]
            chosen_victim = rjob["chosen_victim"]
            targets = rjob["targets"]
            r_state = rjob["state"]
            r_beliefs = rjob["beliefs"]
            eval_seed = 4000 + int(rjob["turn"]) * 17

            def quick_threat(t: tuple[int, Optional[Color]]) -> float:
                hid, vic = t
                if vic is None:
                    return 0.0
                h = r_state.graph.hex_by_id[hid]
                pips = hex_pips(h.number)
                vic_mult = 0.0
                own_mult = 0.0
                for vid in r_state.graph.hex_to_vertices[hid]:
                    occ = r_state.vertex_owner.get(vid)
                    if occ is None:
                        continue
                    m = 2.0 if occ[1] == "c" else 1.0
                    if occ[0] == vic:
                        vic_mult += m
                    elif occ[0] == actor:
                        own_mult += m
                return _effective_vp(r_state, vic) * 2.5 + pips * vic_mult - pips * own_mult * 1.1

            top_targets = sorted(targets, key=quick_threat, reverse=True)[:6]
            chosen_pair = (chosen_hex, chosen_victim)
            if chosen_pair not in top_targets:
                top_targets.append(chosen_pair)

            scores: list[tuple[float, int, Optional[Color]]] = []
            for hid, vic in top_targets:
                win_p = _evaluate_robber_target_crn(
                    r_state,
                    r_beliefs,
                    actor,
                    hid,
                    vic,
                    active_player=rjob["active_player"],
                    already_rolled=rjob["already_rolled"],
                    rollouts=8,
                    horizon_turns=24,
                    seed=eval_seed,
                )
                scores.append((win_p, hid, vic))

            scores.sort(key=lambda x: x[0], reverse=True)
            opt_p, opt_hex, opt_vic = scores[0]
            chosen_p = next((s[0] for s in scores if s[1] == chosen_hex and s[2] == chosen_victim), opt_p)
            delta = round(chosen_p - opt_p, 4)

            is_revenge, revenge_ctx = _build_revenge_check(
                rjob["turn"],
                actor,
                chosen_victim,
                targets,
                rjob["rob_history_before"],
                turn_win_probs,
                r_state,
                r_beliefs,
                name_map,
                eval_seed,
            )
            chat_ctx = _raw_chat_context(all_chat, rjob["turn"], window=1)
            if is_revenge:
                expl = (
                    f"Revenge rob alert: blocking {name_map[chosen_victim]} on hex {chosen_hex} "
                    f"cost {abs(delta)*100:.1f}% win probability vs blocking "
                    f"{name_map[opt_vic] if opt_vic else 'hex ' + str(opt_hex)} "
                    f"on hex {opt_hex}. {revenge_ctx}"
                )
            elif delta <= -0.025 and opt_vic:
                expl = (
                    f"Suboptimal block ({delta*100:.1f}%): hitting {name_map[opt_vic]} on hex {opt_hex} "
                    f"denied higher leader production."
                )
            elif chosen_victim:
                expl = f"Solid robber target against {name_map[chosen_victim]} on hex {chosen_hex} (near-optimal)."
            else:
                expl = f"Blocked hex {chosen_hex} without stealing a card."

            robber_events.append(
                RobberAnalysis(
                    turn=rjob["turn"],
                    actor=actor,
                    involves_pov=(actor == pov or chosen_victim == pov),
                    chosen_hex=chosen_hex,
                    chosen_victim=chosen_victim,
                    optimal_hex=opt_hex,
                    optimal_victim=opt_vic,
                    win_prob_delta=delta,
                    is_revenge_rob=is_revenge,
                    revenge_context=revenge_ctx,
                    linked_chat_deal=chat_ctx,
                    explanation=expl,
                )
            )

        for mjob in pending_missed:
            alert = _scan_missed_trade(
                mjob["state"],
                mjob["beliefs"],
                pov,
                mjob["turn"],
                mjob["trigger"],
                mjob["bank_give"],
                mjob["bank_receive"],
                name_map,
            )
            if alert is not None:
                missed_trades.append(alert)

        trade_analyses = []
        for tid in trade_order:
            th = trade_threads[tid]
            proposer = th["proposer"]
            partner = th["partner"]
            status = th["status"]
            give = th["give"]
            receive = th["receive"]
            turn = th["turn"]
            active_p = th["active_player"]
            is_on_pov_turn = active_p == pov
            involves_pov = proposer == pov or partner == pov or any(
                r.actor == pov for r in th["responses"]
            )
            deltas = {c: 0.0 for c in seat_order}
            classification = "declined_offer"
            scarcity = None
            linked_chat = _chat_within_window(all_chat, turn, window=2)

            if status == "executed" and partner is not None and tid in pre_trade_snapshots:
                snap, pre_beliefs, trade_active, _ = pre_trade_snapshots[tid]
                eval_seed = 9000 + turn * 29 + (zlib.crc32(tid.encode("utf-8")) % 97)
                p_without = _evaluate_trade_state_crn(
                    snap, pre_beliefs, proposer, partner, None, None,
                    active_player=trade_active, rollouts=16, horizon_turns=28, seed=eval_seed
                )
                p_with = _evaluate_trade_state_crn(
                    snap, pre_beliefs, proposer, partner, give, receive,
                    active_player=trade_active, rollouts=16, horizon_turns=28, seed=eval_seed
                )
                deltas = {c: round(p_with[c] - p_without[c], 4) for c in seat_order}
                drift = round(sum(deltas.values()), 4)
                if drift != 0.0:
                    anchor = partner if abs(deltas[partner]) >= abs(deltas[proposer]) else proposer
                    deltas[anchor] = round(deltas[anchor] - drift, 4)

                focus_actor = pov if involves_pov else proposer
                focus_partner = (partner if proposer == pov else proposer) if involves_pov else partner
                f_give = give if focus_actor == proposer else receive
                f_recv = receive if focus_actor == proposer else give

                classification = _classify_trade(
                    focus_actor,
                    focus_partner,
                    f_give,
                    f_recv,
                    deltas,
                    snap,
                    is_on_actor_turn=(active_p == focus_actor),
                    status=status,
                )
                scarcity = _scarcity_note(snap, f_give, f_recv)
                explanation = _format_trade_explanation(
                    classification,
                    focus_actor,
                    focus_partner,
                    f_give,
                    f_recv,
                    deltas,
                    snap,
                    active_p,
                    is_on_pov_turn,
                    involves_pov,
                    name_map,
                )
            else:
                past_verb = {"accept": "accepted", "decline": "declined", "counter": "countered"}
                resp_summary = ", ".join(
                    f"{name_map[r.actor]} {past_verb.get(r.response, r.response)}" for r in th["responses"]
                ) or "no takers"
                explanation = (
                    f"Offer ({_fmt_bundle(give)} for {_fmt_bundle(receive)}) by {name_map[proposer]} "
                    f"was {status} ({resp_summary})."
                )

            trade_analyses.append(
                TradeAnalysis(
                    trade_id=tid,
                    turn=turn,
                    active_player=active_p,
                    proposer=proposer,
                    partner=partner,
                    status=status,  # type: ignore[arg-type]
                    give=give,
                    receive=receive,
                    responses=th["responses"],
                    is_on_pov_turn=is_on_pov_turn,
                    involves_pov=involves_pov,
                    win_prob_delta=deltas,
                    classification=classification,
                    scarcity_note=scarcity,
                    explanation=explanation,
                    linked_chat=linked_chat,
                )
            )
        if progress_cb is not None:
            progress_cb("social", 1, 1)

    if playouts_out is not None:
        playouts_out.append(total_social_playouts)

    missed_trades.sort(
        key=lambda m: (1 if m.reason_trigger == "bank_4_to_1" else 0, m.pov_delta),
        reverse=True,
    )
    missed_trades = missed_trades[:4]
    missed_trades.sort(key=lambda m: m.turn)

    # Table dynamics summary
    opponents_dyn: list[OpponentDynamics] = []
    pov_sent_timeline: list[tuple[int, bool]] = []
    for t in trade_analyses:
        if t.proposer == pov:
            pov_sent_timeline.append((t.turn, t.status == "executed"))

    for c in seat_order:
        if c == pov:
            continue
        sent = sum(
            1
            for t in trade_analyses
            if t.proposer == pov and (t.partner == c or any(r.actor == c for r in t.responses))
        )
        accepted = sum(
            1 for t in trade_analyses if t.proposer == pov and t.partner == c and t.status == "executed"
        )
        rate = round(accepted / sent, 2) if sent > 0 else 0.0
        opponents_dyn.append(
            OpponentDynamics(
                color=c,
                name=name_map[c],
                offers_sent_by_pov=sent,
                accepted_by_opponent=accepted,
                acceptance_rate=rate,
                robs_against_pov=robber_matrix[c][pov],
                robs_by_pov=robber_matrix[pov][c],
            )
        )

    # Embargo detection: consecutive declined offers by POV after turn 12
    embargo_turn: Optional[int] = None
    embargo_note: Optional[str] = None
    pov_sent_timeline.sort(key=lambda x: x[0])
    for i in range(len(pov_sent_timeline) - 1):
        t1, ok1 = pov_sent_timeline[i]
        t2, ok2 = pov_sent_timeline[i + 1]
        if not ok1 and not ok2 and t1 >= 12:
            embargo_turn = t1
            embargo_note = f"Table trade freeze started around turn {t1} (back-to-back offers declined)."
            break

    # Equity-Preserved Accuracy (0..100)
    net_loss = 0.0
    net_gain = 0.0
    social_count = 0
    for t in trade_analyses:
        if not t.involves_pov or t.status != "executed":
            continue
        social_count += 1
        d_pov = t.win_prob_delta.get(pov, 0.0)
        other_c = t.proposer if t.partner == pov else (t.partner or t.proposer)
        d_other = t.win_prob_delta.get(other_c, 0.0)
        net_loss += max(0.0, -d_pov)
        if t.classification == "leader_feeding":
            net_loss += 0.5 * max(0.0, d_other - 0.03)
        elif d_pov > 0.0:
            net_gain += 0.5 * d_pov

    for r in robber_events:
        if r.actor == pov:
            social_count += 1
            if r.win_prob_se is None or abs(r.win_prob_delta) >= 1.5 * r.win_prob_se:
                net_loss += max(0.0, -r.win_prob_delta)

    for m in missed_trades:
        social_count += 1
        net_loss += max(0.0, m.pov_delta)

    if social_count > 0:
        mean_loss = max(0.0, net_loss) / float(social_count)
        social_score = int(
            max(0, min(100, round(100.0 * math.exp(-7.5 * mean_loss) + min(5.0, net_gain * 50.0))))
        )
    else:
        social_score = 50

    return SocialAnalysis(
        trades=trade_analyses,
        missed_trades=missed_trades,
        robber_events=robber_events,
        table_dynamics=TableDynamics(
            opponents=opponents_dyn,
            robber_matrix=robber_matrix,
            chat_deals_detected=[],
            embargo_turn=embargo_turn,
            embargo_note=embargo_note,
            social_score=social_score,
        ),
    )


def _format_trade_explanation(
    classification: TradeClass,
    focus_actor: Color,
    focus_partner: Color,
    f_give: dict[Resource, int],
    f_recv: dict[Resource, int],
    deltas: dict[Color, float],
    snap: GameState,
    active_p: Color,
    is_on_pov_turn: bool,
    involves_pov: bool,
    name_map: dict[Color, str],
) -> str:
    tempo_note = (
        "on your turn (spend immediately)"
        if is_on_pov_turn
        else f"on {name_map[active_p]}'s turn (exposing cards to 7-risk before your turn)"
    )
    if classification == "leader_feeding":
        return (
            f"Leader-feeding blunder: trading with {name_map[focus_partner]} "
            f"({int(_effective_vp(snap, focus_partner))} eff. VP) boosted their win odds "
            f"{deltas[focus_partner]*100:+.1f}% while shifting you {deltas[focus_actor]*100:+.1f}% "
            f"{tempo_note if involves_pov else ''}."
        ).replace("  .", ".")
    if classification == "smart_underdog":
        return (
            f"Smart underdog deal: giving extra volume ({_fmt_bundle(f_give)} for {_fmt_bundle(f_recv)}) "
            f"to trailing {name_map[focus_partner]} unlocked higher equity for you "
            f"({deltas[focus_actor]*100:+.1f}%) while pulling equity away from the table leaders."
        )
    if classification == "brilliant_leverage":
        return (
            f"Strong leverage trade ({_fmt_bundle(f_give)} for {_fmt_bundle(f_recv)}) "
            f"moved you {deltas[focus_actor]*100:+.1f}% vs {deltas[focus_partner]*100:+.1f}% for {name_map[focus_partner]}."
        )
    if classification == "overpay":
        return (
            f"Overpay: {name_map[focus_actor]} gave {_fmt_bundle(f_give)} for {_fmt_bundle(f_recv)} "
            f"({deltas[focus_actor]*100:+.1f}% win prob)."
        )
    return (
        f"Traded {_fmt_bundle(f_give)} for {_fmt_bundle(f_recv)} with {name_map[focus_partner]}: "
        f"{name_map[focus_actor]} {deltas[focus_actor]*100:+.1f}%, "
        f"{name_map[focus_partner]} {deltas[focus_partner]*100:+.1f}%."
    )


def _evaluate_trade_state_crn(
    snap: GameState,
    beliefs: PublicBeliefTracker,
    proposer: Color,
    partner: Color,
    give: Optional[dict[Resource, int]],
    receive: Optional[dict[Resource, int]],
    active_player: Optional[Color] = None,
    rollouts: int = 16,
    horizon_turns: int = 28,
    seed: int = 0,
) -> dict[Color, float]:
    """Fallback evaluator: sample Bayesian worlds, optionally trade, finish main phase (no double roll)."""
    accum: dict[Color, float] = {c: 0.0 for c in snap.seat_order}
    act_p = active_player or snap.active_player
    for i in range(rollouts):
        rng = random.Random(seed * 1009 + i * 37)
        sim = snap.clone()
        sampled = beliefs.sample_hands(rng)
        for c, h in sampled.items():
            if c != beliefs.pov_color:
                sim.players[c].hand = h
        if give is not None and receive is not None:
            sim.execute_domestic_trade(proposer, partner, give, receive, strict=False)
        _finish_current_main_phase_fallback(sim, act_p, rng)
        for _ in range(horizon_turns):
            if sim.phase == "game_over":
                break
            _rollout_turn(sim, rng)
        if sim.winner is not None:
            for c in sim.seat_order:
                accum[c] += 1.0 if c == sim.winner else 0.0
        else:
            term = analytical_win_probs(sim)
            for c in sim.seat_order:
                accum[c] += term[c]

    total = sum(accum.values()) or 1.0
    return {c: accum[c] / total for c in snap.seat_order}


def _scan_missed_trade(
    state: GameState,
    beliefs: PublicBeliefTracker,
    pov: Color,
    turn: int,
    trigger: str,
    bank_give: Optional[Resource],
    bank_receive: Optional[Resource],
    name_map: dict[Color, str],
) -> Optional[MissedTradeAlert]:
    """Fallback evaluator comparing 1:1 trade against actual 4:1 bank trade or holding cards."""
    cands = _collect_missed_trade_candidates(state, beliefs, pov, trigger, bank_give, bank_receive)
    if not cands:
        return None

    pov_hand = state.players[pov].hand
    best_alert: Optional[MissedTradeAlert] = None
    eval_seed = 7700 + turn * 13

    sim_baseline = state.clone()
    if trigger == "bank_4_to_1" and bank_give is not None and bank_receive is not None:
        sim_baseline.apply_action_dict(
            pov,
            {
                "kind": "maritime_trade",
                "give_resource": bank_give,
                "give_count": 4,
                "receive_resource": bank_receive,
                "receive_count": 1,
            },
            strict=False,
        )
        p0 = _evaluate_trade_state_crn(
            sim_baseline, beliefs, pov, pov, None, None, active_player=pov, rollouts=10, horizon_turns=28, seed=eval_seed
        )
    else:
        sim_baseline.apply_action_dict(pov, {"kind": "end_turn"}, strict=False)
        p0 = evaluate_win_probs(sim_baseline, beliefs=beliefs, rollouts=10, horizon_turns=28, seed=eval_seed)

    for partner, give_r, recv_r, prob_has, exp_cnt in cands:
        p1 = _evaluate_trade_state_crn(
            state,
            beliefs,
            pov,
            partner,
            {give_r: 1},
            {recv_r: 1},
            active_player=pov,
            rollouts=10,
            horizon_turns=28,
            seed=eval_seed,
        )
        dp_pov = round(p1[pov] - p0[pov], 4)
        dp_part = round(p1[partner] - p0[partner], 4)
        if dp_pov >= 0.015 and dp_part >= 0.005:
            expl = (
                f"{name_map[partner]} (non-leader, {state.public_vp(partner)} public VP) "
                f"had {prob_has*100:.0f}% posterior odds of holding {recv_r} (~{exp_cnt:.1f} expected). "
                f"Offering 1 {give_r} → 1 {recv_r} instead of "
                f"{'banking 4:1' if trigger == 'bank_4_to_1' else 'ending turn on ' + str(sum(pov_hand.values())) + ' cards'} "
                f"was mutually positive ({dp_pov*100:+.1f}% for you, {dp_part*100:+.1f}% for {name_map[partner]})."
            )
            cand = MissedTradeAlert(
                turn=turn,
                reason_trigger=trigger,  # type: ignore[arg-type]
                partner=partner,
                suggested_give=give_r,
                suggested_receive=recv_r,
                pov_delta=dp_pov,
                partner_delta=dp_part,
                partner_has_prob=prob_has,
                explanation=expl,
            )
            if best_alert is None or cand.pov_delta > best_alert.pov_delta:
                best_alert = cand

    return best_alert
