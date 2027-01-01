import React, { useMemo, useState } from "react";
import { PLAYER_HEX_COLORS, PLAYER_STROKE_COLORS, PLAYER_TEXT_COLORS } from "../api";
import type { Color, PlayerInfo, TurnSnapshot } from "../types";

interface WinProbChartProps {
  timeline: TurnSnapshot[];
  players: PlayerInfo[];
  povColor: Color;
  currentIndex: number;
  isPlaying: boolean;
  onSelectIndex: (index: number) => void;
  onTogglePlay: () => void;
  onJumpKeyMoment: (direction: 1 | -1) => void;
  onShowShortcuts?: () => void;
}

const WIDTH = 680;
const HEIGHT = 164;
const PAD_L = 34;
const PAD_R = 14;
const PAD_T = 14;
const PAD_B = 24;
const PLOT_W = WIDTH - PAD_L - PAD_R;
const PLOT_H = HEIGHT - PAD_T - PAD_B;

function snapshotLabel(snap: TurnSnapshot, nameOf: (c: Color) => string): string {
  if (snap.phase === "setup") return `Draft pick #${snap.turn + 1} · ${nameOf(snap.active_player)}`;
  if (snap.phase === "game_over") return `Turn ${snap.turn} · Final`;
  return `Turn ${snap.turn} · ${nameOf(snap.active_player)}`;
}

