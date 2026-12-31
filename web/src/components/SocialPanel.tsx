import React, { useState } from "react";
import { PLAYER_HEX_COLORS, PLAYER_TEXT_COLORS } from "../api";
import type { Color, PlayerInfo, Resource, SocialAnalysis } from "../types";

interface SocialPanelProps {
  social: SocialAnalysis;
  players: PlayerInfo[];
  onJumpToTurn: (turn: number) => void;
}

type FilterMode = "all" | "trades" | "missed" | "robber" | "chat";

function fmtBundle(bundle: Record<Resource, number>): string {
  const parts = Object.entries(bundle)
    .filter(([, n]) => n > 0)
    .map(([r, n]) => `${n} ${r}`);
  return parts.length ? parts.join(", ") : "none";
}

function classLabel(cls: string): string {
  return cls.replace(/_/g, " ");
}

export const SocialPanel: React.FC<SocialPanelProps> = ({ social, players, onJumpToTurn }) => {
  const [filter, setFilter] = useState<FilterMode>("all");
  const nameMap: Record<string, string> = Object.fromEntries(players.map((p) => [p.color, p.name]));
  const seatOrder: Color[] = players.map((p) => p.color);

  return (
    <div className="inspector-body" style={{ gap: 14 }}>
      <div className="filter-pills" role="group" aria-label="Filter social events">
        {(
          [
            ["all", "All"],
            ["trades", `Trades (${social.trades.length})`],
            ["missed", `Missed (${social.missed_trades.length})`],
            ["robber", `Robber (${social.robber_events.length})`],
            ["chat", "Table Chat"],
          ] as Array<[FilterMode, string]>
        ).map(([key, label]) => (
          <button
            key={key}
            id={`social-filter-${key}`}
            type="button"
            className={`filter-pill ${filter === key ? "active" : ""}`}
            onClick={() => setFilter(key)}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Embargo Notice */}
      {social.table_dynamics.embargo_note && (filter === "all" || filter === "trades") && (
        <div className="scarcity-callout">{social.table_dynamics.embargo_note}</div>
      )}

      {/* Trades */}
      {(filter === "all" || filter === "trades") && (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <h3 className="section-label" style={{ marginBottom: 0 }}>
            Trade Lifecycles & 4-Player Equity
          </h3>
          {social.trades.length === 0 ? (
            <div className="coach-note-box">No player-to-player trade offers recorded.</div>
          ) : (
            social.trades.map((tr) => (
              <button
                key={tr.trade_id}
                type="button"
                className="social-card"
                onClick={() => onJumpToTurn(tr.turn)}
              >
                <div className="social-card-head">
                  <span className="social-title">
                    Turn {tr.turn} · {nameMap[tr.proposer]}
                    {tr.partner ? ` ↔ ${nameMap[tr.partner]}` : " (offer)"}
                  </span>
                  <span className={`badge ${tr.classification}`}>{classLabel(tr.classification)}</span>
                </div>

                <div style={{ fontSize: 12.5, fontWeight: 600 }}>
                  {fmtBundle(tr.give)} <span style={{ color: "var(--muted)" }}>for</span> {fmtBundle(tr.receive)}
                  {!tr.is_on_pov_turn && tr.involves_pov && (
                    <span style={{ color: "var(--muted)", fontWeight: 400 }}> · off-turn</span>
                  )}
                </div>

                {tr.status === "executed" && (
                  <div className="delta-bars">
                    {seatOrder.map((c) => {
                      const pct = (tr.win_prob_delta[c] ?? 0) * 100;
                      const widthPct = Math.min(50, Math.abs(pct) * 2.2);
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
                )}

                {tr.responses.length > 0 && (
                  <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                    Responses:{" "}
                    {tr.responses
                      .map((r) => {
                        const verb = r.response === "accept" ? "accepted" : r.response === "decline" ? "declined" : "countered";
                        return `${nameMap[r.actor]} ${verb}`;
                      })
                      .join(" · ")}
                  </div>
                )}

                <p className="social-copy">{tr.explanation}</p>
                {tr.scarcity_note && <div className="scarcity-callout">{tr.scarcity_note}</div>}
              </button>
            ))
          )}
        </div>
      )}

      {/* Missed Trades */}
      {(filter === "all" || filter === "missed") && (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <h3 className="section-label" style={{ marginBottom: 0 }}>
            Missed Mutually-Beneficial Trades
          </h3>
          {social.missed_trades.length === 0 ? (
            <div className="coach-note-box">No major missed non-leader trades detected.</div>
          ) : (
            social.missed_trades.map((m, idx) => (
              <button
                key={`missed-${m.turn}-${idx}`}
                type="button"
                className="social-card"
                onClick={() => onJumpToTurn(m.turn)}
              >
                <div className="social-card-head">
                  <span className="social-title">
                    Turn {m.turn} · 1 {m.suggested_give} → 1 {m.suggested_receive} w/ {nameMap[m.partner]}
                  </span>
                  <span className="badge missed">
                    {m.reason_trigger === "bank_4_to_1" ? "4:1 bank" : "high hand"}
                  </span>
                </div>
                <p className="social-copy">{m.explanation}</p>
                <div style={{ fontSize: 11.5, color: "var(--pos)", fontWeight: 600 }}>
                  Est. mutual EV: You +{(m.pov_delta * 100).toFixed(1)}% · {nameMap[m.partner]} +{(m.partner_delta * 100).toFixed(1)}% (public prob {(m.partner_has_prob * 100).toFixed(0)}%)
                </div>
              </button>
            ))
          )}
        </div>
      )}

      {/* Robber Politics */}
      {(filter === "all" || filter === "robber") && (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <h3 className="section-label" style={{ marginBottom: 0 }}>
            Robber Politics & Threat Targeting
          </h3>
          {social.robber_events.length === 0 ? (
            <div className="coach-note-box">No robber moves recorded.</div>
          ) : (
            social.robber_events.map((rob, idx) => (
              <button
                key={`rob-${rob.turn}-${idx}`}
                type="button"
                className="social-card"
                onClick={() => onJumpToTurn(rob.turn)}
              >
                <div className="social-card-head">
                  <span className="social-title">
                    Turn {rob.turn} · {nameMap[rob.actor]} → Hex {rob.chosen_hex}
                    {rob.chosen_victim ? ` (${nameMap[rob.chosen_victim]})` : ""}
                  </span>
                  {rob.is_revenge_rob ? (
                    <span className="badge revenge">Revenge Rob</span>
                  ) : (
                    <span className={`badge ${rob.win_prob_delta <= -0.025 ? "overpay" : "good"}`}>
                      {(rob.win_prob_delta * 100).toFixed(1)}% vs best
                    </span>
                  )}
                </div>
                <p className="social-copy">{rob.explanation}</p>
                {rob.linked_chat_deal && (
                  <div style={{ fontSize: 11.5, color: "var(--info)" }}>
                    Linked chat: {rob.linked_chat_deal}
                  </div>
                )}
              </button>
            ))
          )}
        </div>
      )}

      {/* Table Dynamics & Chat Highlights */}
      {(filter === "all" || filter === "chat") && (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <h3 className="section-label" style={{ marginBottom: 0 }}>
            Opponent Acceptance & Robber Heat
          </h3>
          <table className="dynamics-table">
            <thead>
              <tr>
                <th>Opponent</th>
                <th>Offers Accepted</th>
                <th>Robbed You</th>
                <th>You Robbed</th>
              </tr>
            </thead>
            <tbody>
              {social.table_dynamics.opponents.map((opp) => (
                <tr key={opp.color}>
                  <td style={{ fontWeight: 600, color: PLAYER_TEXT_COLORS[opp.color] }}>{opp.name}</td>
                  <td className="mono">
                    {opp.accepted_by_opponent}/{opp.offers_sent_by_pov} ({Math.round(opp.acceptance_rate * 100)}%)
                  </td>
                  <td className="mono">{opp.robs_against_pov}×</td>
                  <td className="mono">{opp.robs_by_pov}×</td>
                </tr>
              ))}
            </tbody>
          </table>

          {social.table_dynamics.chat_deals_detected.length > 0 && (
            <div>
              <h3 className="section-label">Key Political / Deal Chat Lines</h3>
              <div className="chat-inline-list">
                {social.table_dynamics.chat_deals_detected.map((line, i) => (
                  <div key={i} className="chat-bubble">
                    {line}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
