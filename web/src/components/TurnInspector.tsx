import React, { useEffect, useMemo, useRef } from "react";
import { PLAYER_HEX_COLORS, PLAYER_TEXT_COLORS } from "../api";
import type {
  AlternativeMove,
  BoardGeometryPayload,
  Color,
  HighlightTarget,
  PlacementGrade,
  PlayerInfo,
  TurnSnapshot,
} from "../types";
import type { BoardLookup } from "../utils/boardRefs";
import { RichText } from "./RichText";

interface TurnInspectorProps {
  snapshot: TurnSnapshot;
  players: PlayerInfo[];
  placements: PlacementGrade[];
  geometry: BoardGeometryPayload;
  lookup: BoardLookup;
  povColor: Color;
  selectedAltId: string | null;
  pinnedTarget?: HighlightTarget | null;
  onHoverRef: (target: HighlightTarget | null) => void;
  onPinRef: (target: HighlightTarget) => void;
  onPreviewOverlay: (targets: HighlightTarget[], label: string, id: string | null) => void;
  onClearOverlay: () => void;
  /** Sends a turn-specific question to the Coach tab. */
  onAskCoach?: (question: string) => void;
}

function summarizeEvent(ev: Record<string, unknown>, nameMap: Record<string, string>): string {
  const t = String(ev.type ?? "");
  const actor = nameMap[String(ev.actor)] ?? String(ev.actor ?? "");
  if (t === "setup_settlement") return `${actor} placed starting settlement on V${ev.vertex_id} (Round ${ev.round_num})`;
  if (t === "setup_road") return `${actor} placed starting road on E${ev.edge_id}`;
  if (t === "roll_dice") return `${actor} rolled ${ev.total} (${ev.die1}+${ev.die2})`;
  if (t === "discard") return `${actor} discarded ${Object.values((ev.cards as Record<string, number>) ?? {}).reduce((a, b) => a + b, 0)} cards`;
  if (t === "move_robber") return `${actor} moved robber to Hex ${ev.hex_id}${ev.victim ? ` targeting ${nameMap[String(ev.victim)] ?? ev.victim}` : ""}`;
  if (t === "steal") return `${actor} stole ${ev.resource ? String(ev.resource) : "a card"} from ${nameMap[String(ev.victim)] ?? ev.victim}`;
  if (t === "build_road") return `${actor} built a road on E${ev.edge_id}`;
  if (t === "build_settlement") return `${actor} built a settlement on V${ev.vertex_id}`;
  if (t === "build_city") return `${actor} upgraded city on V${ev.vertex_id}`;
  if (t === "buy_dev_card") return `${actor} bought a development card`;
  if (t === "play_dev_card") return `${actor} played ${String(ev.card).replace("_", " ")}`;
  if (t === "maritime_trade") return `${actor} traded ${ev.give_count} ${ev.give_resource} → ${ev.receive_count} ${ev.receive_resource} (bank)`;
  if (t === "trade_offer") {
    const g = Object.entries((ev.give as Record<string, number>) ?? {}).filter(([, v]) => v > 0).map(([k, v]) => `${v} ${k}`).join(", ");
    const r = Object.entries((ev.receive as Record<string, number>) ?? {}).filter(([, v]) => v > 0).map(([k, v]) => `${v} ${k}`).join(", ");
    return `${actor} offered ${g} for ${r}`;
  }
  if (t === "trade_response") {
    const r = String(ev.response);
    const verb = r === "accept" ? "accepted" : r === "decline" ? "declined" : r === "counter" ? "countered" : r;
    return `${actor} ${verb} trade`;
  }
  if (t === "trade_execute") {
    const p = nameMap[String(ev.partner)] ?? String(ev.partner);
    const g = Object.entries((ev.give as Record<string, number>) ?? {}).filter(([, v]) => v > 0).map(([k, v]) => `${v} ${k}`).join(", ");
    const r = Object.entries((ev.receive as Record<string, number>) ?? {}).filter(([, v]) => v > 0).map(([k, v]) => `${v} ${k}`).join(", ");
    return `${actor} traded ${g} ↔ ${r} with ${p}`;
  }
  if (t === "trade_cancel") return `${actor} cancelled trade offer`;
  if (t === "game_over") return `Game over — ${nameMap[String(ev.winner)] ?? ev.winner} wins!`;
  return "";
}

