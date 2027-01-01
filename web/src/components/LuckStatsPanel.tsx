import React from "react";
import { PLAYER_TEXT_COLORS } from "../api";
import type { LuckStats, Resource } from "../types";

interface LuckStatsPanelProps {
  luck: LuckStats;
}

const RES_ORDER: Resource[] = ["wood", "brick", "sheep", "wheat", "ore"];

const LuckStatsPanelImpl: React.FC<LuckStatsPanelProps> = ({ luck }) => {
  const maxCount = Math.max(
    1,
    ...luck.dice_distribution.map((d) => Math.max(d.actual, d.expected))
  );

  return (
    <div className="inspector-body" style={{ gap: 16 }}>
      <div>
        <h3 className="section-label">
          Dice Roll Distribution ({luck.total_rolls} rolls)
        </h3>
        <div className="dice-chart-grid" role="img" aria-label="Expected versus actual 2d6 dice distribution">
          {luck.dice_distribution.map((d) => {
            const expH = (d.expected / maxCount) * 100;
            const actH = (d.actual / maxCount) * 100;
            const isHot = d.number === 6 || d.number === 8;
            return (
              <div key={d.number} className="dice-col" title={`${d.number}: actual ${d.actual}, expected ${d.expected.toFixed(1)}`}>
                <div className="dice-bars">
                  <div className="dice-bar-exp" style={{ height: `${Math.max(2, expH)}%` }} />
                  <div
                    className={`dice-bar-act ${isHot ? "hot" : ""}`}
                    style={{ height: `${Math.max(d.actual > 0 ? 4 : 0, actH)}%` }}
                  />
                </div>
                <span className="dice-num">{d.number}</span>
              </div>
            );
          })}
        </div>
        <div style={{ display: "flex", gap: 14, fontSize: 11, color: "var(--muted)", marginTop: 6 }}>
          <span>Gray bar: expected 2d6</span>
          <span>Dark/Red bar: actual rolls</span>
        </div>
      </div>

      <div>
        <h3 className="section-label">Production Luck vs Expected</h3>
        <table className="dynamics-table">
          <thead>
            <tr>
              <th>Player</th>
              <th>Actual</th>
              <th>Expected</th>
              <th>Delta</th>
              <th>7-Outs</th>
            </tr>
          </thead>
          <tbody>
            {luck.player_luck.map((pl) => (
              <tr key={pl.color}>
                <td style={{ fontWeight: 700, color: PLAYER_TEXT_COLORS[pl.color] }}>
                  {pl.name}
                </td>
                <td className="mono">{pl.actual_cards}</td>
                <td className="mono">{pl.expected_cards.toFixed(1)}</td>
                <td
                  className="mono"
                  style={{
                    fontWeight: 700,
                    color: pl.delta_cards >= 0 ? "var(--pos)" : "var(--neg)",
                  }}
                >
                  {pl.delta_cards >= 0 ? "+" : ""}
                  {pl.delta_cards.toFixed(1)}
                </td>
                <td className="mono">{pl.seven_out_losses}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div>
        <h3 className="section-label">Actual Cards Collected by Resource</h3>
        <table className="dynamics-table">
          <thead>
            <tr>
              <th>Player</th>
              {RES_ORDER.map((r) => (
                <th key={r} style={{ textTransform: "capitalize" }}>{r}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {luck.player_luck.map((pl) => (
              <tr key={`res-${pl.color}`}>
                <td style={{ fontWeight: 600, color: PLAYER_TEXT_COLORS[pl.color] }}>
                  {pl.name}
                </td>
                {RES_ORDER.map((r) => (
                  <td
                    key={r}
                    className="mono"
                    title={`Expected ${pl.by_resource_expected[r]?.toFixed(1) ?? "0.0"}`}
                  >
                    {pl.by_resource_actual[r] ?? 0}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export const LuckStatsPanel = React.memo(LuckStatsPanelImpl);
