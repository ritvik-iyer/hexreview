import React, { useEffect, useMemo, useState } from "react";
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
import { type BoardLookup, PORT_LABELS, TERRAIN_LABELS, sameTarget } from "../utils/boardRefs";

interface HexBoardProps {
  geometry: BoardGeometryPayload;
  lookup: BoardLookup;
  turnSnapshot: TurnSnapshot;
  seatOrder: Color[];
  povColor: Color;
  overlayTargets: HighlightTarget[];
  overlayDeltaLabel?: string;
  inspectTarget?: HighlightTarget | null;
  pinnedTarget?: HighlightTarget | null;
  onPinTarget?: (target: HighlightTarget | null) => void;
  onClearOverlay?: () => void;
  /** Compact turn stepper rendered in the board header so navigation never needs scrolling. */
  headerNav?: React.ReactNode;
}

const IDS_STORAGE_KEY = "catanreview.board.showIds";

const TERRAIN_FILLS: Record<Terrain, string> = {
  wood: "#3D6B4F",
  brick: "#B85A3A",
  sheep: "#84A955",
  wheat: "#D9A73E",
  ore: "#6E747B",
  desert: "#E2CFA8",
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
      <g transform={`translate(${cx}, ${gy})`} opacity={0.48} pointerEvents="none">
        <polygon points="0,-7 -6,3 6,3" fill="#173322" />
        <rect x="-1.5" y="3" width="3" height="3" fill="#173322" />
      </g>
    );
  }
  if (terrain === "brick") {
    return (
      <g transform={`translate(${cx}, ${gy})`} opacity={0.45} pointerEvents="none">
        <rect x="-7" y="-4" width="6" height="3.5" rx="0.6" fill="#591F0F" />
        <rect x="1" y="-4" width="6" height="3.5" rx="0.6" fill="#591F0F" />
        <rect x="-4" y="1" width="8" height="3.5" rx="0.6" fill="#591F0F" />
      </g>
    );
  }
  if (terrain === "sheep") {
    return (
      <g transform={`translate(${cx}, ${gy})`} opacity={0.5} pointerEvents="none">
        <circle cx="-3" cy="0" r="3.4" fill="#F4F8EC" />
        <circle cx="2" cy="-1.5" r="3.5" fill="#F4F8EC" />
        <circle cx="4" cy="1.5" r="2.7" fill="#F4F8EC" />
      </g>
    );
  }
  if (terrain === "wheat") {
    return (
      <g transform={`translate(${cx}, ${gy})`} opacity={0.52} stroke="#5F4205" strokeWidth="1.5" strokeLinecap="round" pointerEvents="none">
        <line x1="-3" y1="4" x2="-1" y2="-6" />
        <line x1="2" y1="4" x2="4" y2="-5" />
      </g>
    );
  }
  if (terrain === "ore") {
    return (
      <g transform={`translate(${cx}, ${gy})`} opacity={0.48} pointerEvents="none">
        <polygon points="-7,4 -2,-5 3,4" fill="#272A2E" />
        <polygon points="-1,4 4,-4 8,4" fill="#3B4046" />
      </g>
    );
  }
  return null;
}