const WinProbChartImpl: React.FC<WinProbChartProps> = ({
  timeline,
  players,
  povColor,
  currentIndex,
  isPlaying,
  onSelectIndex,
  onTogglePlay,
  onJumpKeyMoment,
  onShowShortcuts,
}) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const count = Math.max(1, timeline.length - 1);
  const xFor = (idx: number) => PAD_L + (idx / count) * PLOT_W;
  const yFor = (prob: number) => PAD_T + (1 - Math.max(0, Math.min(1, prob))) * PLOT_H;

  const nameOf = useMemo(() => {
    const m = new Map(players.map((p) => [p.color, p.name]));
    return (c: Color) => m.get(c) ?? c;
  }, [players]);

  // Path strings only depend on the timeline; never rebuild them on cursor moves.
  const paths = useMemo(() => {
    const cnt = Math.max(1, timeline.length - 1);
    const x = (idx: number) => PAD_L + (idx / cnt) * PLOT_W;
    const y = (prob: number) => PAD_T + (1 - Math.max(0, Math.min(1, prob))) * PLOT_H;
    return players.map((p) => ({
      color: p.color,
      d: timeline
        .map((snap, idx) => `${idx === 0 ? "M" : "L"}${x(idx).toFixed(1)},${y(snap.win_probs[p.color] ?? 0.25).toFixed(1)}`)
        .join(" "),
    }));
  }, [timeline, players]);

  const lastSetupIdx = useMemo(() => {
    let last = -1;
    timeline.forEach((t, i) => {
      if (t.phase === "setup") last = i;
    });
    return last;
  }, [timeline]);

  const idxFromEvent = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const relX = ((e.clientX - rect.left) / rect.width) * WIDTH;
    const clamped = Math.max(PAD_L, Math.min(WIDTH - PAD_R, relX));
    const idx = Math.round(((clamped - PAD_L) / PLOT_W) * count);
    return Math.max(0, Math.min(timeline.length - 1, idx));
  };

  const cursorX = xFor(currentIndex);
  const hoverSnap = hoverIdx !== null ? timeline[hoverIdx] : null;
  const legendSnap = timeline[currentIndex];
  const hasKeyMoments = useMemo(() => timeline.some((t) => t.key_moment !== null), [timeline]);

  return (
    <section className="panel chart-panel" aria-label="4-player win probability timeline">
      <div className="chart-header">
        <span className="chart-title">4-Player Win Probability</span>
        <div className="chart-legend">
          {players.map((p) => (
            <span key={p.color} className={`chart-legend-item ${p.color === povColor ? "pov" : ""}`}>
              <span className="color-dot" style={{ backgroundColor: PLAYER_HEX_COLORS[p.color] }} />
              {p.name}{" "}
              <span className="mono">{((legendSnap?.win_probs[p.color] ?? 0.25) * 100).toFixed(0)}%</span>
            </span>
          ))}
        </div>
      </div>

      <div className="win-chart-wrap">
        <svg
          className="win-svg"
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          onClick={(e) => onSelectIndex(idxFromEvent(e))}
          onMouseMove={(e) => setHoverIdx(idxFromEvent(e))}
          onMouseLeave={() => setHoverIdx(null)}
          role="img"
          aria-label="Line chart of win probabilities across turns. Click to jump to a turn."
        >
          {/* Opening draft region */}
          {lastSetupIdx > 0 && (
            <g pointerEvents="none">
              <rect
                x={PAD_L}
                y={PAD_T}
                width={Math.max(0, xFor(lastSetupIdx) - PAD_L)}
                height={PLOT_H}
                fill="#F3EFE6"
              />
              <text x={PAD_L + 4} y={PAD_T + 9} fontSize={8.5} fill="#8A8378" fontWeight={600} letterSpacing="0.04em">
                DRAFT
              </text>
            </g>
          )}

          {[0, 0.25, 0.5, 0.75, 1].map((tick) => {
            const y = yFor(tick);
            return (
              <g key={tick} pointerEvents="none">
                <line
                  x1={PAD_L}
                  y1={y}
                  x2={WIDTH - PAD_R}
                  y2={y}
                  stroke={tick === 0.25 ? "#D0C9BC" : "#ECE7DC"}
                  strokeDasharray={tick === 0.25 ? "3 3" : undefined}
                  strokeWidth={1}
                />
                <text
                  x={PAD_L - 6}
                  y={y}
                  textAnchor="end"
                  dominantBaseline="central"
                  fontSize={9.5}
                  fill="#6B655C"
                  fontFamily="JetBrains Mono, monospace"
                >
                  {Math.round(tick * 100)}%
                </text>
              </g>
            );
          })}

          {/* Active Turn Cursor */}
          <line
            x1={cursorX}
            y1={PAD_T}
            x2={cursorX}
            y2={HEIGHT - PAD_B}
            stroke="#1C1917"
            strokeWidth={1.5}
            strokeDasharray="3 2"
            opacity={0.7}
            pointerEvents="none"
          />

          {/* 4 Player Lines — POV drawn last and heavier so your line is always readable */}
          {[...paths]
            .sort((a, b) => (a.color === povColor ? 1 : 0) - (b.color === povColor ? 1 : 0))
            .map(({ color, d }) => {
              const isPov = color === povColor;
              const strokeCol = color === "white" ? PLAYER_STROKE_COLORS.white : PLAYER_HEX_COLORS[color];
              return (
                <path
                  key={color}
                  d={d}
                  fill="none"
                  stroke={strokeCol}
                  strokeWidth={isPov ? 2.8 : color === "white" ? 1.6 : 1.8}
                  strokeLinejoin="round"
                  strokeLinecap="round"
                  opacity={isPov ? 1 : 0.62}
                  pointerEvents="none"
                />
              );
            })}

          {/* Hover guide + per-player dots */}
          {hoverSnap && hoverIdx !== null && (
            <g pointerEvents="none">
              <line
                x1={xFor(hoverIdx)}
                y1={PAD_T}
                x2={xFor(hoverIdx)}
                y2={HEIGHT - PAD_B}
                stroke="#6B655C"
                strokeWidth={1}
                opacity={0.55}
              />
              {players.map((p) => (
                <circle
                  key={p.color}
                  cx={xFor(hoverIdx)}
                  cy={yFor(hoverSnap.win_probs[p.color] ?? 0.25)}
                  r={p.color === povColor ? 3.6 : 2.8}
                  fill={PLAYER_HEX_COLORS[p.color]}
                  stroke={p.color === "white" ? PLAYER_STROKE_COLORS.white : "#FFFFFF"}
                  strokeWidth={1.2}
                />
              ))}
            </g>
          )}

          {/* Key Moment Markers */}
          {timeline.map((snap, idx) => {
            if (!snap.key_moment) return null;
            const isSocial = snap.key_moment.category === "social" || snap.key_moment.category === "robber";
            const markerColor =
              snap.key_moment.severity === "blunder" || snap.key_moment.severity === "mistake"
                ? "#B91C1C"
                : snap.key_moment.severity === "brilliant" || snap.key_moment.severity === "good"
                  ? "#15803D"
                  : "#A16207";
            const cx = xFor(idx);
            const cy = HEIGHT - PAD_B + 11;
            return (
              <g
                key={`km-${snap.turn}-${idx}`}
                onClick={(e) => {
                  e.stopPropagation();
                  onSelectIndex(idx);
                }}
                style={{ cursor: "pointer" }}
              >
                {isSocial ? (
                  <rect
                    x={cx - 4}
                    y={cy - 4}
                    width={8}
                    height={8}
                    transform={`rotate(45 ${cx} ${cy})`}
                    fill={markerColor}
                    stroke="#FFFFFF"
                    strokeWidth={1}
                  />
                ) : (
                  <circle cx={cx} cy={cy} r={3.8} fill={markerColor} stroke="#FFFFFF" strokeWidth={1} />
                )}
              </g>
            );
          })}
        </svg>

        {hoverSnap && hoverIdx !== null && (
          <div
            className="win-chart-tooltip"
            style={{ left: `${Math.max(14, Math.min(86, (xFor(hoverIdx) / WIDTH) * 100))}%` }}
            role="tooltip"
          >
            <div className="wct-title">{snapshotLabel(hoverSnap, nameOf)}</div>
            {hoverSnap.key_moment && <div className="wct-moment">{hoverSnap.key_moment.headline}</div>}
            <div className="wct-rows">
              {[...players]
                .sort((a, b) => (hoverSnap.win_probs[b.color] ?? 0) - (hoverSnap.win_probs[a.color] ?? 0))
                .map((p) => (
                  <div key={p.color} className="wct-row">
                    <span className="color-dot" style={{ backgroundColor: PLAYER_HEX_COLORS[p.color] }} />
                    <span className="wct-name" style={{ color: PLAYER_TEXT_COLORS[p.color] }}>
                      {p.name}
                      {p.color === povColor ? " (You)" : ""}
                    </span>
                    <span className="mono">{((hoverSnap.win_probs[p.color] ?? 0.25) * 100).toFixed(0)}%</span>
                  </div>
                ))}
            </div>
          </div>
        )}
      </div>

      <div className="playback-bar">
        <div className="playback-group">
          <button
            id="btn-first-turn"
            type="button"
            className="btn btn-secondary btn-sm btn-icon"
            onClick={() => onSelectIndex(0)}
            disabled={currentIndex === 0}
            title="First turn (Home)"
            aria-label="First turn"
          >
            ⏮
          </button>
          <button
            id="btn-prev-turn"
            type="button"
            className="btn btn-secondary btn-sm btn-icon"
            onClick={() => onSelectIndex(Math.max(0, currentIndex - 1))}
            disabled={currentIndex === 0}
            title="Previous turn (←)"
            aria-label="Previous turn"
          >
            ‹
          </button>
          <button
            id="btn-play-pause"
            type="button"
            className="btn btn-primary btn-sm btn-play"
            onClick={onTogglePlay}
            title="Play / pause (Space)"
          >
            {isPlaying ? "Pause" : "Play"}
          </button>
          <button
            id="btn-next-turn"
            type="button"
            className="btn btn-secondary btn-sm btn-icon"
            onClick={() => onSelectIndex(Math.min(timeline.length - 1, currentIndex + 1))}
            disabled={currentIndex >= timeline.length - 1}
            title="Next turn (→)"
            aria-label="Next turn"
          >
            ›
          </button>
        </div>

        <input
          id="turn-scrubber"
          type="range"
          min={0}
          max={Math.max(0, timeline.length - 1)}
          value={currentIndex}
          onChange={(e) => onSelectIndex(Number(e.target.value))}
          className="scrubber-input"
          aria-label="Scrub match turn"
        />
        <span className="scrubber-count mono" aria-live="polite">
          {currentIndex + 1}/{timeline.length}
        </span>

        <div className="playback-group">
          <button
            id="btn-opening-draft"
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => onSelectIndex(currentIndex === 0 && lastSetupIdx > 0 ? lastSetupIdx : 0)}
            title="Jump to the opening draft"
          >
            Draft
          </button>
          <div className="seg-control" role="group" aria-label="Key moments">
            <button
              id="btn-prev-key-moment"
              type="button"
              className="seg-btn"
              onClick={() => onJumpKeyMoment(-1)}
              disabled={!hasKeyMoments}
              title="Previous key moment (P)"
              aria-label="Previous key moment"
            >
              ‹
            </button>
            <span className="seg-label">Key moment</span>
            <button
              id="btn-next-key-moment"
              type="button"
              className="seg-btn"
              onClick={() => onJumpKeyMoment(1)}
              disabled={!hasKeyMoments}
              title="Next key moment (N)"
              aria-label="Next key moment"
            >
              ›
            </button>
          </div>
          {onShowShortcuts && (
            <button
              id="btn-shortcuts"
              type="button"
              className="btn btn-secondary btn-sm btn-icon"
              onClick={onShowShortcuts}
              title="Keyboard shortcuts (?)"
              aria-label="Keyboard shortcuts"
            >
              ?
            </button>
          )}
        </div>
      </div>
    </section>
  );
};

export const WinProbChart = React.memo(WinProbChartImpl);
