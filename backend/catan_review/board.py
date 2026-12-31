"""Canonical 19-hex Catan board geometry, adjacency graph, ports, and exact Longest Road DFS."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional

from .schema import (
    BoardGeometryPayload,
    BoardSpec,
    EdgeGeometry,
    HexGeometry,
    HexSpec,
    Point2D,
    PortGeometry,
    PortSpec,
    PortType,
    Resource,
    VertexGeometry,
)

HEX_SIZE = 54.0
SQRT3 = math.sqrt(3.0)

# Standard axial coordinates for 19-hex base Catan ordered top-to-bottom, left-to-right
STANDARD_AXIAL_COORDS: list[tuple[int, int]] = []
for _r in range(-2, 3):
    _q_min = max(-2, -_r - 2)
    _q_max = min(2, -_r + 2)
    for _q in range(_q_min, _q_max + 1):
        STANDARD_AXIAL_COORDS.append((_q, _r))

NUMBER_PIPS: dict[int, int] = {
    2: 1,
    3: 2,
    4: 3,
    5: 4,
    6: 5,
    8: 5,
    9: 4,
    10: 3,
    11: 2,
    12: 1,
}

# Standard base game 9 port types placed evenly clockwise around the perimeter
STANDARD_PORT_TYPES: list[PortType] = [
    "3:1",
    "wheat",
    "ore",
    "3:1",
    "sheep",
    "3:1",
    "3:1",
    "brick",
    "wood",
]


def hex_pips(number: Optional[int]) -> int:
    if number is None:
        return 0
    return NUMBER_PIPS.get(number, 0)


def axial_to_pixel(q: int, r: int, size: float = 1.0) -> tuple[float, float]:
    """Pointy-top axial (q, r) to 2D Cartesian center."""
    x = size * (SQRT3 * q + (SQRT3 / 2.0) * r)
    y = size * (1.5 * r)
    return (x, y)


def _round_key(x: float, y: float) -> tuple[float, float]:
    return (round(x, 4), round(y, 4))


@dataclass
class BoardGraph:
    """Deterministic topology for a standard 19-hex, 54-vertex, 72-edge Catan board."""

    hexes: list[HexSpec]
    ports: list[PortSpec]
    initial_robber_hex: int
    hex_coords: dict[int, tuple[int, int]]
    hex_centers: dict[int, tuple[float, float]]
    hex_corners: dict[int, list[tuple[float, float]]]
    hex_to_vertices: dict[int, list[int]]
    vertex_coords: dict[int, tuple[float, float]]
    vertex_to_hexes: dict[int, list[int]]
    vertex_to_edges: dict[int, list[int]]
    vertex_to_vertices: dict[int, list[int]]
    edge_to_vertices: dict[int, tuple[int, int]]
    vertices_to_edge: dict[tuple[int, int], int]
    coastal_edges: list[int]
    port_by_vertex: dict[int, PortType]
    resource_pips: dict[Resource, int]
    hex_by_id: dict[int, HexSpec]

    def __init__(self, board_spec: BoardSpec) -> None:
        self.hexes = sorted(board_spec.hexes, key=lambda h: h.id)
        self.hex_by_id = {h.id: h for h in self.hexes}
        self.initial_robber_hex = board_spec.initial_robber_hex
        self.hex_coords = {}
        self.hex_centers = {}
        self.hex_corners = {}

        # Build canonical unit-size vertices first
        vertex_key_to_raw: dict[tuple[float, float], list[int]] = {}
        hex_raw_keys: dict[int, list[tuple[float, float]]] = {}

        for h in self.hexes:
            cx, cy = axial_to_pixel(h.q, h.r, size=1.0)
            self.hex_coords[h.id] = (h.q, h.r)
            self.hex_centers[h.id] = (cx, cy)
            corners: list[tuple[float, float]] = []
            keys: list[tuple[float, float]] = []
            for i in range(6):
                angle = math.radians(60 * i - 30)  # pointy-top
                vx = cx + math.cos(angle)
                vy = cy + math.sin(angle)
                key = _round_key(vx, vy)
                corners.append((vx, vy))
                keys.append(key)
                vertex_key_to_raw.setdefault(key, []).append(h.id)
            self.hex_corners[h.id] = corners
            hex_raw_keys[h.id] = keys

        # Deterministic sort by (y, x)
        sorted_keys = sorted(vertex_key_to_raw.keys(), key=lambda k: (k[1], k[0]))
        key_to_vid: dict[tuple[float, float], int] = {k: idx for idx, k in enumerate(sorted_keys)}

        self.vertex_coords = {idx: k for idx, k in enumerate(sorted_keys)}
        self.vertex_to_hexes = {idx: sorted(vertex_key_to_raw[k]) for idx, k in enumerate(sorted_keys)}
        self.hex_to_vertices = {
            hid: [key_to_vid[k] for k in keys] for hid, keys in hex_raw_keys.items()
        }

        # Collect unique edges with deterministic ordering by (v1, v2)
        edge_hex_count: dict[tuple[int, int], int] = {}
        for hid, verts in self.hex_to_vertices.items():
            for i in range(6):
                v1, v2 = verts[i], verts[(i + 1) % 6]
                pair = (v1, v2) if v1 < v2 else (v2, v1)
                edge_hex_count[pair] = edge_hex_count.get(pair, 0) + 1

        sorted_edges = sorted(edge_hex_count.keys())
        self.edge_to_vertices = {}
        self.vertices_to_edge = {}
        self.vertex_to_edges = {vid: [] for vid in self.vertex_coords}
        self.vertex_to_vertices = {vid: [] for vid in self.vertex_coords}
        self.coastal_edges = []

        for eid, (v1, v2) in enumerate(sorted_edges):
            self.edge_to_vertices[eid] = (v1, v2)
            self.vertices_to_edge[(v1, v2)] = eid
            self.vertices_to_edge[(v2, v1)] = eid
            self.vertex_to_edges[v1].append(eid)
            self.vertex_to_edges[v2].append(eid)
            self.vertex_to_vertices[v1].append(v2)
            self.vertex_to_vertices[v2].append(v1)
            if edge_hex_count[(v1, v2)] == 1:
                self.coastal_edges.append(eid)

        # Normalize ports
        if board_spec.ports:
            self.ports = list(board_spec.ports)
        else:
            self.ports = default_ports_for_graph(self)

        self.port_by_vertex = {}
        for p in self.ports:
            self.port_by_vertex[p.vertices[0]] = p.port_type
            self.port_by_vertex[p.vertices[1]] = p.port_type

        # Board-wide resource pip supply for scarcity pricing
        self.resource_pips = {"wood": 0, "brick": 0, "sheep": 0, "wheat": 0, "ore": 0}
        for h in self.hexes:
            if h.terrain != "desert" and h.number is not None:
                self.resource_pips[h.terrain] += hex_pips(h.number)

    def hex_id_for_axial(self, q: int, r: int) -> Optional[int]:
        for hid, coord in self.hex_coords.items():
            if coord == (q, r):
                return hid
        return None


def ordered_coastal_edges(graph: BoardGraph) -> list[int]:
    """Return all 30 coastal edges ordered clockwise around the island center."""
    def edge_angle(eid: int) -> float:
        v1, v2 = graph.edge_to_vertices[eid]
        x1, y1 = graph.vertex_coords[v1]
        x2, y2 = graph.vertex_coords[v2]
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        # Start from top (-pi/2) going clockwise
        ang = math.atan2(my, mx) + math.pi / 2.0
        if ang < 0:
            ang += 2.0 * math.pi
        return ang

    return sorted(graph.coastal_edges, key=edge_angle)


def default_ports_for_graph(graph: BoardGraph) -> list[PortSpec]:
    """Select 9 evenly spaced coastal edges around the 30-edge perimeter."""
    perimeter = ordered_coastal_edges(graph)
    # Classic spacing around 30 coastal edges: 3,3,4,3,3,4,3,3,4
    offsets = [0, 3, 6, 10, 13, 16, 20, 23, 26]
    ports: list[PortSpec] = []
    for idx, off in enumerate(offsets):
        eid = perimeter[off % len(perimeter)]
        v1, v2 = graph.edge_to_vertices[eid]
        ports.append(
            PortSpec(
                id=idx,
                edge_id=eid,
                vertices=(v1, v2),
                port_type=STANDARD_PORT_TYPES[idx],
            )
        )
    return ports


def build_standard_board_spec(
    terrains: Optional[list[str]] = None,
    numbers: Optional[list[Optional[int]]] = None,
    port_types: Optional[list[PortType]] = None,
) -> BoardSpec:
    """Create a canonical 19-hex BoardSpec with balanced classic layout."""
    default_terrains = [
        "ore", "sheep", "wood",
        "wheat", "brick", "sheep", "brick",
        "wheat", "wood", "desert", "wood", "ore",
        "wood", "ore", "wheat", "sheep",
        "brick", "wheat", "sheep",
    ]
    default_numbers: list[Optional[int]] = [
        10, 2, 9,
        12, 6, 4, 10,
        9, 11, None, 3, 8,
        8, 3, 4, 5,
        5, 6, 11,
    ]
    use_terrains = terrains if terrains is not None else default_terrains
    use_numbers = numbers if numbers is not None else default_numbers
    if len(use_terrains) != 19 or len(use_numbers) != 19:
        raise ValueError("Standard Catan board requires exactly 19 hexes and 19 numbers")

    hexes: list[HexSpec] = []
    robber_hex = 9
    for idx, ((q, r), terr, num) in enumerate(zip(STANDARD_AXIAL_COORDS, use_terrains, use_numbers)):
        if terr == "desert":
            robber_hex = idx
            num_val = None
        else:
            num_val = num
        hexes.append(HexSpec(id=idx, q=q, r=r, terrain=terr, number=num_val))  # type: ignore[arg-type]

    temp_spec = BoardSpec(hexes=hexes, ports=[], initial_robber_hex=robber_hex)
    temp_graph = BoardGraph(temp_spec)
    ports = default_ports_for_graph(temp_graph)
    if port_types is not None and len(port_types) == 9:
        for i, p in enumerate(ports):
            p.port_type = port_types[i]
    return BoardSpec(hexes=hexes, ports=ports, initial_robber_hex=robber_hex)


def longest_road_length(
    graph: BoardGraph,
    player_edges: Iterable[int],
    opponent_settlement_vertices: set[int],
) -> int:
    """Compute exact Longest Road length via edge-simple DFS with settlement splitting.

    Opponent settlements/cities at vertex `v` prevent continuing through `v`,
    while still allowing paths that start or terminate at `v`.
    """
    edge_set = set(player_edges)
    if not edge_set:
        return 0

    adj: dict[int, list[tuple[int, int]]] = {}
    for eid in edge_set:
        v1, v2 = graph.edge_to_vertices[eid]
        adj.setdefault(v1, []).append((eid, v2))
        adj.setdefault(v2, []).append((eid, v1))

    best = 0

    def dfs(u: int, used: set[int], depth: int) -> None:
        nonlocal best
        if depth > best:
            best = depth
        if depth > 0 and u in opponent_settlement_vertices:
            return
        for eid, nxt in adj.get(u, ()):
            if eid not in used:
                used.add(eid)
                dfs(nxt, used, depth + 1)
                used.remove(eid)

    for start_v in adj:
        dfs(start_v, set(), 0)

    return best


def build_geometry_payload(board_spec: BoardSpec, hex_size: float = HEX_SIZE) -> BoardGeometryPayload:
    """Precompute exact SVG coordinates for hexes, vertices, edges, and coastal ports."""
    graph = BoardGraph(board_spec)

    xs: list[float] = []
    ys: list[float] = []

    hex_geoms: list[HexGeometry] = []
    for h in graph.hexes:
        cx, cy = graph.hex_centers[h.id]
        cx_s, cy_s = cx * hex_size, cy * hex_size
        corners_s = [
            Point2D(x=round(px * hex_size, 2), y=round(py * hex_size, 2))
            for px, py in graph.hex_corners[h.id]
        ]
        for pt in corners_s:
            xs.append(pt.x)
            ys.append(pt.y)
        hex_geoms.append(
            HexGeometry(
                id=h.id,
                q=h.q,
                r=h.r,
                terrain=h.terrain,
                number=h.number,
                pips=hex_pips(h.number),
                center=Point2D(x=round(cx_s, 2), y=round(cy_s, 2)),
                corners=corners_s,
                vertices=graph.hex_to_vertices[h.id],
            )
        )

    vertex_geoms = [
        VertexGeometry(
            id=vid,
            x=round(vx * hex_size, 2),
            y=round(vy * hex_size, 2),
            adjacent_hexes=graph.vertex_to_hexes[vid],
        )
        for vid, (vx, vy) in sorted(graph.vertex_coords.items())
    ]

    edge_geoms: list[EdgeGeometry] = []
    for eid, (v1, v2) in sorted(graph.edge_to_vertices.items()):
        x1, y1 = graph.vertex_coords[v1]
        x2, y2 = graph.vertex_coords[v2]
        edge_geoms.append(
            EdgeGeometry(
                id=eid,
                v1=v1,
                v2=v2,
                x1=round(x1 * hex_size, 2),
                y1=round(y1 * hex_size, 2),
                x2=round(x2 * hex_size, 2),
                y2=round(y2 * hex_size, 2),
            )
        )

    port_geoms: list[PortGeometry] = []
    for p in graph.ports:
        v1, v2 = p.vertices
        x1, y1 = graph.vertex_coords[v1]
        x2, y2 = graph.vertex_coords[v2]
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        dist = math.hypot(mx, my) or 1.0
        # Push port badge outward radially from the island center
        push = 0.72 * hex_size
        px = mx * hex_size + (mx / dist) * push
        py = my * hex_size + (my / dist) * push
        angle_deg = math.degrees(math.atan2(my, mx))
        xs.append(px)
        ys.append(py)
        port_geoms.append(
            PortGeometry(
                id=p.id,
                edge_id=p.edge_id,
                vertices=p.vertices,
                port_type=p.port_type,
                x=round(px, 2),
                y=round(py, 2),
                angle_deg=round(angle_deg, 1),
                anchor1=Point2D(x=round(x1 * hex_size, 2), y=round(y1 * hex_size, 2)),
                anchor2=Point2D(x=round(x2 * hex_size, 2), y=round(y2 * hex_size, 2)),
            )
        )

    pad = 42.0
    min_x = round(min(xs) - pad, 1)
    min_y = round(min(ys) - pad, 1)
    width = round((max(xs) - min(xs)) + pad * 2, 1)
    height = round((max(ys) - min(ys)) + pad * 2, 1)

    return BoardGeometryPayload(
        hex_size=hex_size,
        view_box=(min_x, min_y, width, height),
        hexes=hex_geoms,
        vertices=vertex_geoms,
        edges=edge_geoms,
        ports=port_geoms,
    )
