"""Tests for canonical 19-hex board geometry, ports, and Longest Road DFS."""

from catan_review.board import (
    BoardGraph,
    build_geometry_payload,
    build_standard_board_spec,
    hex_pips,
    longest_road_length,
)


def test_standard_board_topology_counts():
    spec = build_standard_board_spec()
    graph = BoardGraph(spec)

    assert len(graph.hexes) == 19
    assert len(graph.vertex_coords) == 54
    assert len(graph.edge_to_vertices) == 72
    assert len(graph.coastal_edges) == 30
    assert len(graph.ports) == 9
    assert len(graph.port_by_vertex) == 18

    # Every hex has 6 distinct vertices
    for hid in range(19):
        verts = graph.hex_to_vertices[hid]
        assert len(verts) == 6
        assert len(set(verts)) == 6

    # Check geometry payload normalization
    geom = build_geometry_payload(spec)
    assert len(geom.hexes) == 19
    assert len(geom.vertices) == 54
    assert len(geom.edges) == 72
    assert len(geom.ports) == 9
    assert geom.view_box[2] > 0 and geom.view_box[3] > 0
    assert hex_pips(6) == 5 and hex_pips(8) == 5 and hex_pips(2) == 1


def test_longest_road_exact_dfs_and_settlement_splitting():
    spec = build_standard_board_spec()
    graph = BoardGraph(spec)

    # Walk a simple path of 6 connected edges without cycles
    start_v = 0
    path_edges: list[int] = []
    visited_v: set[int] = {start_v}
    curr_v = start_v
    for _ in range(6):
        found = False
        for eid in graph.vertex_to_edges[curr_v]:
            v1, v2 = graph.edge_to_vertices[eid]
            nxt = v2 if v1 == curr_v else v1
            if nxt not in visited_v:
                path_edges.append(eid)
                visited_v.add(nxt)
                curr_v = nxt
                found = True
                break
        assert found

    assert longest_road_length(graph, path_edges, set()) == 6

    # Split the path right at its midpoint vertex using an opponent settlement
    v_a, v_b = graph.edge_to_vertices[path_edges[2]]
    v_c, v_d = graph.edge_to_vertices[path_edges[3]]
    shared = ({v_a, v_b} & {v_c, v_d}).pop()
    assert longest_road_length(graph, path_edges, {shared}) == 3
