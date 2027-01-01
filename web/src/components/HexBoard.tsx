import React from "react";
import { PLAYER_HEX_COLORS, PLAYER_STROKE_COLORS, PLAYER_TEXT_COLORS } from "../api";
import type {
  BoardGeometryPayload,
  Color,
  HighlightTarget,
  PlayerSnapshot,
  Resource,
  Terrain,
  TurnSnapshot,
} from "../types";

interface HexBoardProps {
  geometry: BoardGeometryPayload;
  turnSnapshot: TurnSnapshot;
  seatOrder: Color[];
  povColor: Color;
  overlayTargets: HighlightTarget[];
  overlayDeltaLabel?: string;
}

const TERRAIN_FILLS: Record<Terrain, string> = {
  wood: "#3D6B4F",
  brick: "#B85A3A",
  sheep: "#84A955",
  wheat: "#D9A73E",
  ore: "#6E747B",
  desert: "#E2CFA8",
};

const TERRAIN_LABELS: Record<Terrain, string> = {
  wood: "Wood",
  brick: "Brick",
  sheep: "Sheep",
  wheat: "Wheat",
  ore: "Ore",
  desert: "Desert",
};

const RESOURCE_SWATCH: Record<Resource, string> = {
  wood: "#3D6B4F",
  brick: "#B85A3A",
  sheep: "#84A955",
  wheat: "#D9A73E",
  ore: "#6E747B",
};

const PORT_TEXT: Record<string, string> = {
  "3:1": "3:1",
  wood: "2:1 W",
  brick: "2:1 B",
  sheep: "2:1 S",
  wheat: "2:1 Wh",
  ore: "2:1 O",
};

function renderTerrainGlyph(terrain: Terrain, cx: number, cy: number): React.ReactNode {
  const gy = cy - 22;
  if (terrain === "wood") {
    return (
      <g transform={`translate(${cx}, ${gy})`} opacity={0.48}>
        <polygon points="0,-7 -6,3 6,3" fill="#173322" />
        <rect x="-1.5" y="3" width="3" height="3" fill="#173322" />
      </g>
    );
  }
  if (terrain === "brick") {
    return (
      <g transform={`translate(${cx}, ${gy})`} opacity={0.45}>
        <rect x="-7" y="-4" width="6" height="3.5" rx="0.6" fill="#591F0F" />
        <rect x="1" y="-4" width="6" height="3.5" rx="0.6" fill="#591F0F" />
        <rect x="-4" y="1" width="8" height="3.5" rx="0.6" fill="#591F0F" />
      </g>
    );
  }
  if (terrain === "sheep") {
    return (
      <g transform={`translate(${cx}, ${gy})`} opacity={0.5}>
        <circle cx="-3" cy="0" r="3.4" fill="#F4F8EC" />
        <circle cx="2" cy="-1.5" r="3.5" fill="#F4F8EC" />
        <circle cx="4" cy="1.5" r="2.7" fill="#F4F8EC" />
      </g>
    );
  }
  if (terrain === "wheat") {
    return (
      <g transform={`translate(${cx}, ${gy})`} opacity={0.52} stroke="#5F4205" strokeWidth="1.5" strokeLinecap="round">
        <line x1="-3" y1="4" x2="-1" y2="-6" />
        <line x1="2" y1="4" x2="4" y2="-5" />
      </g>
    );
  }
  if (terrain === "ore") {
    return (
      <g transform={`translate(${cx}, ${gy})`} opacity={0.48}>
        <polygon points="-7,4 -2,-5 3,4" fill="#272A2E" />
        <polygon points="-1,4 4,-4 8,4" fill="#3B4046" />
      </g>
    );
  }
  return null;
}

