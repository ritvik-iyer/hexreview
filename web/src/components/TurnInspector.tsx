import React from "react";
import { PLAYER_HEX_COLORS, PLAYER_TEXT_COLORS } from "../api";
import type {
  AlternativeMove,
  Color,
  HighlightTarget,
  PlacementGrade,
  PlayerInfo,
  TurnSnapshot,
} from "../types";

interface TurnInspectorProps {
  snapshot: TurnSnapshot;
  players: PlayerInfo[];
  placements: PlacementGrade[];
  selectedAltId: string | null;
  onPreviewOverlay: (targets: HighlightTarget[], label: string, id: string | null) => void;
  onClearOverlay: () => void;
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

export const TurnInspector: React.FC<TurnInspectorProps> = ({
  snapshot,
  players,
  placements,
  selectedAltId,
  onPreviewOverlay,
  onClearOverlay,
}) => {
  const nameMap: Record<string, string> = Object.fromEntries(players.map((p) => [p.color, p.name]));
  const seatOrder: Color[] = players.map((p) => p.color);

  const placementsForTurn = snapshot.phase === "setup"
    ? placements.filter((p) => p.turn === snapshot.turn)
    : [];

  const formattedEvents = snapshot.events
    .filter((ev) => ev.type !== "end_turn" && ev.type !== "chat_message")
    .map((ev, i) => ({ id: i, text: summarizeEvent(ev, nameMap) }))
    .filter((x) => x.text.length > 0);

  return (
    <div className="inspector-body" style={{ gap: 14 }}>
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
        <div className="coach-note-box">{snapshot.coach_note}</div>
      </div>

      {placementsForTurn.length > 0 && placementsForTurn.map((placement) => (
        <div key={`placement-${placement.pick_index}`}>
          <h3 className="section-label">
            Opening Draft Pick #{placement.pick_index + 1} · {nameMap[placement.player] ?? placement.player} · Grade {placement.grade}
          </h3>
          <p className="social-copy" style={{ marginBottom: 8 }}>
            {placement.note}
          </p>
          <div className="alt-list">
            {placement.top_alternatives.map((cand) => {
              const cid = `place-${placement.pick_index}-${cand.vertex_id}`;
              const label = `${cand.win_prob_delta >= 0 ? "+" : ""}${(cand.win_prob_delta * 100).toFixed(1)}%`;
              const targets: HighlightTarget[] = [
                { kind: "vertex", vertex_id: cand.vertex_id, label: `V${cand.vertex_id}` },
                { kind: "edge", edge_id: cand.road_edge_id, label: `E${cand.road_edge_id}` },
              ];
              return (
                <button
                  key={cid}
                  type="button"
                  className={`alt-row ${selectedAltId === cid ? "selected" : ""}`}
                  onMouseEnter={() => onPreviewOverlay(targets, label, cid)}
                  onMouseLeave={() => {
                    if (selectedAltId !== cid) onClearOverlay();
                  }}
                  onClick={() => onPreviewOverlay(targets, label, cid)}
                >
                  <div className="alt-top">
                    <span className="alt-label">
                      Vertex V{cand.vertex_id} + Road E{cand.road_edge_id} ({cand.pips} pips)
                    </span>
                    <span className={`delta-num ${cand.win_prob_delta >= 0 ? "pos" : "neg"}`}>
                      {label}
                    </span>
                  </div>
                  <div className="alt-desc">
                    {cand.resources.join(", ")} · {cand.reason}
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      ))}

      {placementsForTurn.length === 0 && snapshot.alternatives.length > 0 && (
        <div>
          <h3 className="section-label">Engine Alternatives (Hover to preview)</h3>
          <div className="alt-list">
            {snapshot.alternatives.map((alt: AlternativeMove) => {
              const deltaLbl = `${alt.win_prob_delta >= 0 ? "+" : ""}${(alt.win_prob_delta * 100).toFixed(1)}%`;
              return (
                <button
                  key={alt.id}
                  type="button"
                  className={`alt-row ${selectedAltId === alt.id ? "selected" : ""}`}
                  onMouseEnter={() => onPreviewOverlay(alt.highlights, deltaLbl, alt.id)}
                  onMouseLeave={() => {
                    if (selectedAltId !== alt.id) onClearOverlay();
                  }}
                  onClick={() => onPreviewOverlay(alt.highlights, deltaLbl, alt.id)}
                >
                  <div className="alt-top">
                    <span className="alt-label">{alt.label}</span>
                    <span className={`delta-num ${alt.win_prob_delta >= 0 ? "pos" : "neg"}`}>
                      {deltaLbl}
                    </span>
                  </div>
                  <div className="alt-desc">{alt.description}</div>
                </button>
              );
            })}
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
        <h3 className="section-label">Actions This Turn</h3>
        <div className="event-feed">
          {formattedEvents.length === 0 ? (
            <div className="event-line" style={{ color: "var(--muted)" }}>
              No board-changing actions recorded.
            </div>
          ) : (
            formattedEvents.map((item) => (
              <div key={item.id} className="event-line">
                {item.text}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