function summarizeDecisionEvents(events: Array<Record<string, unknown>>, nameMap: Record<string, string>): string {
  const parts = events
    .filter((ev) => {
      const t = String(ev.type ?? "");
      return t !== "roll_dice" && t !== "end_turn" && t !== "chat_message" && t !== "trade_offer" && t !== "trade_response" && t !== "trade_cancel";
    })
    .map((ev) => summarizeEvent(ev, nameMap))
    .filter((s) => s.length > 0);
  if (parts.length === 0) return "Held cards & ended turn";
  return parts.join(" · ");
}

function formatDeltaPct(delta: number): string {
  const pct = delta * 100;
  return `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`;
}

const AskCoachButton: React.FC<{ question: string; onAsk?: (q: string) => void; label?: string }> = ({
  question,
  onAsk,
  label = "Ask coach why",
}) => {
  if (!onAsk) return null;
  return (
    <button
      type="button"
      className="ask-coach-link"
      onClick={() => onAsk(question)}
      title={question}
    >
      {label} <span aria-hidden="true">→</span>
    </button>
  );
};

const TurnInspectorImpl: React.FC<TurnInspectorProps> = ({
  snapshot,
  players,
  placements,
  lookup,
  povColor,
  selectedAltId,
  pinnedTarget,
  onHoverRef,
  onPinRef,
  onPreviewOverlay,
  onClearOverlay,
  onAskCoach,
}) => {
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const nameMap: Record<string, string> = useMemo(
    () => Object.fromEntries(players.map((p) => [p.color, p.name])),
    [players]
  );
  const seatOrder: Color[] = useMemo(() => players.map((p) => p.color), [players]);

  // New turn → start reading from the top instead of wherever the previous turn was scrolled
  useEffect(() => {
    if (bodyRef.current) bodyRef.current.scrollTop = 0;
  }, [snapshot.turn, snapshot.phase]);

  const placementsForTurn = snapshot.phase === "setup"
    ? placements.filter((p) => p.turn === snapshot.turn)
    : [];

  const formattedEvents = snapshot.events
    .filter((ev) => ev.type !== "end_turn" && ev.type !== "chat_message")
    .map((ev, i) => ({ id: i, text: summarizeEvent(ev, nameMap) }))
    .filter((x) => x.text.length > 0);

  const togglePreview = (targets: HighlightTarget[], label: string, id: string) => {
    if (selectedAltId === id) {
      onClearOverlay();
    } else {
      onPreviewOverlay(targets, label, id);
    }
  };

  const mainActiveProb =
    snapshot.alternatives.length > 0
      ? (snapshot.win_probs[povColor] ?? 0)
      : (snapshot.win_probs[snapshot.active_player] ?? 0);
  const topAlt = snapshot.alternatives[0];
  const mainBestAltDelta = topAlt?.win_prob_delta ?? 0;
  const topAltWithinNoise = Boolean(topAlt?.within_noise);
  const topAltSignificant = Boolean(topAlt && !topAltWithinNoise && mainBestAltDelta > 0.008);
  const mainMatchesBest = snapshot.alternatives.length > 0 && !topAltSignificant;
  const mainPlayedSummary = summarizeDecisionEvents(snapshot.events, nameMap);
  const isPovTurn = snapshot.active_player === povColor;
  const activeName = nameMap[snapshot.active_player] ?? snapshot.active_player;

  let mainAskQuestion: string;
  if (topAltSignificant && topAlt) {
    const bestTitle = lookup.formatAlternativeLabel(topAlt.label).title;
    mainAskQuestion = `On this turn I played: ${mainPlayedSummary}. Why does the engine prefer "${bestTitle}" (${formatDeltaPct(mainBestAltDelta)} win equity)? Explain the board reasoning and what I should have noticed.`;
  } else if (snapshot.alternatives.length > 0) {
    mainAskQuestion = `On this turn I played: ${mainPlayedSummary}. Was that the right plan, and what should I be setting up for my next turn?`;
  } else if (isPovTurn) {
    mainAskQuestion = `Was my play on this turn (${mainPlayedSummary}) right, and what should I be planning next?`;
  } else {
    mainAskQuestion = `What did ${activeName}'s turn (${mainPlayedSummary}) change for me, and how should I respond?`;
  }

  return (
    <div ref={bodyRef} className="inspector-body" style={{ gap: 14 }}>
      {snapshot.key_moment && (
        <div className={`key-moment-banner ${snapshot.key_moment.severity}`}>
          <div className="km-kicker">
            {snapshot.key_moment.category} · {snapshot.key_moment.severity}
          </div>
          <div className="km-headline">{snapshot.key_moment.headline}</div>
        </div>
      )}

      <div>
        <h3 className="section-label">4-Player Turn Equity Shift</h3>
        <div className="delta-bars">
          {seatOrder.map((c) => {
            const d = snapshot.win_prob_deltas[c] ?? 0;
            const pct = d * 100;
            const widthPct = Math.min(50, Math.abs(pct) * 2.5);
            const leftPct = pct >= 0 ? 50 : 50 - widthPct;
            return (
              <div key={c} className="delta-row">
                <span className="delta-name" style={{ color: PLAYER_TEXT_COLORS[c] }}>
                  <span className="color-dot" style={{ backgroundColor: PLAYER_HEX_COLORS[c] }} />
                  {nameMap[c]}
                </span>
                <div className="delta-track">
                  <div className="delta-center" />
                  <div
                    className="delta-fill"
                    style={{
                      left: `${leftPct}%`,
                      width: `${widthPct}%`,
                      backgroundColor: pct >= 0 ? "#15803D" : "#B91C1C",
                    }}
                  />
                </div>
                <span className={`delta-num ${pct > 0.05 ? "pos" : pct < -0.05 ? "neg" : ""}`}>
                  {pct >= 0 ? "+" : ""}
                  {pct.toFixed(1)}%
                </span>
              </div>
            );
          })}
        </div>
      </div>

      <div>
        <h3 className="section-label">Coach Note</h3>
        <div className="coach-note-box">
          <RichText
            text={snapshot.coach_note}
            lookup={lookup}
            onHoverRef={onHoverRef}
            onPinRef={onPinRef}
            pinnedTarget={pinnedTarget}
            inlineOnly
          />
        </div>
      </div>

      {/* Opening Draft: Explicit Played vs Engine Recommendation */}
      {placementsForTurn.length > 0 &&
        placementsForTurn.map((placement) => {
          const isTied = Boolean(placement.within_noise);
          const isBest = !isTied && Math.abs(placement.win_prob_delta) <= 0.008;
          const playedId = `played-place-${placement.pick_index}`;
          const playedTargets: HighlightTarget[] = [
            { kind: "vertex", vertex_id: placement.vertex_id, label: `V${placement.vertex_id}` },
            { kind: "edge", edge_id: placement.road_edge_id, label: `E${placement.road_edge_id}` },
          ];
          const altCandidates = placement.top_alternatives.filter(
            (cand) => !(cand.vertex_id === placement.vertex_id && cand.road_edge_id === placement.road_edge_id)
          );
          const hasBetterAlt = !isTied && altCandidates.some((c) => c.win_prob_delta > 0.008);
          const pickerName = nameMap[placement.player] ?? placement.player;
          const bestCand = altCandidates[0];
          const who = placement.is_pov ? "my" : `${pickerName}'s`;
          const sePct = placement.win_prob_se ? `±${(placement.win_prob_se * 100).toFixed(1)}% SE` : "";
          const placementQuestion =
            hasBetterAlt && bestCand
              ? `For opening pick #${placement.pick_index + 1}, why does the engine prefer V${bestCand.vertex_id} (${lookup.vertexCombo(bestCand.vertex_id)}) with road E${bestCand.road_edge_id} over ${who} V${placement.vertex_id} (${lookup.vertexCombo(placement.vertex_id)}) with road E${placement.road_edge_id}? Cover resources, numbers, expansion room, and ports.`
              : `For opening pick #${placement.pick_index + 1}, why was V${placement.vertex_id} (${lookup.vertexCombo(placement.vertex_id)}) with road E${placement.road_edge_id} a strong pick, and what should the follow-up plan be?`;

          return (
            <div key={`placement-${placement.pick_index}`}>
              <div className="section-head-row">
                <h3 className="section-label">
                  Played vs Engine · Pick #{placement.pick_index + 1} ({pickerName}) · Grade {placement.grade}
                </h3>
                <AskCoachButton question={placementQuestion} onAsk={onAskCoach} />
              </div>
              <p className="social-copy" style={{ marginBottom: 8 }}>
                <RichText
                  text={placement.note}
                  lookup={lookup}
                  onHoverRef={onHoverRef}
                  onPinRef={onPinRef}
                  pinnedTarget={pinnedTarget}
                  inlineOnly
                />
              </p>

              <div className="compare-stack">
                {/* PLAYED card */}
                <button
                  type="button"
                  className={`compare-card played ${selectedAltId === playedId ? "selected" : ""}`}
                  onMouseEnter={() => onPreviewOverlay(playedTargets, "Played", playedId)}
                  onMouseLeave={() => {
                    if (selectedAltId !== playedId) onClearOverlay();
                  }}
                  onClick={() => togglePreview(playedTargets, "Played", playedId)}
                >
                  <div className="compare-card-main">
                    <div className="compare-badge-row">
                      <span className="compare-badge played">PLAYED</span>
                      {isBest && <span className="compare-badge best">ENGINE BEST</span>}
                      {isTied && <span className="compare-badge noise">WITHIN NOISE</span>}
                    </div>
                    <div className="compare-title">{lookup.vertexCombo(placement.vertex_id)}</div>
                    <div className="compare-sub">
                      V{placement.vertex_id} · Road E{placement.road_edge_id} · {placement.pips} pips
                    </div>
                  </div>
                  <div className="compare-prob-col">
                    <span className="compare-prob">{(placement.win_prob * 100).toFixed(1)}%</span>
                    <span className={`compare-delta ${isBest ? "pos" : isTied ? "muted" : "neg"}`}>
                      {isBest
                        ? "Top pick"
                        : isTied
                          ? `Tied${sePct ? ` (${sePct})` : ""}`
                          : `${formatDeltaPct(placement.win_prob_delta)} vs best`}
                    </span>
                    {!isBest && !isTied && sePct && <span className="compare-se">{sePct}</span>}
                  </div>
                </button>

                {altCandidates.length > 0 && (
                  <>
                    <div className="compare-sublabel">
                      {hasBetterAlt ? "Engine Recommended Alternatives" : "Other Engine Candidates"}
                    </div>
                    {altCandidates.map((cand, idx) => {
                      const cid = `place-${placement.pick_index}-${cand.vertex_id}-${cand.road_edge_id}`;
                      const isRec = !isTied && idx === 0 && cand.win_prob_delta > 0.008;
                      const deltaLbl = formatDeltaPct(cand.win_prob_delta);
                      const targets: HighlightTarget[] = [
                        { kind: "vertex", vertex_id: cand.vertex_id, label: `V${cand.vertex_id}` },
                        { kind: "edge", edge_id: cand.road_edge_id, label: `E${cand.road_edge_id}` },
                      ];
                      return (
                        <button
                          key={cid}
                          type="button"
                          className={`compare-card ${isRec ? "recommended" : ""} ${selectedAltId === cid ? "selected" : ""}`}
                          onMouseEnter={() => onPreviewOverlay(targets, deltaLbl, cid)}
                          onMouseLeave={() => {
                            if (selectedAltId !== cid) onClearOverlay();
                          }}
                          onClick={() => togglePreview(targets, deltaLbl, cid)}
                        >
                          <div className="compare-card-main">
                            <div className="compare-badge-row">
                              <span className={`compare-badge ${isRec ? "best" : "alt"}`}>
                                {isRec ? "RECOMMENDED" : "ALTERNATIVE"}
                              </span>
                            </div>
                            <div className="compare-title">{lookup.vertexCombo(cand.vertex_id)}</div>
                            <div className="compare-sub">
                              V{cand.vertex_id} · Road E{cand.road_edge_id} · {cand.pips} pips · {cand.resources.join(", ")} · {cand.reason}
                            </div>
                          </div>
                          <div className="compare-prob-col">
                            <span className="compare-prob">{(cand.win_prob * 100).toFixed(1)}%</span>
                            <span
                              className={`compare-delta ${
                                isTied
                                  ? "muted"
                                  : cand.win_prob_delta > 0
                                    ? "pos"
                                    : cand.win_prob_delta < 0
                                      ? "neg"
                                      : ""
                              }`}
                            >
                              {deltaLbl} vs played
                            </span>
                          </div>
                        </button>
                      );
                    })}
                  </>
                )}
              </div>
            </div>
          );
        })}

      {/* Main-Phase: Explicit Played vs Engine Recommendation */}
      {placementsForTurn.length === 0 && (
        <div>
          <div className="section-head-row">
            <h3 className="section-label">
              {snapshot.alternatives.length > 0 ? "Played vs Engine Recommendation" : "Action Taken This Turn"}
            </h3>
            <AskCoachButton
              question={mainAskQuestion}
              onAsk={onAskCoach}
              label={topAltSignificant ? "Ask coach why" : "Ask coach"}
            />
          </div>
          <div className="compare-stack">
            <div
              role={snapshot.actual_highlights.length > 0 ? "button" : undefined}
              tabIndex={snapshot.actual_highlights.length > 0 ? 0 : undefined}
              className={`compare-card played static-able ${snapshot.actual_highlights.length > 0 ? "clickable" : ""} ${selectedAltId === "played-main" ? "selected" : ""}`}
              onMouseEnter={() => {
                if (snapshot.actual_highlights.length > 0) {
                  onPreviewOverlay(snapshot.actual_highlights, "Played", "played-main");
                }
              }}
              onMouseLeave={() => {
                if (selectedAltId !== "played-main") onClearOverlay();
              }}
              onClick={() => {
                if (snapshot.actual_highlights.length > 0) {
                  togglePreview(snapshot.actual_highlights, "Played", "played-main");
                }
              }}
            >
              <div className="compare-card-main">
                <div className="compare-badge-row">
                  <span className="compare-badge played">PLAYED</span>
                  {mainMatchesBest && (
                    <span className={`compare-badge ${topAltWithinNoise && mainBestAltDelta > 0.005 ? "noise" : "best"}`}>
                      {topAltWithinNoise && mainBestAltDelta > 0.005 ? "TIED / WITHIN NOISE" : "MATCHES ENGINE BEST"}
                    </span>
                  )}
                </div>
                <div className="compare-title">
                  <RichText
                    text={mainPlayedSummary}
                    lookup={lookup}
                    onHoverRef={onHoverRef}
                    onPinRef={onPinRef}
                    pinnedTarget={pinnedTarget}
                    inlineOnly
                  />
                </div>
                {snapshot.roll_total !== null && (
                  <div className="compare-sub">
                    {nameMap[snapshot.active_player] ?? snapshot.active_player} rolled {snapshot.roll_total}
                  </div>
                )}
              </div>
              <div className="compare-prob-col">
                <span className="compare-prob">{(mainActiveProb * 100).toFixed(1)}%</span>
                <span className="compare-delta muted">
                  {snapshot.alternatives.length > 0 ? "Your equity" : "Active equity"}
                </span>
              </div>
            </div>

            {snapshot.alternatives.length > 0 && (
              <>
                <div className="compare-sublabel">
                  {topAltSignificant
                    ? "Engine Recommended Better Line (hover to preview)"
                    : "Other Engine Lines Considered (hover to preview)"}
                </div>
                {snapshot.alternatives.map((alt: AlternativeMove, idx: number) => {
                  const isNoise = Boolean(alt.within_noise);
                  const isRec = !isNoise && idx === 0 && alt.win_prob_delta > 0.008;
                  const deltaLbl = formatDeltaPct(alt.win_prob_delta);
                  const seLbl = alt.win_prob_se ? `±${(alt.win_prob_se * 100).toFixed(1)}% SE` : "";
                  const fmt = lookup.formatAlternativeLabel(alt.label);
                  const detailText = alt.engine_reason ?? alt.description;
                  return (
                    <button
                      key={alt.id}
                      type="button"
                      className={`compare-card ${isRec ? "recommended" : ""} ${selectedAltId === alt.id ? "selected" : ""}`}
                      onMouseEnter={() => onPreviewOverlay(alt.highlights, deltaLbl, alt.id)}
                      onMouseLeave={() => {
                        if (selectedAltId !== alt.id) onClearOverlay();
                      }}
                      onClick={() => togglePreview(alt.highlights, deltaLbl, alt.id)}
                    >
                      <div className="compare-card-main">
                        <div className="compare-badge-row">
                          <span className={`compare-badge ${isRec ? "best" : isNoise ? "noise" : "alt"}`}>
                            {isRec ? "RECOMMENDED" : isNoise ? "WITHIN NOISE" : "ALTERNATIVE"}
                          </span>
                          {fmt.refCode && (
                            <span className="compare-ref-tag">{fmt.refCode}</span>
                          )}
                        </div>
                        <div className="compare-title">{fmt.title}</div>
                        <div className="compare-sub">
                          <RichText
                            text={detailText}
                            lookup={lookup}
                            onHoverRef={onHoverRef}
                            onPinRef={onPinRef}
                            pinnedTarget={pinnedTarget}
                            inlineOnly
                          />
                        </div>
                      </div>
                      <div className="compare-prob-col">
                        <span className="compare-prob">{(alt.win_prob * 100).toFixed(1)}%</span>
                        <span
                          className={`compare-delta ${
                            isNoise
                              ? "muted"
                              : alt.win_prob_delta > 0
                                ? "pos"
                                : alt.win_prob_delta < 0
                                  ? "neg"
                                  : ""
                          }`}
                        >
                          {deltaLbl} vs played
                        </span>
                        {seLbl && <span className="compare-se">{seLbl}</span>}
                      </div>
                    </button>
                  );
                })}
              </>
            )}
          </div>
        </div>
      )}

      {snapshot.chat_messages.length > 0 && (
        <div>
          <h3 className="section-label">Table Chat This Turn</h3>
          <div className="chat-inline-list">
            {snapshot.chat_messages.map((m) => (
              <div key={m.seq} className="chat-bubble">
                <span className="chat-author" style={{ color: PLAYER_TEXT_COLORS[m.actor] }}>
                  {m.actor_name}:
                </span>
                {m.text}
              </div>
            ))}
          </div>
        </div>
      )}

      <div>
        <h3 className="section-label">Full Turn Log</h3>
        <div className="event-feed">
          {formattedEvents.length === 0 ? (
            <div className="event-line" style={{ color: "var(--muted)" }}>
              No board-changing actions recorded.
            </div>
          ) : (
            formattedEvents.map((item) => (
              <div key={item.id} className="event-line">
                <RichText
                  text={item.text}
                  lookup={lookup}
                  onHoverRef={onHoverRef}
                  onPinRef={onPinRef}
                  pinnedTarget={pinnedTarget}
                  inlineOnly
                />
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};

export const TurnInspector = React.memo(TurnInspectorImpl);
