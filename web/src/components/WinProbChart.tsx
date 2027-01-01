import React from "react";
import { PLAYER_HEX_COLORS, PLAYER_STROKE_COLORS } from "../api";
import type { Color, PlayerInfo, TurnSnapshot } from "../types";

interface WinProbChartProps {
  timeline: TurnSnapshot[];
  players: PlayerInfo[];
  currentIndex: number;
  isPlaying: boolean;
  onSelectIndex: (index: number) => void;
  onTogglePlay: () => void;
  onJumpKeyMoment: () => void;
}

export const WinProbChart: React.FC<WinProbChartProps> = ({
  timeline,
  players,
  currentIndex,
  isPlaying,
  onSelectIndex,
  onTogglePlay,
  onJumpKeyMoment,
}) => {
  const width = 680;
  const height = 164;
  const padL = 34;
  const padR = 14;
  const padT = 14;
  const padB = 24;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const count = Math.max(1, timeline.length - 1);
  const xFor = (idx: number) => padL + (idx / count) * plotW;
  const yFor = (prob: number) => padT + (1 - Math.max(0, Math.min(1, prob))) * plotH;

  const handleSvgClick = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const relX = ((e.clientX - rect.left) / rect.width) * width;
    const clamped = Math.max(padL, Math.min(width - padR, relX));
    const idx = Math.round(((clamped - padL) / plotW) * count);
    onSelectIndex(Math.max(0, Math.min(timeline.length - 1, idx)));
  };

  const cursorX = xFor(currentIndex);

  return (
    <section className="panel chart-panel" aria-label="4-player win probability timeline">
      <div className="chart-header">
        <span className="chart-title">4-Player Win Probability</span>
        <div className="chart-legend">
          {players.map((p) => (
            <span key={p.color} className="chart-legend-item">
              <span
                className="color-dot"
                style={{ backgroundColor: PLAYER_HEX_COLORS[p.color] }}
              />
              {p.name}{" "}
              <span className="mono">
                {((timeline[currentIndex]?.win_probs[p.color] ?? 0.25) * 100).toFixed(0)}%
              </span>
            </span>
          ))}
        </div>
      </div>

      <svg
        className="win-svg"
        viewBox={`0 0 ${width} ${height}`}
        onClick={handleSvgClick}
        role="img"
        aria-label="Line chart of win probabilities across turns"
      >
        {[0, 0.25, 0.5, 0.75, 1].map((tick) => {
          const y = yFor(tick);
          return (
            <g key={tick}>
              <line
                x1={padL}
                y1={y}
                x2={width - padR}
                y2={y}
                stroke={tick === 0.25 ? "#D0C9BC" : "#ECE7DC"}
                strokeDasharray={tick === 0.25 ? "3 3" : undefined}
                strokeWidth={1}
              />
              <text
                x={padL - 6}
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
          y1={padT}
          x2={cursorX}
          y2={height - padB}
          stroke="#1C1917"
          strokeWidth={1.5}
          strokeDasharray="3 2"
          opacity={0.7}
        />

        {/* 4 Player Lines */}
        {players.map((p) => {
          const color: Color = p.color;
          const d = timeline
            .map((snap, idx) => `${idx === 0 ? "M" : "L"}${xFor(idx).toFixed(1)},${yFor(snap.win_probs[color] ?? 0.25).toFixed(1)}`)
            .join(" ");
          const strokeCol = color === "white" ? PLAYER_STROKE_COLORS.white : PLAYER_HEX_COLORS[color];
          return (
            <path
              key={color}
              d={d}
              fill="none"
              stroke={strokeCol}
              strokeWidth={color === "white" ? 1.8 : 2.1}
              strokeLinejoin="round"
              strokeLinecap="round"
              opacity={0.92}
            />
          );
        })}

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
          const cy = height - padB + 11;
          return (
            <g
              key={`km-${snap.turn}`}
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
              <title>{`Turn ${snap.turn}: ${snap.key_moment.headline}`}</title>
            </g>
          );
        })}
      </svg>

      <div className="playback-bar">
        <div className="playback-group">
          <button
            id="btn-first-turn"
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => onSelectIndex(0)}
            disabled={currentIndex === 0}
          >
            First
          </button>
          <button
            id="btn-prev-turn"
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => onSelectIndex(Math.max(0, currentIndex - 1))}
            disabled={currentIndex === 0}
          >
            Prev
          </button>
          <button
            id="btn-play-pause"
            type="button"
            className="btn btn-primary btn-sm"
            onClick={onTogglePlay}
          >
            {isPlaying ? "Pause" : "Play"}
          </button>
          <button
            id="btn-next-turn"
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => onSelectIndex(Math.min(timeline.length - 1, currentIndex + 1))}
            disabled={currentIndex >= timeline.length - 1}
          >
            Next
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

        <div className="playback-group">
          <button
            id="btn-opening-draft"
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => {
              let lastSetupIdx = 0;
              for (let i = 0; i < timeline.length; i += 1) {
                if (timeline[i].phase === "setup") {
                  lastSetupIdx = i;
                }
              }
              onSelectIndex(currentIndex === 0 && lastSetupIdx > 0 ? lastSetupIdx : 0);
            }}
          >
            Draft
          </button>
          <button
            id="btn-next-key-moment"
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={onJumpKeyMoment}
          >
            Next Key Moment
          </button>
        </div>
      </div>
    </section>
  );
};