export const HexBoard: React.FC<HexBoardProps> = ({
  geometry,
  lookup,
  turnSnapshot,
  seatOrder,
  povColor,
  overlayTargets,
  overlayDeltaLabel,
  inspectTarget,
  pinnedTarget,
  onPinTarget,
  onClearOverlay,
  headerNav,
}) => {
  const { view_box, hexes, vertices, edges, ports } = geometry;
  const { board_state, players_state, active_player, roll_total, turn, phase } = turnSnapshot;
  const [hoveredTarget, setHoveredTarget] = useState<HighlightTarget | null>(null);
  const [showIds, setShowIds] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(IDS_STORAGE_KEY) === "true";
    } catch {
      return false;
    }
  });

  const toggleIds = () => {
    setShowIds((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(IDS_STORAGE_KEY, String(next));
      } catch {
        // ignore storage errors
      }
      return next;
    });
  };

  // "I" toggles the ID overlay (ignored while typing)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const el = e.target as HTMLElement | null;
      const tag = el?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el?.isContentEditable) return;
      if (e.key === "i" || e.key === "I") {
        e.preventDefault();
        toggleIds();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const portByEdge = useMemo(
    () => new Map(ports.map((p) => [p.edge_id, p])),
    [ports]
  );

  const robberHex = lookup.hexMap.get(board_state.robber_hex);
  const activePlayerInfo = players_state[active_player];

  const activeInspect = inspectTarget ?? hoveredTarget ?? pinnedTarget ?? null;

  const togglePin = (target: HighlightTarget) => {
    if (!onPinTarget) return;
    onPinTarget(sameTarget(pinnedTarget, target) ? null : target);
  };

  // Compute floating tooltip position and rich content for activeInspect
  const tooltipData = useMemo(() => {
    if (!activeInspect) return null;
    const [vbX, vbY, vbW, vbH] = view_box;
    let x = vbX + vbW / 2;
    let y = vbY + vbH / 2;

    if (activeInspect.kind === "vertex" && activeInspect.vertex_id != null) {
      const v = lookup.vertexMap.get(activeInspect.vertex_id);
      if (!v) return null;
      x = v.x;
      y = v.y;
    } else if (activeInspect.kind === "edge" && activeInspect.edge_id != null) {
      const e = lookup.edgeMap.get(activeInspect.edge_id);
      if (!e) return null;
      x = (e.x1 + e.x2) / 2;
      y = (e.y1 + e.y2) / 2;
    } else if (activeInspect.kind === "hex" && activeInspect.hex_id != null) {
      const h = lookup.hexMap.get(activeInspect.hex_id);
      if (!h) return null;
      x = h.center.x;
      y = h.center.y;
    } else {
      return null;
    }

    const rawLeft = ((x - vbX) / vbW) * 100;
    const rawTop = ((y - vbY) / vbH) * 100;
    const leftPct = Math.max(16, Math.min(84, rawLeft));
    const placeBelow = rawTop < 25;
    return { target: activeInspect, leftPct, topPct: rawTop, placeBelow };
  }, [activeInspect, lookup, view_box]);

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
                : `Turn ${turn} · ${activePlayerInfo?.name ?? active_player}${active_player === povColor ? " (You)" : "'s Turn"}`}
          </span>
          {roll_total !== null && (
            <span className={`roll-pill ${roll_total === 7 ? "seven" : ""}`}>
              Rolled {roll_total}
            </span>
          )}
        </div>

        <div className="board-controls">
          {headerNav}
          {pinnedTarget && (
            <button
              type="button"
              className="board-pin-chip inspect"
              onClick={() => onPinTarget?.(null)}
              title="Clear pinned highlight"
            >
              {pinnedTarget.label} ×
            </button>
          )}
          {overlayTargets.length > 0 && (
            <button
              type="button"
              className="board-pin-chip preview"
              onClick={() => onClearOverlay?.()}
              title="Clear engine preview"
            >
              Preview ×
            </button>
          )}
          <button
            id="board-toggle-ids"
            type="button"
            className={`board-id-toggle ${showIds ? "active" : ""}`}
            aria-pressed={showIds}
            onClick={toggleIds}
            title="Show vertex (V#) and hex (H#) IDs across the board"
          >
            IDs
          </button>
        </div>
      </div>

      <div className="hex-svg-wrap" onMouseLeave={() => setHoveredTarget(null)}>
        <svg
          className="hex-svg"
          viewBox={`${view_box[0]} ${view_box[1]} ${view_box[2]} ${view_box[3]}`}
          role="img"
          aria-label={`Catan board at turn ${turn}`}
          onClick={() => {
            onPinTarget?.(null);
            onClearOverlay?.();
          }}
        >
          {/* 1. Terrain Hexes (lowest hit layer) */}
          {hexes.map((h) => {
            const pts = h.corners.map((c) => `${c.x},${c.y}`).join(" ");
            const isRobbed = h.id === board_state.robber_hex;
            const isHot = h.number === 6 || h.number === 8;
            const target: HighlightTarget = { kind: "hex", hex_id: h.id, label: `H${h.id}` };
            const isActive = sameTarget(activeInspect, target);
            return (
              <g
                key={`hex-${h.id}`}
                className={`hex-group interactive ${isActive ? "is-inspected" : ""}`}
                onMouseEnter={() => setHoveredTarget(target)}
                onMouseLeave={() => setHoveredTarget((cur) => (sameTarget(cur, target) ? null : cur))}
                onClick={(e) => {
                  e.stopPropagation();
                  togglePin(target);
                }}
              >
                <polygon
                  points={pts}
                  fill={TERRAIN_FILLS[h.terrain]}
                  className={`hex-poly ${isRobbed ? "robbed" : ""} ${isActive ? "inspected" : ""}`}
                />
                {renderTerrainGlyph(h.terrain, h.center.x, h.center.y)}
                {h.number !== null && (
                  <g transform={`translate(${h.center.x}, ${h.center.y + 4})`} pointerEvents="none">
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

          {/* 2. Coastal Port Connectors & Badges */}
          {ports.map((port) => {
            const swatch = port.port_type === "3:1" ? "#F7F5F0" : RESOURCE_SWATCH[port.port_type];
            const target: HighlightTarget = { kind: "edge", edge_id: port.edge_id, label: `E${port.edge_id}` };
            const isActive = sameTarget(activeInspect, target);
            return (
              <g
                key={`port-${port.id}`}
                className="port-group interactive"
                onMouseEnter={() => setHoveredTarget(target)}
                onMouseLeave={() => setHoveredTarget((cur) => (sameTarget(cur, target) ? null : cur))}
                onClick={(e) => {
                  e.stopPropagation();
                  togglePin(target);
                }}
              >
                <line
                  x1={port.x}
                  y1={port.y}
                  x2={port.anchor1.x}
                  y2={port.anchor1.y}
                  stroke={isActive ? "#2563EB" : "#7C98A5"}
                  strokeWidth={isActive ? 2.6 : 2}
                  strokeDasharray="3 2"
                />
                <line
                  x1={port.x}
                  y1={port.y}
                  x2={port.anchor2.x}
                  y2={port.anchor2.y}
                  stroke={isActive ? "#2563EB" : "#7C98A5"}
                  strokeWidth={isActive ? 2.6 : 2}
                  strokeDasharray="3 2"
                />
                <circle
                  cx={port.x}
                  cy={port.y}
                  r={17}
                  fill="#FFFDF8"
                  stroke={isActive ? "#2563EB" : port.port_type === "3:1" ? "#5A7380" : swatch}
                  strokeWidth={isActive ? 2.8 : 2.2}
                />
                <text x={port.x} y={port.y} className="port-label" pointerEvents="none">
                  {PORT_TEXT[port.port_type] ?? port.port_type}
                </text>
              </g>
            );
          })}

          {/* 3. Built Roads (visual only) */}
          {Object.entries(board_state.roads).map(([eidStr, color]) => {
            const edge = lookup.edgeMap.get(Number(eidStr));
            if (!edge) return null;
            return (
              <g key={`road-${eidStr}`} pointerEvents="none">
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

          {/* 4. Settlements (visual only) */}
          {Object.entries(board_state.settlements).map(([vidStr, color]) => {
            const v = lookup.vertexMap.get(Number(vidStr));
            if (!v) return null;
            return (
              <g key={`settle-${vidStr}`} transform={`translate(${v.x}, ${v.y})`} pointerEvents="none">
                <polygon
                  points="-7,6 -7,-2 0,-9 7,-2 7,6"
                  fill={PLAYER_HEX_COLORS[color]}
                  stroke={PLAYER_STROKE_COLORS[color]}
                  strokeWidth={2}
                  strokeLinejoin="round"
                />
              </g>
            );
          })}

          {/* 5. Cities (visual only) */}
          {Object.entries(board_state.cities).map(([vidStr, color]) => {
            const v = lookup.vertexMap.get(Number(vidStr));
            if (!v) return null;
            return (
              <g key={`city-${vidStr}`} transform={`translate(${v.x}, ${v.y})`} pointerEvents="none">
                <polygon
                  points="-10,7 -10,-2 -4,-2 -4,-10 3,-14 10,-10 10,7"
                  fill={PLAYER_HEX_COLORS[color]}
                  stroke={PLAYER_STROKE_COLORS[color]}
                  strokeWidth={2.2}
                  strokeLinejoin="round"
                />
              </g>
            );
          })}

          {/* 6. Robber Pawn (visual only) */}
          {robberHex && (
            <g transform={`translate(${robberHex.center.x + 22}, ${robberHex.center.y - 10})`} pointerEvents="none">
              <ellipse cx={0} cy={12} rx={8} ry={3} fill="rgba(28,25,23,0.35)" />
              <path
                d="M-6,11 L-4,-1 L4,-1 L6,11 Z"
                fill="#1C1917"
                stroke="#F7F5F0"
                strokeWidth={1.3}
              />
              <circle cx={0} cy={-5.5} r={5} fill="#1C1917" stroke="#F7F5F0" strokeWidth={1.3} />
            </g>
          )}

          {/* 7. Interactive Hit Layer: All 72 Edges */}
          {edges.map((e) => {
            const target: HighlightTarget = { kind: "edge", edge_id: e.id, label: `E${e.id}` };
            return (
              <line
                key={`hit-e-${e.id}`}
                x1={e.x1}
                y1={e.y1}
                x2={e.x2}
                y2={e.y2}
                className="board-hit-edge"
                onMouseEnter={() => setHoveredTarget(target)}
                onMouseLeave={() => setHoveredTarget((cur) => (sameTarget(cur, target) ? null : cur))}
                onClick={(ev) => {
                  ev.stopPropagation();
                  togglePin(target);
                }}
              />
            );
          })}

          {/* 8. Interactive Hit Layer: All 54 Vertices (above edges so vertices win cursor priority) */}
          {vertices.map((v) => {
            const target: HighlightTarget = { kind: "vertex", vertex_id: v.id, label: `V${v.id}` };
            return (
              <circle
                key={`hit-v-${v.id}`}
                cx={v.x}
                cy={v.y}
                r={11}
                className="board-hit-vertex"
                onMouseEnter={() => setHoveredTarget(target)}
                onMouseLeave={() => setHoveredTarget((cur) => (sameTarget(cur, target) ? null : cur))}
                onClick={(ev) => {
                  ev.stopPropagation();
                  togglePin(target);
                }}
              />
            );
          })}

          {/* 9. Optional IDs Overlay (non-blocking) */}
          {showIds && (
            <g pointerEvents="none">
              {hexes.map((h) => (
                <g key={`lbl-h-${h.id}`} transform={`translate(${h.center.x}, ${h.center.y - 34})`}>
                  <rect x={-12} y={-7} width={24} height={14} rx={4} fill="rgba(28,25,23,0.72)" />
                  <text
                    textAnchor="middle"
                    dominantBaseline="central"
                    fill="#FFFFFF"
                    fontSize={7.8}
                    fontWeight={700}
                    fontFamily="JetBrains Mono, monospace"
                  >
                    H{h.id}
                  </text>
                </g>
              ))}
              {vertices.map((v) => (
                <g key={`lbl-v-${v.id}`} transform={`translate(${v.x}, ${v.y})`}>
                  <rect x={-10} y={-6} width={20} height={12} rx={3} fill="rgba(255,255,255,0.9)" stroke="#475569" strokeWidth={0.7} />
                  <text
                    textAnchor="middle"
                    dominantBaseline="central"
                    fill="#1C1917"
                    fontSize={6.8}
                    fontWeight={700}
                    fontFamily="JetBrains Mono, monospace"
                  >
                    V{v.id}
                  </text>
                </g>
              ))}
            </g>
          )}

          {/* 10. Actual Turn Highlights (subtle thin rings when no engine preview active) */}
          {overlayTargets.length === 0 &&
            turnSnapshot.actual_highlights.map((hl, idx) => {
              if (hl.kind === "vertex" && hl.vertex_id != null) {
                const v = lookup.vertexMap.get(hl.vertex_id);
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
                    pointerEvents="none"
                  />
                );
              }
              if (hl.kind === "hex" && hl.hex_id != null) {
                const h = lookup.hexMap.get(hl.hex_id);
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
                    pointerEvents="none"
                  />
                );
              }
              return null;
            })}

          {/* 11. Engine Recommendation Candidate Overlays (green #15803D) */}
          {(() => {
            if (overlayTargets.length === 0) return null;

            const hexTargets = overlayTargets.filter((t) => t.kind === "hex" && t.hex_id != null);
            const edgeTargets = overlayTargets.filter((t) => t.kind === "edge" && t.edge_id != null);
            const vertexTargets = overlayTargets.filter((t) => t.kind === "vertex" && t.vertex_id != null);

            let labelPos: { x: number; y: number } | null = null;
            if (overlayDeltaLabel) {
              const firstV = vertexTargets[0];
              const firstH = hexTargets[0];
              const firstE = edgeTargets[0];
              if (firstV && firstV.vertex_id != null) {
                const v = lookup.vertexMap.get(firstV.vertex_id);
                if (v) {
                  // Offset below if an attached preview road points upward so neither covers the other.
                  const hasEdgeAbove = edgeTargets.some((et) => {
                    if (et.edge_id == null) return false;
                    const e = lookup.edgeMap.get(et.edge_id);
                    if (!e) return false;
                    if (e.v1 === v.id) return e.y2 < v.y - 4;
                    if (e.v2 === v.id) return e.y1 < v.y - 4;
                    return false;
                  });
                  labelPos = { x: v.x, y: hasEdgeAbove ? v.y + 24 : v.y - 24 };
                }
              } else if (firstH && firstH.hex_id != null) {
                const h = lookup.hexMap.get(firstH.hex_id);
                if (h) labelPos = { x: h.center.x, y: h.center.y - 28 };
              } else if (firstE && firstE.edge_id != null) {
                const e = lookup.edgeMap.get(firstE.edge_id);
                if (e) labelPos = { x: (e.x1 + e.x2) / 2, y: (e.y1 + e.y2) / 2 - 14 };
              }
            }

            return (
              <g pointerEvents="none">
                {/* Pass 1: hexes -> edges -> vertices */}
                {hexTargets.map((hl, idx) => {
                  const h = lookup.hexMap.get(hl.hex_id!);
                  if (!h) return null;
                  const pts = h.corners.map((c) => `${c.x},${c.y}`).join(" ");
                  return (
                    <polygon
                      key={`ov-h-${idx}`}
                      points={pts}
                      fill="rgba(21, 128, 61, 0.16)"
                      stroke="#15803D"
                      strokeWidth={4}
                      className="candidate-pulse"
                    />
                  );
                })}
                {edgeTargets.map((hl, idx) => {
                  const e = lookup.edgeMap.get(hl.edge_id!);
                  if (!e) return null;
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
                    </g>
                  );
                })}
                {vertexTargets.map((hl, idx) => {
                  const v = lookup.vertexMap.get(hl.vertex_id!);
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
                    </g>
                  );
                })}

                {/* Pass 2: delta label pill always on top */}
                {overlayDeltaLabel && labelPos && (
                  <g transform={`translate(${labelPos.x}, ${labelPos.y})`}>
                    <rect
                      x={-28}
                      y={-9}
                      width={56}
                      height={18}
                      rx={9}
                      fill="#15803D"
                      stroke="#FFFFFF"
                      strokeWidth={1.2}
                    />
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
          })()}

          {/* 12. Active Inspection Spotlight (cobalt #2563EB, distinct from green engine previews) */}
          {activeInspect && activeInspect.kind === "vertex" && activeInspect.vertex_id != null && (() => {
            const v = lookup.vertexMap.get(activeInspect.vertex_id);
            if (!v) return null;
            return (
              <g pointerEvents="none" className="inspect-spotlight">
                <circle cx={v.x} cy={v.y} r={14} fill="rgba(37, 99, 235, 0.22)" stroke="#2563EB" strokeWidth={2.8} />
                <circle cx={v.x} cy={v.y} r={3.6} fill="#2563EB" stroke="#FFFFFF" strokeWidth={1.3} />
                <g transform={`translate(${v.x}, ${v.y + 22})`}>
                  <rect x={-16} y={-8} width={32} height={16} rx={8} fill="#1D4ED8" />
                  <text
                    textAnchor="middle"
                    dominantBaseline="central"
                    fill="#FFFFFF"
                    fontSize={8.5}
                    fontWeight={700}
                    fontFamily="JetBrains Mono, monospace"
                  >
                    V{v.id}
                  </text>
                </g>
              </g>
            );
          })()}

          {activeInspect && activeInspect.kind === "edge" && activeInspect.edge_id != null && (() => {
            const e = lookup.edgeMap.get(activeInspect.edge_id);
            if (!e) return null;
            const mx = (e.x1 + e.x2) / 2;
            const my = (e.y1 + e.y2) / 2;
            return (
              <g pointerEvents="none" className="inspect-spotlight">
                <line x1={e.x1} y1={e.y1} x2={e.x2} y2={e.y2} stroke="#2563EB" strokeWidth={11} strokeLinecap="round" opacity={0.3} />
                <line x1={e.x1} y1={e.y1} x2={e.x2} y2={e.y2} stroke="#1D4ED8" strokeWidth={4} strokeLinecap="round" />
                <g transform={`translate(${mx}, ${my + 16})`}>
                  <rect x={-16} y={-8} width={32} height={16} rx={8} fill="#1D4ED8" />
                  <text
                    textAnchor="middle"
                    dominantBaseline="central"
                    fill="#FFFFFF"
                    fontSize={8.5}
                    fontWeight={700}
                    fontFamily="JetBrains Mono, monospace"
                  >
                    E{e.id}
                  </text>
                </g>
              </g>
            );
          })()}

          {activeInspect && activeInspect.kind === "hex" && activeInspect.hex_id != null && (() => {
            const h = lookup.hexMap.get(activeInspect.hex_id);
            if (!h) return null;
            const pts = h.corners.map((c) => `${c.x},${c.y}`).join(" ");
            return (
              <g pointerEvents="none" className="inspect-spotlight">
                <polygon points={pts} fill="rgba(37, 99, 235, 0.14)" stroke="#2563EB" strokeWidth={3.5} />
              </g>
            );
          })()}
        </svg>

        {/* Rich Floating Inspection Tooltip */}
        {tooltipData && (() => {
          const { target, leftPct, topPct, placeBelow } = tooltipData;
          const style: React.CSSProperties = {
            left: `${leftPct}%`,
            top: placeBelow ? `${Math.min(78, topPct + 7)}%` : `${Math.max(4, topPct - 7)}%`,
            transform: placeBelow ? "translate(-50%, 0)" : "translate(-50%, -100%)",
          };

          if (target.kind === "vertex" && target.vertex_id != null) {
            const vid = target.vertex_id;
            const status = lookup.vertexStatus(vid, board_state, players_state);
            const portsHere = lookup.portsByVertex.get(vid) ?? [];
            const pips = lookup.vertexPips(vid);
            return (
              <div className="board-tooltip" style={style} role="tooltip">
                <div className="board-tooltip-head">
                  <span className="board-tooltip-id vertex">V{vid}</span>
                  <span className="board-tooltip-title">{lookup.vertexCombo(vid)}</span>
                </div>
                <div className="board-tooltip-meta">
                  <span>{pips} pips ({((pips / 36) * 100).toFixed(1)}%/roll)</span>
                  {portsHere.map((pt) => (
                    <span key={pt} className="board-tooltip-pill">{PORT_LABELS[pt]}</span>
                  ))}
                </div>
                <div className="board-tooltip-status">
                  {status.occupant ? (
                    <span style={{ color: PLAYER_TEXT_COLORS[status.occupant.color], fontWeight: 600 }}>
                      {status.occupant.name}&apos;s {status.occupant.kind}
                    </span>
                  ) : status.legalToSettle ? (
                    <span style={{ color: "var(--pos)", fontWeight: 600 }}>Open — legal to settle</span>
                  ) : (
                    <span style={{ color: "var(--muted)" }}>
                      Blocked (distance rule: {status.blockedBy.join(", ")})
                    </span>
                  )}
                </div>
              </div>
            );
          }

          if (target.kind === "edge" && target.edge_id != null) {
            const info = lookup.edgeInfo(target.edge_id, board_state, players_state);
            if (!info) return null;
            const port = portByEdge.get(info.edge.id);
            return (
              <div className="board-tooltip" style={style} role="tooltip">
                <div className="board-tooltip-head">
                  <span className="board-tooltip-id edge">E{info.edge.id}</span>
                  <span className="board-tooltip-title">
                    {info.owner ? `${info.owner.name}'s Road` : "Open Road Edge"}
                  </span>
                  {port && <span className="board-tooltip-pill">{PORT_LABELS[port.port_type]}</span>}
                </div>
                <div className="board-tooltip-meta">
                  <span>Connects V{info.edge.v1} ↔ V{info.edge.v2}</span>
                  {info.openEndpoints.length > 0 && (
                    <span style={{ color: "var(--pos)" }}>
                      {info.openEndpoints.length} open spot{info.openEndpoints.length > 1 ? "s" : ""}
                    </span>
                  )}
                </div>
                <div className="board-tooltip-status" style={{ color: "var(--muted)" }}>
                  V{info.edge.v1}: {info.v1Combo} · V{info.edge.v2}: {info.v2Combo}
                </div>
              </div>
            );
          }

          if (target.kind === "hex" && target.hex_id != null) {
            const info = lookup.hexInfo(target.hex_id, board_state, players_state);
            if (!info) return null;
            const { hex, isRobbed, players } = info;
            return (
              <div className="board-tooltip" style={style} role="tooltip">
                <div className="board-tooltip-head">
                  <span className="board-tooltip-id hex">H{hex.id}</span>
                  <span className="board-tooltip-title">
                    {hex.terrain === "desert" || hex.number === null
                      ? "Desert"
                      : `${hex.number} ${TERRAIN_LABELS[hex.terrain]}`}
                  </span>
                  {isRobbed && <span className="board-tooltip-pill robber">Robber</span>}
                </div>
                {hex.terrain !== "desert" && hex.number !== null && (
                  <div className="board-tooltip-meta">
                    <span>{hex.pips} pips ({((hex.pips / 36) * 100).toFixed(1)}% hit rate)</span>
                  </div>
                )}
                <div className="board-tooltip-status">
                  {players.length === 0 ? (
                    <span style={{ color: "var(--muted)" }}>No settlements or cities on this hex</span>
                  ) : (
                    players.map((pl, idx) => (
                      <React.Fragment key={pl.color}>
                        {idx > 0 && ", "}
                        <span style={{ color: PLAYER_TEXT_COLORS[pl.color], fontWeight: 600 }}>
                          {pl.name} (+{pl.payout})
                        </span>
                      </React.Fragment>
                    ))
                  )}
                </div>
              </div>
            );
          }
          return null;
        })()}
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
                  <span className="hud-name-text" title={`${ps.name}${isPov ? " (You)" : ""}`}>
                    {ps.name}
                    {isPov ? " (You)" : ""}
                  </span>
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
