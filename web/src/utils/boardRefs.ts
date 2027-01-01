import type {
  BoardGeometryPayload,
  BoardSnapshot,
  Color,
  EdgeGeometry,
  HexGeometry,
  HighlightTarget,
  PlayerSnapshot,
  PortType,
  Terrain,
  VertexGeometry,
} from "../types";

export const TERRAIN_LABELS: Record<Terrain, string> = {
  wood: "Wood",
  brick: "Brick",
  sheep: "Sheep",
  wheat: "Wheat",
  ore: "Ore",
  desert: "Desert",
};

export const PORT_LABELS: Record<PortType, string> = {
  "3:1": "3:1 Port",
  wood: "2:1 Wood Port",
  brick: "2:1 Brick Port",
  sheep: "2:1 Sheep Port",
  wheat: "2:1 Wheat Port",
  ore: "2:1 Ore Port",
};

export interface VertexOccupancyStatus {
  occupant?: { color: Color; name: string; kind: "settlement" | "city" };
  legalToSettle: boolean;
  blockedBy: string[];
}

export interface EdgeInspectionInfo {
  edge: EdgeGeometry;
  owner?: { color: Color; name: string };
  v1Combo: string;
  v2Combo: string;
  openEndpoints: number[];
}

export interface HexPlayerPayout {
  color: Color;
  name: string;
  settlements: number;
  cities: number;
  payout: number;
}

export interface HexInspectionInfo {
  hex: HexGeometry;
  isRobbed: boolean;
  players: HexPlayerPayout[];
}

export interface BoardLookup {
  hexMap: Map<number, HexGeometry>;
  vertexMap: Map<number, VertexGeometry>;
  edgeMap: Map<number, EdgeGeometry>;
  portsByVertex: Map<number, PortType[]>;
  vertexAdj: Map<number, number[]>;
  hexLabel: (hid: number) => string;
  vertexCombo: (vid: number) => string;
  vertexPips: (vid: number) => number;
  vertexStatus: (
    vid: number,
    boardState: BoardSnapshot,
    playersState: Record<Color, PlayerSnapshot>
  ) => VertexOccupancyStatus;
  edgeInfo: (
    eid: number,
    boardState: BoardSnapshot,
    playersState: Record<Color, PlayerSnapshot>
  ) => EdgeInspectionInfo | null;
  hexInfo: (
    hid: number,
    boardState: BoardSnapshot,
    playersState: Record<Color, PlayerSnapshot>
  ) => HexInspectionInfo | null;
  resolveRef: (kind: "vertex" | "edge" | "hex", id: number) => HighlightTarget | null;
  refSummary: (target: HighlightTarget) => string;
  formatAlternativeLabel: (label: string) => {
    title: string;
    refTarget: HighlightTarget | null;
    refCode: string | null;
  };
}

export function sameTarget(a: HighlightTarget | null | undefined, b: HighlightTarget | null | undefined): boolean {
  if (!a || !b) return false;
  if (a.kind !== b.kind) return false;
  if (a.kind === "vertex") return a.vertex_id === b.vertex_id;
  if (a.kind === "edge") return a.edge_id === b.edge_id;
  if (a.kind === "hex") return a.hex_id === b.hex_id;
  return a.label === b.label;
}