export const HexBoard: React.FC<HexBoardProps> = ({
  geometry,
  turnSnapshot,
  seatOrder,
  povColor,
  overlayTargets,
  overlayDeltaLabel,
}) => {
  const { view_box, hexes, vertices, edges, ports } = geometry;
  const { board_state, players_state, active_player, roll_total, turn, phase } = turnSnapshot;

  const vertexMap = new Map(vertices.map((v) => [v.id, v]));
  const edgeMap = new Map(edges.map((e) => [e.id, e]));
  const hexMap = new Map(hexes.map((h) => [h.id, h]));

  const robberHex = hexMap.get(board_state.robber_hex);
  const activePlayerInfo = players_state[active_player];

  return (
    <section className="panel board-panel" aria-label="Interactive Catan board">
      <div className="board-top-bar">
        <div className="turn-chip">
          <span
            className="color-dot"
            style={{ backgroundColor: PLAYER_HEX_COLORS[active_player] }}
          />
          <span>
            {phase === "setup"
              ? `Opening Draft · Pick #${turn + 1} (${activePlayerInfo?.name ?? active_player})`
              : phase === "game_over"
                ? `Turn ${turn} · Final Board`
                : `Turn ${turn} · ${activePlayerInfo?.name ?? active_player}'s Turn`}
          </span>
          {roll_total !== null && (
            <span className={`roll-pill ${roll_total === 7 ? "seven" : ""}`}>
              Rolled {roll_total}
            </span>
          )}
        </div>
        <span className="board-legend">
          {overlayTargets.length > 0 ? "Previewing engine recommendation" : "Base 4P · Hover alternatives to highlight"}
        </span>
      </div>

      <div className="hex-svg-wrap">
        <svg
          className="hex-svg"
          viewBox={`${view_box[0]} ${view_box[1]} ${view_box[2]} ${view_box[3]}`}
          role="img"
          aria-label={`Catan board at turn ${turn}`}
        >
          {/* Coastal Port Connectors & Badges */}
          {ports.map((port) => {
            const swatch = port.port_type === "3:1" ? "#F7F5F0" : RESOURCE_SWATCH[port.port_type];
            return (
              <g key={`port-${port.id}`}>
                <line
                  x1={port.x}
                  y1={port.y}
                  x2={port.anchor1.x}
                  y2={port.anchor1.y}
                  stroke="#7C98A5"
                  strokeWidth={2}
                  strokeDasharray="3 2"
                />
                <line
                  x1={port.x}
                  y1={port.y}
                  x2={port.anchor2.x}
                  y2={port.anchor2.y}
                  stroke="#7C98A5"
                  strokeWidth={2}
                  strokeDasharray="3 2"
                />
                <circle
                  cx={port.x}
                  cy={port.y}
                  r={17}
                  fill="#FFFDF8"
                  stroke={port.port_type === "3:1" ? "#5A7380" : swatch}
                  strokeWidth={2.2}
                />
                <text x={port.x} y={port.y} className="port-label">
                  {PORT_TEXT[port.port_type] ?? port.port_type}
                </text>
              </g>
            );
          })}

          {/* 19 Terrain Hexes */}
          {hexes.map((h) => {
            const pts = h.corners.map((c) => `${c.x},${c.y}`).join(" ");
            const isRobbed = h.id === board_state.robber_hex;
            const isHot = h.number === 6 || h.number === 8;
            return (
              <g key={`hex-${h.id}`}>
                <polygon
                  points={pts}
                  fill={TERRAIN_FILLS[h.terrain]}
                  className={`hex-poly ${isRobbed ? "robbed" : ""}`}
                >
                  <title>{`Hex ${h.id}: ${TERRAIN_LABELS[h.terrain]}${h.number ? ` (${h.number}, ${h.pips} pips)` : ""}`}</title>
                </polygon>
                {renderTerrainGlyph(h.terrain, h.center.x, h.center.y)}
                {h.number !== null && (
                  <g transform={`translate(${h.center.x}, ${h.center.y + 4})`}>
                    <circle r={17} fill="#FBF8F1" stroke="#6B655C" strokeWidth={1.2} opacity={isRobbed ? 0.85 : 0.98} />
                    <text
                      y={-1.5}
                      textAnchor="middle"
                      dominantBaseline="central"
                      fontFamily="Fraunces, Georgia, serif"
                      fontWeight={700}
                      fontSize={isHot ? 15 : 13.5}
                      fill={isHot ? "#B91C1C" : "#1C1917"}
                    >
                      {h.number}
                    </text>
                    <g transform="translate(0, 9.5)">
                      {Array.from({ length: h.pips }).map((_, idx) => {
                        const spacing = 3.6;
                        const x = (idx - (h.pips - 1) / 2) * spacing;
                        return (
                          <circle
                            key={idx}
                            cx={x}
                            cy={0}
                            r={1.3}
                            fill={isHot ? "#B91C1C" : "#44403C"}
                          />
                        );
                      })}
                    </g>
                  </g>
                )}
              </g>
            );
          })}

          {/* Built Roads */}
          {Object.entries(board_state.roads).map(([eidStr, color]) => {
            const edge = edgeMap.get(Number(eidStr));
            if (!edge) return null;
            return (
              <g key={`road-${eidStr}`}>
                <line
                  x1={edge.x1}
                  y1={edge.y1}
                  x2={edge.x2}
                  y2={edge.y2}
                  stroke={PLAYER_STROKE_COLORS[color]}
                  strokeWidth={9}
                  strokeLinecap="round"
                />
                <line
                  x1={edge.x1}
                  y1={edge.y1}
                  x2={edge.x2}
                  y2={edge.y2}
                  stroke={PLAYER_HEX_COLORS[color]}
                  strokeWidth={5.5}
                  strokeLinecap="round"
                />
              </g>
            );
          })}

          {/* Settlements */}
          {Object.entries(board_state.settlements).map(([vidStr, color]) => {
            const v = vertexMap.get(Number(vidStr));
            if (!v) return null;
            return (
              <g key={`settle-${vidStr}`} transform={`translate(${v.x}, ${v.y})`}>
                <polygon
                  points="-7,6 -7,-2 0,-9 7,-2 7,6"
                  fill={PLAYER_HEX_COLORS[color]}
                  stroke={PLAYER_STROKE_COLORS[color]}
                  strokeWidth={2}
                  strokeLinejoin="round"
                />
                <title>{`${players_state[color]?.name ?? color} settlement (V${vidStr})`}</title>
              </g>
            );
          })}

          {/* Cities */}
          {Object.entries(board_state.cities).map(([vidStr, color]) => {
            const v = vertexMap.get(Number(vidStr));
            if (!v) return null;
            return (
              <g key={`city-${vidStr}`} transform={`translate(${v.x}, ${v.y})`}>
                <polygon
                  points="-10,7 -10,-2 -4,-2 -4,-10 3,-14 10,-10 10,7"
                  fill={PLAYER_HEX_COLORS[color]}
                  stroke={PLAYER_STROKE_COLORS[color]}
                  strokeWidth={2.2}
                  strokeLinejoin="round"
                />
                <title>{`${players_state[color]?.name ?? color} city (V${vidStr})`}</title>
              </g>
            );
          })}

          {/* Robber Pawn */}
          {robberHex && (
            <g transform={`translate(${robberHex.center.x + 22}, ${robberHex.center.y - 10})`}>
              <ellipse cx={0} cy={12} rx={8} ry={3} fill="rgba(28,25,23,0.35)" />
              <path
                d="M-6,11 L-4,-1 L4,-1 L6,11 Z"
                fill="#1C1917"
                stroke="#F7F5F0"
                strokeWidth={1.3}
              />
              <circle cx={0} cy={-5.5} r={5} fill="#1C1917" stroke="#F7F5F0" strokeWidth={1.3} />
              <title>{`Robber on Hex ${robberHex.id}`}</title>
            </g>
          )}

          {/* Actual Turn Highlights (subtle thin rings) */}
          {overlayTargets.length === 0 &&
            turnSnapshot.actual_highlights.map((hl, idx) => {
              if (hl.kind === "vertex" && hl.vertex_id != null) {
                const v = vertexMap.get(hl.vertex_id);
                if (!v) return null;
                return (
                  <circle
                    key={`act-v-${idx}`}
                    cx={v.x}
                    cy={v.y}
                    r={14}
                    fill="none"
                    stroke="#1C1917"
                    strokeWidth={1.8}
                    strokeDasharray="3 2"
                    opacity={0.75}
                  />
                );
              }
              if (hl.kind === "hex" && hl.hex_id != null) {
                const h = hexMap.get(hl.hex_id);
                if (!h) return null;
                const pts = h.corners.map((c) => `${c.x},${c.y}`).join(" ");
                return (
                  <polygon
                    key={`act-h-${idx}`}
                    points={pts}
                    fill="none"
                    stroke="#B91C1C"
                    strokeWidth={3}
                    strokeDasharray="6 4"
                    opacity={0.8}
                  />
                );
              }
              return null;
            })}

          {/* Engine Recommendation Candidate Overlays */}
          {overlayTargets.map((hl, idx) => {
            if (hl.kind === "vertex" && hl.vertex_id != null) {
              const v = vertexMap.get(hl.vertex_id);
              if (!v) return null;
              return (
                <g key={`ov-v-${idx}`}>
                  <circle
                    cx={v.x}
                    cy={v.y}
                    r={16}
                    fill="rgba(21, 128, 61, 0.2)"
                    stroke="#15803D"
                    strokeWidth={3}
                    className="candidate-pulse"
                  />
                  <circle cx={v.x} cy={v.y} r={5} fill="#15803D" stroke="#FFFFFF" strokeWidth={1.5} />
                  {overlayDeltaLabel && (
                    <g transform={`translate(${v.x}, ${v.y - 24})`}>
                      <rect x={-26} y={-9} width={52} height={18} rx={9} fill="#15803D" />
                      <text
                        textAnchor="middle"
                        dominantBaseline="central"
                        fill="#FFFFFF"
                        fontSize={9.5}
                        fontWeight={700}
                        fontFamily="JetBrains Mono, monospace"
                      >
                        {overlayDeltaLabel}
                      </text>
                    </g>
                  )}
                </g>
              );
            }
            if (hl.kind === "edge" && hl.edge_id != null) {
              const e = edgeMap.get(hl.edge_id);
              if (!e) return null;
              const mx = (e.x1 + e.x2) / 2;
              const my = (e.y1 + e.y2) / 2;
              return (
                <g key={`ov-e-${idx}`}>
                  <line
                    x1={e.x1}
                    y1={e.y1}
                    x2={e.x2}
                    y2={e.y2}
                    stroke="#15803D"
                    strokeWidth={11}
                    strokeLinecap="round"
                    opacity={0.35}
                  />
                  <line
                    x1={e.x1}
                    y1={e.y1}
                    x2={e.x2}
                    y2={e.y2}
                    stroke="#15803D"
                    strokeWidth={5}
                    strokeLinecap="round"
                    strokeDasharray="6 4"
                  />
                  {overlayDeltaLabel && idx === 0 && (
                    <g transform={`translate(${mx}, ${my - 14})`}>
                      <rect x={-26} y={-9} width={52} height={18} rx={9} fill="#15803D" />
                      <text
                        textAnchor="middle"
                        dominantBaseline="central"
                        fill="#FFFFFF"
                        fontSize={9.5}
                        fontWeight={700}
                        fontFamily="JetBrains Mono, monospace"
                      >
                        {overlayDeltaLabel}
                      </text>
                    </g>
                  )}
                </g>
              );
            }
            if (hl.kind === "hex" && hl.hex_id != null) {
              const h = hexMap.get(hl.hex_id);
              if (!h) return null;
              const pts = h.corners.map((c) => `${c.x},${c.y}`).join(" ");
              return (
                <g key={`ov-h-${idx}`}>
                  <polygon
                    points={pts}
                    fill="rgba(21, 128, 61, 0.16)"
                    stroke="#15803D"
                    strokeWidth={4}
                    className="candidate-pulse"
                  />
                  {overlayDeltaLabel && (
                    <g transform={`translate(${h.center.x}, ${h.center.y - 28})`}>
                      <rect x={-26} y={-9} width={52} height={18} rx={9} fill="#15803D" />
                      <text
                        textAnchor="middle"
                        dominantBaseline="central"
                        fill="#FFFFFF"
                        fontSize={9.5}
                        fontWeight={700}
                        fontFamily="JetBrains Mono, monospace"
                      >
                        {overlayDeltaLabel}
                      </text>
                    </g>
                  )}
                </g>
              );
            }
            return null;
          })}
        </svg>
      </div>

      {/* Compact 4-Player HUD Strip */}
      <div className="player-hud-grid">
        {seatOrder.map((color) => {
          const ps: PlayerSnapshot | undefined = players_state[color];
          if (!ps) return null;
          const isPov = color === povColor;
          const isActive = color === active_player;
          return (
            <div key={color} className={`hud-player ${isActive ? "active" : ""}`}>
              <div className="hud-head">
                <span className="hud-name" style={{ color: PLAYER_TEXT_COLORS[color] }}>
                  <span className="color-dot" style={{ backgroundColor: PLAYER_HEX_COLORS[color] }} />
                  {ps.name}
                  {isPov ? " (You)" : ""}
                </span>
                <span className="hud-vp">{ps.public_vp} VP</span>
              </div>
              <div className="hud-meta">
                <span>{ps.total_cards} cards{!ps.is_exact_hand ? " (est)" : ""}</span>
                <span>· {ps.knights_played}K</span>
                <span>· R{ps.longest_road_len}</span>
                {ps.has_longest_road && <span className="hud-award">LR</span>}
                {ps.has_largest_army && <span className="hud-award">LA</span>}
              </div>
              <div className="hud-hands">
                {(["wood", "brick", "sheep", "wheat", "ore"] as Resource[]).map((res) => {
                  const val = ps.hand_belief[res] ?? 0;
                  if (val < 0.05) return null;
                  return (
                    <span key={res} className="res-mini" title={`${res}: ${val.toFixed(1)}`}>
                      <span className="res-swatch" style={{ backgroundColor: RESOURCE_SWATCH[res] }} />
                      {Number.isInteger(val) ? val : val.toFixed(1)}
                    </span>
                  );
                })}
                {ps.total_cards === 0 && <span style={{ color: "var(--muted)" }}>empty</span>}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
};