export function buildBoardLookup(geometry: BoardGeometryPayload): BoardLookup {
  const hexMap = new Map<number, HexGeometry>(geometry.hexes.map((h) => [h.id, h]));
  const vertexMap = new Map<number, VertexGeometry>(geometry.vertices.map((v) => [v.id, v]));
  const edgeMap = new Map<number, EdgeGeometry>(geometry.edges.map((e) => [e.id, e]));

  const portsByVertex = new Map<number, PortType[]>();
  for (const port of geometry.ports) {
    for (const vid of port.vertices) {
      const existing = portsByVertex.get(vid) ?? [];
      if (!existing.includes(port.port_type)) existing.push(port.port_type);
      portsByVertex.set(vid, existing);
    }
  }

  const vertexAdj = new Map<number, number[]>();
  for (const v of geometry.vertices) vertexAdj.set(v.id, []);
  for (const e of geometry.edges) {
    const a = vertexAdj.get(e.v1) ?? [];
    if (!a.includes(e.v2)) a.push(e.v2);
    vertexAdj.set(e.v1, a);
    const b = vertexAdj.get(e.v2) ?? [];
    if (!b.includes(e.v1)) b.push(e.v1);
    vertexAdj.set(e.v2, b);
  }

  const hexLabel = (hid: number): string => {
    const h = hexMap.get(hid);
    if (!h) return `Hex ${hid}`;
    if (h.terrain === "desert" || h.number === null) return "Desert";
    return `${h.number}-${TERRAIN_LABELS[h.terrain]}`;
  };

  const vertexPips = (vid: number): number => {
    const v = vertexMap.get(vid);
    if (!v) return 0;
    return v.adjacent_hexes.reduce((sum, hid) => sum + (hexMap.get(hid)?.pips ?? 0), 0);
  };

  const vertexCombo = (vid: number): string => {
    const v = vertexMap.get(vid);
    if (!v) return `V${vid}`;
    const adj = v.adjacent_hexes
      .map((hid) => hexMap.get(hid))
      .filter((h): h is HexGeometry => Boolean(h))
      .sort((a, b) => (b.pips - a.pips) || ((b.number ?? 0) - (a.number ?? 0)));
    const parts = adj.map((h) =>
      h.terrain === "desert" || h.number === null ? "Desert" : `${h.number}-${TERRAIN_LABELS[h.terrain]}`
    );
    const ports = portsByVertex.get(vid) ?? [];
    const portSuffix = ports.length > 0 ? `, ${ports.map((p) => (p === "3:1" ? "3:1" : `2:1 ${TERRAIN_LABELS[p]}`)).join("/")}` : "";
    return `${parts.join(" / ")}${portSuffix}`;
  };

  const vertexStatus = (
    vid: number,
    boardState: BoardSnapshot,
    playersState: Record<Color, PlayerSnapshot>
  ): VertexOccupancyStatus => {
    const key = String(vid);
    const cityColor = boardState.cities[key];
    if (cityColor) {
      return {
        occupant: { color: cityColor, name: playersState[cityColor]?.name ?? cityColor, kind: "city" },
        legalToSettle: false,
        blockedBy: [],
      };
    }
    const settleColor = boardState.settlements[key];
    if (settleColor) {
      return {
        occupant: { color: settleColor, name: playersState[settleColor]?.name ?? settleColor, kind: "settlement" },
        legalToSettle: false,
        blockedBy: [],
      };
    }
    const blockedBy: string[] = [];
    for (const nbr of vertexAdj.get(vid) ?? []) {
      const nKey = String(nbr);
      const nColor = boardState.cities[nKey] ?? boardState.settlements[nKey];
      if (nColor) {
        blockedBy.push(`V${nbr} (${playersState[nColor]?.name ?? nColor})`);
      }
    }
    return {
      legalToSettle: blockedBy.length === 0,
      blockedBy,
    };
  };

  const edgeInfo = (
    eid: number,
    boardState: BoardSnapshot,
    playersState: Record<Color, PlayerSnapshot>
  ): EdgeInspectionInfo | null => {
    const edge = edgeMap.get(eid);
    if (!edge) return null;
    const ownerColor = boardState.roads[String(eid)];
    const openEndpoints: number[] = [];
    if (vertexStatus(edge.v1, boardState, playersState).legalToSettle) openEndpoints.push(edge.v1);
    if (vertexStatus(edge.v2, boardState, playersState).legalToSettle) openEndpoints.push(edge.v2);
    return {
      edge,
      owner: ownerColor ? { color: ownerColor, name: playersState[ownerColor]?.name ?? ownerColor } : undefined,
      v1Combo: vertexCombo(edge.v1),
      v2Combo: vertexCombo(edge.v2),
      openEndpoints,
    };
  };

  const hexInfo = (
    hid: number,
    boardState: BoardSnapshot,
    playersState: Record<Color, PlayerSnapshot>
  ): HexInspectionInfo | null => {
    const hex = hexMap.get(hid);
    if (!hex) return null;
    const byColor = new Map<Color, HexPlayerPayout>();
    for (const vid of hex.vertices) {
      const k = String(vid);
      const cColor = boardState.cities[k];
      const sColor = boardState.settlements[k];
      if (cColor) {
        const cur = byColor.get(cColor) ?? {
          color: cColor,
          name: playersState[cColor]?.name ?? cColor,
          settlements: 0,
          cities: 0,
          payout: 0,
        };
        cur.cities += 1;
        cur.payout += 2;
        byColor.set(cColor, cur);
      } else if (sColor) {
        const cur = byColor.get(sColor) ?? {
          color: sColor,
          name: playersState[sColor]?.name ?? sColor,
          settlements: 0,
          cities: 0,
          payout: 0,
        };
        cur.settlements += 1;
        cur.payout += 1;
        byColor.set(sColor, cur);
      }
    }
    const players = Array.from(byColor.values()).sort((a, b) => b.payout - a.payout);
    return {
      hex,
      isRobbed: boardState.robber_hex === hid,
      players,
    };
  };

  const resolveRef = (kind: "vertex" | "edge" | "hex", id: number): HighlightTarget | null => {
    if (kind === "vertex" && vertexMap.has(id)) {
      return { kind: "vertex", vertex_id: id, label: `V${id}` };
    }
    if (kind === "edge" && edgeMap.has(id)) {
      return { kind: "edge", edge_id: id, label: `E${id}` };
    }
    if (kind === "hex" && hexMap.has(id)) {
      return { kind: "hex", hex_id: id, label: `H${id}` };
    }
    return null;
  };

  const refSummary = (target: HighlightTarget): string => {
    if (target.kind === "vertex" && target.vertex_id != null) {
      return `V${target.vertex_id}: ${vertexCombo(target.vertex_id)} (${vertexPips(target.vertex_id)} pips)`;
    }
    if (target.kind === "edge" && target.edge_id != null) {
      const e = edgeMap.get(target.edge_id);
      return e ? `E${e.id}: connects V${e.v1} ↔ V${e.v2}` : `E${target.edge_id}`;
    }
    if (target.kind === "hex" && target.hex_id != null) {
      const h = hexMap.get(target.hex_id);
      if (!h) return `H${target.hex_id}`;
      return h.terrain === "desert"
        ? `H${h.id}: Desert`
        : `H${h.id}: ${h.number}-${TERRAIN_LABELS[h.terrain]} (${h.pips} pips)`;
    }
    return target.label;
  };

  const formatAlternativeLabel = (label: string) => {
    const vMatch = label.match(/^(Build settlement|Upgrade city)\s*\(V(\d+)\)$/i);
    if (vMatch) {
      const vid = Number(vMatch[2]);
      const refTarget = resolveRef("vertex", vid);
      return {
        title: refTarget ? `${vMatch[1]} · ${vertexCombo(vid)}` : label,
        refTarget,
        refCode: refTarget ? `V${vid}` : null,
      };
    }
    const eMatch = label.match(/^(Build road)\s*\(E(\d+)\)$/i);
    if (eMatch) {
      const eid = Number(eMatch[2]);
      const edge = edgeMap.get(eid);
      const refTarget = resolveRef("edge", eid);
      return {
        title: edge ? `${eMatch[1]} · V${edge.v1} ↔ V${edge.v2}` : label,
        refTarget,
        refCode: refTarget ? `E${eid}` : null,
      };
    }
    return { title: label, refTarget: null, refCode: null };
  };

  return {
    hexMap,
    vertexMap,
    edgeMap,
    portsByVertex,
    vertexAdj,
    hexLabel,
    vertexCombo,
    vertexPips,
    vertexStatus,
    edgeInfo,
    hexInfo,
    resolveRef,
    refSummary,
    formatAlternativeLabel,
  };
}
