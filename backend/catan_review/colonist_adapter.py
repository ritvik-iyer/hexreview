"""Adapter translating raw Colonist.io WS/DOM captures into canonical MatchTrace v1.

Supports both:
1. Live Colonist.io 2026 MessagePack frames (`data.type == 4` full `gameState` snapshot
   followed by `data.type == 91` incremental sparse `diff` patches).
2. Simplified flat WS capture frames (legacy/synthetic `sample_colonist_raw.json`).

All Colonist-specific numeric IDs and frame keys are isolated inside COLONIST_SCHEMA_MAP
so future Colonist client updates only require editing one mapping dictionary.
"""

from __future__ import annotations

import copy
import math
import re
from datetime import datetime, timezone
from typing import Any, Optional

from .board import BoardGraph, SQRT3, axial_to_pixel, build_standard_board_spec, default_ports_for_graph
from .schema import (
    BoardSpec,
    COLORS,
    Color,
    DevCardType,
    HexSpec,
    MatchTrace,
    PlayerInfo,
    PortSpec,
    PortType,
    Resource,
    RESOURCES,
    Terrain,
)

# Isolated Colonist protocol contract (update here if Colonist changes wire IDs)
COLONIST_SCHEMA_MAP: dict[str, Any] = {
    "tile_type_to_terrain": {
        0: "desert",
        1: "wood",
        2: "brick",
        3: "sheep",
        4: "wheat",
        5: "ore",
        "desert": "desert",
        "wood": "wood",
        "lumber": "wood",
        "brick": "brick",
        "sheep": "sheep",
        "wool": "sheep",
        "wheat": "wheat",
        "grain": "wheat",
        "ore": "ore",
    },
    "card_id_to_resource": {
        1: "wood",
        2: "brick",
        3: "sheep",
        4: "wheat",
        5: "ore",
        "wood": "wood",
        "lumber": "wood",
        "brick": "brick",
        "sheep": "sheep",
        "wool": "sheep",
        "wheat": "wheat",
        "grain": "wheat",
        "ore": "ore",
    },
    "dev_card_id_to_type": {
        11: "knight",
        12: "vp",
        13: "monopoly",
        14: "road_building",
        15: "year_of_plenty",
        "knight": "knight",
        "vp": "vp",
        "victory_point": "vp",
        "road_building": "road_building",
        "year_of_plenty": "year_of_plenty",
        "monopoly": "monopoly",
    },
    "port_type_map": {
        1: "3:1",
        2: "wood",
        3: "brick",
        4: "sheep",
        5: "wheat",
        6: "ore",
        "3:1": "3:1",
        "any": "3:1",
        "wood": "wood",
        "lumber": "wood",
        "brick": "brick",
        "sheep": "sheep",
        "wool": "sheep",
        "wheat": "wheat",
        "grain": "wheat",
        "ore": "ore",
    },
    "color_id_map": {
        1: "red",
        2: "blue",
        3: "orange",
        4: "white",
        "red": "red",
        "blue": "blue",
        "orange": "orange",
        "white": "white",
    },
    "colonist_color_names": {
        1: "red",
        2: "blue",
        3: "orange",
        4: "green",
        5: "black",
        6: "bronze",
        7: "silver",
        8: "gold",
        9: "white",
        10: "purple",
        11: "mysticblue",
        12: "pink",
    },
    "frame_types": {
        "meta": 1,
        "full_state": 4,
        "diff": 91,
    },
    "heartbeat_id": "136",
    "game_log_types": {
        1: "buy_dev",
        4: "setup_place",
        5: "paid_build",
        10: "roll",
        11: "move_robber",
        14: "steal_pov_thief",
        15: "steal_pov_victim",
        16: "steal_hidden",
        20: "play_dev",
        21: "yop_cards",
        44: "turn_divider",
        45: "game_winner",
        47: "resource_gain",
        55: "discard",
        86: "monopoly",
        115: "trade_execute",
        116: "maritime_trade",
        117: "trade_counter",
        118: "trade_offer",
    },
    "free_road_action_states": (5, 30, 31),
    "vp_weights": {
        0: 1,  # settlement
        1: 2,  # city
        2: 2,  # longest road
        3: 2,  # largest army
        4: 1,  # victory point dev card
    },
}

# Pointy-top unit-size edge midpoint offsets for Colonist edge z in {0: NW, 1: W, 2: SW}
_COLONIST_EDGE_OFFSETS: dict[int, tuple[float, float]] = {
    0: (-SQRT3 / 4.0, -0.75),
    1: (-SQRT3 / 2.0, 0.0),
    2: (-SQRT3 / 4.0, 0.75),
}

# Regex patterns for Colonist visible game-log fallback lines
_RE_ROLL = re.compile(r"^(?P<player>.+?) rolled (?P<d1>[1-6]) and (?P<d2>[1-6])$", re.I)
_RE_CHAT = re.compile(r"^(?P<player>[^:]{1,32}):\s+(?P<text>.+)$")
_RE_WON = re.compile(r"^(?P<player>.+?)\s+won the game", re.I)


def _norm_color(raw: Any, fallback: Color = "red") -> Color:
    if raw is None:
        return fallback
    val = COLONIST_SCHEMA_MAP["color_id_map"].get(
        raw.lower() if isinstance(raw, str) else raw
    )
    if val in COLORS:
        return val  # type: ignore[return-value]
    return fallback


def _norm_resource(raw: Any) -> Optional[Resource]:
    if raw is None:
        return None
    val = COLONIST_SCHEMA_MAP["card_id_to_resource"].get(
        raw.lower() if isinstance(raw, str) else raw
    )
    return val  # type: ignore[return-value]


def _norm_resource_bundle(raw: Any) -> dict[Resource, int]:
    out: dict[Resource, int] = {"wood": 0, "brick": 0, "sheep": 0, "wheat": 0, "ore": 0}
    if isinstance(raw, dict):
        for k, v in raw.items():
            res = _norm_resource(k)
            if res is not None and int(v) > 0:
                out[res] += int(v)
    elif isinstance(raw, list):
        for item in raw:
            res = _norm_resource(item)
            if res is not None:
                out[res] += 1
    return out


def _norm_dev_card(raw: Any) -> Optional[DevCardType]:
    if raw is None:
        return None
    val = COLONIST_SCHEMA_MAP["dev_card_id_to_type"].get(
        raw.lower() if isinstance(raw, str) else raw
    )
    return val  # type: ignore[return-value]


def _safe_int(val: Any, default: Optional[int] = None) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _numeric_sort_key(key: Any) -> tuple[int, str]:
    s = str(key)
    try:
        return (int(s), s)
    except ValueError:
        return (10**9, s)


def _deep_merge(target: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge Colonist sparse diff patch into target in place.

    Lists and non-dict leaves replace wholesale. `None` values are preserved so
    deleted keys (e.g. closed/removed trade offers) overwrite prior dicts cleanly.
    """
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = value
    return target


def _unwrap_ws_frame(frame: dict[str, Any]) -> tuple[Optional[str], Optional[int], dict[str, Any], int]:
    """Unwrap extension `{direction, timestamp_ms, payload}` or bare decoded Colonist frame."""
    if not isinstance(frame, dict):
        return (None, None, {}, 0)
    ts_ms = _safe_int(frame.get("timestamp_ms"), 0) or 0
    outer_payload = frame.get("payload")
    if isinstance(outer_payload, dict) and (
        "data" in outer_payload or "id" in outer_payload or "gameState" in outer_payload
    ):
        msg = outer_payload
    else:
        msg = frame

    top_id = str(msg["id"]) if msg.get("id") is not None else None
    data = msg.get("data") if isinstance(msg.get("data"), dict) else msg
    data_type = _safe_int(data.get("type"), None) if isinstance(data, dict) else None
    if isinstance(data, dict) and isinstance(data.get("payload"), dict):
        inner_payload = data["payload"]
    elif isinstance(data, dict):
        inner_payload = data
    else:
        inner_payload = {}
    return (top_id, data_type, inner_payload, ts_ms)


def _is_live_colonist_ws(ws_frames: list[dict[str, Any]]) -> bool:
    ft = COLONIST_SCHEMA_MAP["frame_types"]
    for frame in ws_frames:
        _, data_type, inner_payload, _ = _unwrap_ws_frame(frame)
        gs = inner_payload.get("gameState")
        if isinstance(gs, dict) and (
            data_type == ft["full_state"]
            or isinstance((gs.get("mapState") or {}).get("tileHexStates"), dict)
        ):
            return True
        if data_type == ft["diff"] and isinstance(inner_payload.get("diff"), dict):
            return True
    return False


def _build_live_board_and_maps(
    map_state: dict[str, Any],
    robber_state: dict[str, Any],
) -> tuple[BoardSpec, dict[str, int], dict[str, int], dict[str, int]]:
    """Map Colonist axial hex/corner/edge/port states bijectively onto canonical BoardGraph IDs."""
    tile_hex_states = map_state.get("tileHexStates") or {}
    terrain_map = COLONIST_SCHEMA_MAP["tile_type_to_terrain"]
    land_tiles: list[tuple[Any, dict[str, Any]]] = []
    for col_key, tile in tile_hex_states.items():
        if not isinstance(tile, dict):
            continue
        raw_terr = tile.get("type", 0)
        terr_key = raw_terr.lower() if isinstance(raw_terr, str) else raw_terr
        if terr_key == 8 or terr_key not in terrain_map:
            continue
        land_tiles.append((col_key, tile))
    if len(land_tiles) != 19:
        spec = build_standard_board_spec()
        return (spec, {}, {}, {})

    sorted_hexes = sorted(
        land_tiles,
        key=lambda kv: (int(kv[1].get("y", 0)), int(kv[1].get("x", 0))),
    )
    hexes: list[HexSpec] = []
    hex_key_to_id: dict[str, int] = {}
    desert_hex_id = 9

    for idx, (col_key, tile) in enumerate(sorted_hexes):
        q = int(tile.get("x", 0))
        r = int(tile.get("y", 0))
        raw_terr = tile.get("type", 0)
        terr: Terrain = COLONIST_SCHEMA_MAP["tile_type_to_terrain"].get(
            raw_terr.lower() if isinstance(raw_terr, str) else raw_terr,
            "desert",
        )
        raw_num = _safe_int(tile.get("diceNumber"), None)
        num_int = raw_num if (raw_num is not None and terr != "desert" and 2 <= raw_num <= 12) else None
        if terr == "desert":
            desert_hex_id = idx
        hexes.append(HexSpec(id=idx, q=q, r=r, terrain=terr, number=num_int))
        hex_key_to_id[str(col_key)] = idx

    rob_loc = robber_state.get("locationTileIndex")
    initial_robber_hex = hex_key_to_id.get(str(rob_loc), desert_hex_id) if rob_loc is not None else desert_hex_id

    temp_spec = BoardSpec(hexes=hexes, ports=[], initial_robber_hex=initial_robber_hex)
    temp_graph = BoardGraph(temp_spec)

    # Corner bijection: z=0 north (cy - 1), z=1 south (cy + 1)
    corner_key_to_vid: dict[str, int] = {}
    for cid_k, c in (map_state.get("tileCornerStates") or {}).items():
        if not isinstance(c, dict):
            continue
        cx, cy = axial_to_pixel(int(c.get("x", 0)), int(c.get("y", 0)), 1.0)
        vy = cy + (-1.0 if int(c.get("z", 0)) == 0 else 1.0)
        best_vid, best_dist = -1, float("inf")
        for vid, (vx, v_y) in temp_graph.vertex_coords.items():
            d = math.hypot(vx - cx, v_y - vy)
            if d < best_dist:
                best_vid, best_dist = vid, d
        if best_vid >= 0 and best_dist < 0.05:
            corner_key_to_vid[str(cid_k)] = best_vid

    # Precompute unit-size edge midpoints for edge & port matching
    edge_mids: dict[int, tuple[float, float]] = {}
    for eid, (v1, v2) in temp_graph.edge_to_vertices.items():
        x1, y1 = temp_graph.vertex_coords[v1]
        x2, y2 = temp_graph.vertex_coords[v2]
        edge_mids[eid] = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)

    def _match_edge(x: int, y: int, z: int) -> Optional[int]:
        off = _COLONIST_EDGE_OFFSETS.get(z)
        if off is None:
            return None
        cx, cy = axial_to_pixel(x, y, 1.0)
        mx, my = cx + off[0], cy + off[1]
        best_eid, best_dist = -1, float("inf")
        for eid, (ex, ey) in edge_mids.items():
            d = math.hypot(ex - mx, ey - my)
            if d < best_dist:
                best_eid, best_dist = eid, d
        if best_eid >= 0 and best_dist < 0.05:
            return best_eid
        return None

    edge_key_to_eid: dict[str, int] = {}
    for eid_k, e in (map_state.get("tileEdgeStates") or {}).items():
        if not isinstance(e, dict):
            continue
        matched = _match_edge(int(e.get("x", 0)), int(e.get("y", 0)), int(e.get("z", 0)))
        if matched is not None:
            edge_key_to_eid[str(eid_k)] = matched

    coastal_set = set(temp_graph.coastal_edges)
    ports: list[PortSpec] = []
    seen_port_edges: set[int] = set()
    for _, p in sorted((map_state.get("portEdgeStates") or {}).items(), key=lambda kv: _numeric_sort_key(kv[0])):
        if not isinstance(p, dict):
            continue
        matched = _match_edge(int(p.get("x", 0)), int(p.get("y", 0)), int(p.get("z", 0)))
        if matched is None or matched not in coastal_set or matched in seen_port_edges:
            continue
        seen_port_edges.add(matched)
        raw_pt = p.get("type", 1)
        pt: PortType = COLONIST_SCHEMA_MAP["port_type_map"].get(
            raw_pt.lower() if isinstance(raw_pt, str) else raw_pt,
            "3:1",
        )
        v1, v2 = temp_graph.edge_to_vertices[matched]
        ports.append(PortSpec(id=len(ports), edge_id=matched, vertices=(v1, v2), port_type=pt))

    if len(ports) != 9:
        ports = default_ports_for_graph(temp_graph)

    return (
        BoardSpec(hexes=hexes, ports=ports, initial_robber_hex=initial_robber_hex),
        hex_key_to_id,
        corner_key_to_vid,
        edge_key_to_eid,
    )


def _collect_usernames_from_frames(ws_frames: list[dict[str, Any]]) -> dict[int, str]:
    usernames: dict[int, str] = {}

    def _ingest(raw_users: Any) -> None:
        if isinstance(raw_users, list):
            items = raw_users
        elif isinstance(raw_users, dict):
            items = list(raw_users.values())
        else:
            return
        for u in items:
            if not isinstance(u, dict):
                continue
            sc = _safe_int(u.get("selectedColor", u.get("color")), None)
            name = str(u.get("username") or u.get("name") or "").strip()
            if sc is not None and name:
                usernames[sc] = name

    for frame in ws_frames:
        _, _, inner_payload, _ = _unwrap_ws_frame(frame)
        _ingest(inner_payload.get("playerUserStates"))
        gs = inner_payload.get("gameState")
        if isinstance(gs, dict):
            _ingest(gs.get("playerUserStates"))
        diff = inner_payload.get("diff")
        if isinstance(diff, dict):
            _ingest(diff.get("playerUserStates"))

    return usernames


def _build_live_players(
    ws_frames: list[dict[str, Any]],
    snapshot_payload: dict[str, Any],
    game_state: dict[str, Any],
    meta: dict[str, Any],
) -> tuple[list[PlayerInfo], dict[int, Color], Color, dict[str, Color]]:
    """Dynamically map up to 4 active Colonist color IDs onto canonical COLORS with zero collisions."""
    raw_order = snapshot_payload.get("playOrder")
    active_color_ids: list[int] = []
    if isinstance(raw_order, list) and raw_order:
        for cid in raw_order:
            ival = _safe_int(cid, None)
            if ival is not None and ival not in active_color_ids:
                active_color_ids.append(ival)
    if not active_color_ids:
        for ck in sorted((game_state.get("playerStates") or {}).keys(), key=_numeric_sort_key):
            ival = _safe_int(ck, None)
            if ival is not None and ival not in active_color_ids:
                active_color_ids.append(ival)

    if len(active_color_ids) > 4:
        raise ValueError(
            f"CatanReview supports 4-player base Catan matches (found {len(active_color_ids)} players)."
        )

    # First pass: natural assignments (avoid colliding color 4=green and 9=white)
    preferred: dict[int, Color] = {
        1: "red",
        2: "blue",
        3: "orange",
        9: "white",
    }
    if 9 not in active_color_ids:
        preferred[4] = "white"

    color_id_to_canonical: dict[int, Color] = {}
    used_colors: set[Color] = set()
    for cid in active_color_ids:
        pref = preferred.get(cid)
        if pref is not None and pref not in used_colors:
            color_id_to_canonical[cid] = pref
            used_colors.add(pref)

    # Second pass: assign remaining unused canonical colors cleanly
    remaining_colors = [c for c in COLORS if c not in used_colors]
    for cid in active_color_ids:
        if cid not in color_id_to_canonical:
            chosen = remaining_colors.pop(0)
            color_id_to_canonical[cid] = chosen
            used_colors.add(chosen)

    # Gather usernames from WS playerUserStates, passive DOM scrape, and metadata
    usernames = _collect_usernames_from_frames(ws_frames)
    color_names: dict[int, str] = COLONIST_SCHEMA_MAP["colonist_color_names"]
    dom_players = meta.get("domPlayers") or []
    dom_by_color_name: dict[str, str] = {}
    for dp in dom_players:
        if not isinstance(dp, dict):
            continue
        name = str(dp.get("name") or "").strip()
        if not name:
            continue
        cid_hint = _safe_int(dp.get("colorId"), None)
        if cid_hint is not None and cid_hint not in usernames:
            usernames[cid_hint] = name
        ch = str(dp.get("colorName") or dp.get("colorHint") or "").strip().lower()
        if ch:
            dom_by_color_name[ch] = name

    raw_pov_cid = _safe_int(snapshot_payload.get("playerColor"), None)
    acct_hint = str(meta.get("youPlayerName") or meta.get("account") or "").strip()
    if raw_pov_cid is not None and raw_pov_cid not in usernames and acct_hint:
        usernames[raw_pov_cid] = acct_hint

    players: list[PlayerInfo] = []
    name_to_color: dict[str, Color] = {}
    for idx, cid in enumerate(active_color_ids):
        canon = color_id_to_canonical[cid]
        cname = color_names.get(cid, f"player {cid}")
        name = usernames.get(cid) or dom_by_color_name.get(cname) or cname.title()
        players.append(PlayerInfo(color=canon, name=name, seat_index=idx))
        name_to_color[name.lower()] = canon
        name_to_color[canon] = canon
        name_to_color[cname] = canon

    # Pad cleanly to 4 seats if a bot practice match has fewer than 4 active players
    pad_colors = [c for c in COLORS if c not in used_colors]
    while len(players) < 4:
        idx = len(players)
        canon = pad_colors.pop(0)
        name = f"Seat {idx + 1} (Inactive)"
        players.append(PlayerInfo(color=canon, name=name, seat_index=idx))
        name_to_color[canon] = canon

    if raw_pov_cid is not None and raw_pov_cid in color_id_to_canonical:
        pov_color = color_id_to_canonical[raw_pov_cid]
    elif acct_hint and acct_hint.lower() in name_to_color:
        pov_color = name_to_color[acct_hint.lower()]
    else:
        pov_color = players[0].color

    return (players, color_id_to_canonical, pov_color, name_to_color)


def _compute_colonist_vp(player_state: dict[str, Any]) -> int:
    vp_state = player_state.get("victoryPointsState") or {}
    weights = COLONIST_SCHEMA_MAP["vp_weights"]
    total = 0
    if isinstance(vp_state, dict):
        for k, count in vp_state.items():
            ik = _safe_int(k, None)
            ic = _safe_int(count, 0) or 0
            if ik is None:
                continue
            total += weights.get(ik, 1) * ic
    return total


def _emit_maritime_trades(
    actor: Color,
    turn: int,
    ts_ms: int,
    given_enums: Any,
    recv_enums: Any,
    emit_fn: Any,
) -> None:
    given = _norm_resource_bundle(given_enums)
    recv = _norm_resource_bundle(recv_enums)
    give_items = [(r, n) for r, n in given.items() if n > 0]
    recv_items = [(r, n) for r, n in recv.items() if n > 0]
    if not give_items or not recv_items:
        return

    # Flatten single-resource maritime trades while respecting 2 <= give_count <= 4 schema bound
    recv_list: list[Resource] = []
    for r, n in recv_items:
        recv_list.extend([r] * n)
    give_list: list[Resource] = []
    for r, n in give_items:
        give_list.extend([r] * n)

    if len(give_items) == 1 and len(recv_items) == 1:
        gr, gc = give_items[0]
        rr, rc = recv_items[0]
        if 2 <= gc <= 4:
            emit_fn(
                {
                    "type": "maritime_trade",
                    "turn": turn,
                    "actor": actor,
                    "timestamp_ms": ts_ms,
                    "give_resource": gr,
                    "give_count": gc,
                    "receive_resource": rr,
                    "receive_count": rc,
                }
            )
            return
        if rc > 1 and gc % rc == 0 and 2 <= (gc // rc) <= 4:
            rate = gc // rc
            for _ in range(rc):
                emit_fn(
                    {
                        "type": "maritime_trade",
                        "turn": turn,
                        "actor": actor,
                        "timestamp_ms": ts_ms,
                        "give_resource": gr,
                        "give_count": rate,
                        "receive_resource": rr,
                        "receive_count": 1,
                    }
                )
            return

    # Fallback chunking for multi-resource or batched maritime trades
    num_recv = len(recv_list)
    if num_recv == 0:
        return
    base_rate = max(2, min(4, len(give_list) // num_recv))
    g_idx = 0
    for rr in recv_list:
        gr = give_list[g_idx] if g_idx < len(give_list) else give_list[-1]
        g_idx += base_rate
        emit_fn(
            {
                "type": "maritime_trade",
                "turn": turn,
                "actor": actor,
                "timestamp_ms": ts_ms,
                "give_resource": gr,
                "give_count": base_rate,
                "receive_resource": rr,
                "receive_count": 1,
            }
        )


def _merge_dom_chat_and_winner(
    dom_logs: list[dict[str, Any]],
    events: list[dict[str, Any]],
    seen_chat_dedup: set[tuple[int, str, str]],
    name_to_color: dict[str, Color],
    pov_color: Color,
    default_turn: int,
    game_over_emitted: bool,
    players: list[PlayerInfo],
) -> None:
    for entry in dom_logs:
        if not isinstance(entry, dict):
            continue
        text = str(entry.get("text") or "").strip()
        if not text:
            continue
        turn = _safe_int(entry.get("turn"), default_turn)
        if turn is None or turn < 0:
            turn = default_turn
        ts = _safe_int(entry.get("timestamp_ms"), 0) or 0
        raw_sender = entry.get("player")

        if raw_sender and str(entry.get("kind", "")).lower() == "chat":
            actor = name_to_color.get(str(raw_sender).lower(), _norm_color(raw_sender, fallback=pov_color))
            key = (turn, actor, text.lower())
            if key not in seen_chat_dedup:
                seen_chat_dedup.add(key)
                events.append(
                    {
                        "type": "chat_message",
                        "seq": len(events),
                        "turn": turn,
                        "actor": actor,
                        "timestamp_ms": ts,
                        "text": text,
                    }
                )
            continue

        m_chat = _RE_CHAT.match(text)
        if m_chat:
            sender_name = m_chat.group("player").strip()
            msg_txt = m_chat.group("text").strip()
            actor = name_to_color.get(sender_name.lower())
            if actor is not None:
                key = (turn, actor, msg_txt.lower())
                if key not in seen_chat_dedup:
                    seen_chat_dedup.add(key)
                    events.append(
                        {
                            "type": "chat_message",
                            "seq": len(events),
                            "turn": turn,
                            "actor": actor,
                            "timestamp_ms": ts,
                            "text": msg_txt,
                        }
                    )
                continue

        if not game_over_emitted:
            m_won = _RE_WON.match(text)
            if m_won:
                w_name = m_won.group("player").strip().lower()
                winner = name_to_color.get(w_name, pov_color)
                events.append(
                    {
                        "type": "game_over",
                        "seq": len(events),
                        "turn": max(1, turn),
                        "actor": winner,
                        "timestamp_ms": ts,
                        "winner": winner,
                        "final_vp": {p.color: 0 for p in players},
                    }
                )
                game_over_emitted = True


def _parse_colonist_live_ws(
    payload: dict[str, Any],
    ws_frames: list[dict[str, Any]],
    dom_logs: list[dict[str, Any]],
    meta: dict[str, Any],
) -> MatchTrace:
    ft = COLONIST_SCHEMA_MAP["frame_types"]
    log_types: dict[int, str] = COLONIST_SCHEMA_MAP["game_log_types"]
    free_road_states = set(COLONIST_SCHEMA_MAP["free_road_action_states"])
    heartbeat_id = str(COLONIST_SCHEMA_MAP["heartbeat_id"])

    db_game_id: Optional[str] = None
    snapshot_idx: Optional[int] = None
    snapshot_payload: dict[str, Any] = {}
    for idx, frame in enumerate(ws_frames):
        _, data_type, inner_payload, _ = _unwrap_ws_frame(frame)
        if data_type == ft["meta"] and inner_payload.get("databaseGameId"):
            db_game_id = str(inner_payload["databaseGameId"])
        gs = inner_payload.get("gameState")
        if isinstance(gs, dict):
            if data_type == ft["full_state"]:
                if snapshot_idx is None:
                    snapshot_idx = idx
                    snapshot_payload = inner_payload
            elif snapshot_idx is None and isinstance((gs.get("mapState") or {}).get("tileHexStates"), dict):
                snapshot_idx = idx
                snapshot_payload = inner_payload

    raw_match_id = str(
        meta.get("match_id")
        or meta.get("gameId")
        or payload.get("gameId")
        or db_game_id
        or f"colonist-{int(datetime.now(timezone.utc).timestamp())}"
    )
    if db_game_id and raw_match_id.startswith("game-"):
        raw_match_id = db_game_id

    created_at = str(meta.get("created_at") or datetime.now(timezone.utc).isoformat())
    title = meta.get("title") or f"Colonist Match {raw_match_id}"

    # Snapshot-less live capture (e.g., joined mid-game): return clean trace so analyzer warns honestly
    if snapshot_idx is None:
        players = [PlayerInfo(color=COLORS[i], name=COLORS[i].title(), seat_index=i) for i in range(4)]
        board = build_standard_board_spec()
        pov_color = _norm_color(meta.get("pov_color") or meta.get("youColor"), fallback="red")
        pov_account = str(meta.get("account") or meta.get("youPlayerName") or players[0].name).strip()
        return MatchTrace.model_validate(
            {
                "schema_version": "1.0",
                "match_id": raw_match_id,
                "source": "colonist_dom",
                "created_at": created_at,
                "title": title,
                "pov_color": pov_color,
                "pov_account": pov_account,
                "players": [p.model_dump() for p in players],
                "board": board.model_dump(),
                "events": [],
            }
        )

    state: dict[str, Any] = copy.deepcopy(snapshot_payload["gameState"])
    board, hex_key_to_id, corner_key_to_vid, edge_key_to_eid = _build_live_board_and_maps(
        state.get("mapState") or {},
        state.get("mechanicRobberState") or {},
    )
    players, color_id_to_canonical, pov_color, name_to_color = _build_live_players(
        ws_frames, snapshot_payload, state, meta
    )

    def map_color(raw_cid: Any) -> Optional[Color]:
        ival = _safe_int(raw_cid, None)
        if ival is not None:
            return color_id_to_canonical.get(ival)
        if isinstance(raw_cid, str):
            return name_to_color.get(raw_cid.lower())
        return None

    events: list[dict[str, Any]] = []

    def emit(ev: dict[str, Any]) -> dict[str, Any]:
        ev["seq"] = len(events)
        events.append(ev)
        return ev

    curr0 = state.get("currentState") or {}
    in_setup = (_safe_int(curr0.get("turnState"), 0) or 0) == 0
    current_turn = 0 if in_setup else 1
    turn_rolled = False
    prev_completed_turns = _safe_int(curr0.get("completedTurns"), 0) or 0
    prev_turn_color: Color = map_color(curr0.get("currentTurnPlayerColor")) or players[0].color
    prev_action_state = _safe_int(curr0.get("actionState"), 0) or 0

    setup_settlements: dict[Color, int] = {c: 0 for c in COLORS}
    setup_roads: dict[Color, int] = {c: 0 for c in COLORS}
    setup_pick_count = 0
    active_setup_turn: dict[Color, int] = {}
    seen_log_keys: set[str] = {str(k) for k in (state.get("gameLogState") or {}).keys()}
    seen_chat_keys_idx: set[str] = {str(k) for k in (state.get("gameChatState") or {}).keys()}
    seen_chat_dedup: set[tuple[int, str, str]] = set()
    active_trades: dict[str, dict[str, Any]] = {}
    executed_trade_ids: set[str] = set()
    emitted_trade_responses: set[tuple[str, Color, str]] = set()
    free_roads_left: dict[Color, int] = {c: 0 for c in COLORS}
    pending_dev_play: Optional[dict[str, Any]] = None
    last_move_robber_event: Optional[dict[str, Any]] = None
    game_over_emitted = False

    def flush_pending_dev() -> None:
        nonlocal pending_dev_play
        if pending_dev_play is not None:
            emit(pending_dev_play)
            pending_dev_play = None

    # Emit any pre-existing occupied corners/edges from snapshot (reconnect scenario)
    for cid_k, c in sorted(((state.get("mapState") or {}).get("tileCornerStates") or {}).items(), key=lambda kv: _numeric_sort_key(kv[0])):
        owner = map_color(c.get("owner")) if isinstance(c, dict) else None
        vid = corner_key_to_vid.get(str(cid_k))
        if owner is not None and vid is not None:
            setup_settlements[owner] = min(2, setup_settlements[owner] + 1)
            pick_turn = setup_pick_count
            setup_pick_count += 1
            active_setup_turn[owner] = pick_turn
            current_turn = pick_turn
            emit(
                {
                    "type": "setup_settlement",
                    "turn": pick_turn,
                    "actor": owner,
                    "timestamp_ms": 0,
                    "vertex_id": vid,
                    "round_num": max(1, setup_settlements[owner]),
                }
            )
            if _safe_int(c.get("buildingType"), 1) == 2:
                emit({"type": "build_city", "turn": max(1, setup_pick_count), "actor": owner, "timestamp_ms": 0, "vertex_id": vid})

    for eid_k, e in sorted(((state.get("mapState") or {}).get("tileEdgeStates") or {}).items(), key=lambda kv: _numeric_sort_key(kv[0])):
        owner = map_color(e.get("owner")) if isinstance(e, dict) else None
        eid = edge_key_to_eid.get(str(eid_k))
        if owner is not None and eid is not None:
            setup_roads[owner] = min(2, setup_roads[owner] + 1)
            pick_turn = active_setup_turn.get(owner, max(0, setup_pick_count - 1))
            emit(
                {
                    "type": "setup_road",
                    "turn": pick_turn,
                    "actor": owner,
                    "timestamp_ms": 0,
                    "edge_id": eid,
                    "round_num": max(1, setup_roads[owner]),
                }
            )

    def _emit_game_over(
        ts_ms: int,
        end_game_state: Optional[dict[str, Any]] = None,
        explicit_winner: Optional[Color] = None,
    ) -> None:
        nonlocal game_over_emitted
        if game_over_emitted:
            return
        final_vp: dict[Color, int] = {p.color: 0 for p in players}
        for ck, ps in (state.get("playerStates") or {}).items():
            cc = map_color(ck)
            if cc is not None and isinstance(ps, dict):
                final_vp[cc] = _compute_colonist_vp(ps)

        resolved_winner = explicit_winner
        if isinstance(end_game_state, dict):
            end_players = end_game_state.get("players")
            if isinstance(end_players, dict):
                for ck, pdata in end_players.items():
                    if not isinstance(pdata, dict):
                        continue
                    cc = map_color(pdata.get("color", ck))
                    if cc is None:
                        continue
                    raw_vps = pdata.get("victoryPoints")
                    if isinstance(raw_vps, dict):
                        revealed_vp = _compute_colonist_vp({"victoryPointsState": raw_vps})
                        final_vp[cc] = max(final_vp[cc], revealed_vp)
                    if resolved_winner is None and (
                        pdata.get("winningPlayer") is True
                        or _safe_int(pdata.get("rank"), None) == 1
                    ):
                        resolved_winner = cc
            if resolved_winner is None and end_game_state.get("winner") is not None:
                resolved_winner = map_color(end_game_state.get("winner"))

        winner = resolved_winner or max(final_vp, key=lambda c: final_vp[c])
        emit(
            {
                "type": "game_over",
                "turn": max(1, current_turn),
                "actor": winner,
                "timestamp_ms": ts_ms,
                "winner": winner,
                "final_vp": final_vp,
            }
        )
        game_over_emitted = True

    def _match_active_trade_id(
        creator: Color,
        partner: Color,
        give: dict[Resource, int],
        receive: dict[Resource, int],
    ) -> Optional[str]:
        for tid, info in active_trades.items():
            if tid in executed_trade_ids:
                continue
            if info["proposer"] == creator and info["give"] == give and info["receive"] == receive:
                return tid
            if info["proposer"] == partner and info["give"] == receive and info["receive"] == give:
                return tid
        return None

    for frame in ws_frames[snapshot_idx + 1 :]:
        top_id, data_type, inner_payload, ts_ms = _unwrap_ws_frame(frame)
        if top_id == heartbeat_id:
            continue
        if data_type == ft["full_state"] and isinstance(inner_payload.get("gameState"), dict):
            _deep_merge(state, inner_payload["gameState"])
            continue
        if data_type != ft["diff"] or not isinstance(inner_payload.get("diff"), dict):
            if not game_over_emitted and isinstance(inner_payload.get("endGameState"), dict):
                _emit_game_over(ts_ms, end_game_state=inner_payload["endGameState"])
            continue

        diff = inner_payload["diff"]

        # 1. Snapshot pre-diff state
        prev_map = state.get("mapState") or {}
        prev_corners = {
            str(k): (v.get("owner"), v.get("buildingType"))
            for k, v in (prev_map.get("tileCornerStates") or {}).items()
            if isinstance(v, dict)
        }
        prev_edges = {
            str(k): v.get("owner")
            for k, v in (prev_map.get("tileEdgeStates") or {}).items()
            if isinstance(v, dict)
        }
        prev_robber_key = str((state.get("mechanicRobberState") or {}).get("locationTileIndex"))
        prev_dice = dict(state.get("diceState") or {})
        prev_hand_lens: dict[Color, int] = {}
        for ck, ps in (state.get("playerStates") or {}).items():
            cc = map_color(ck)
            if cc is not None and isinstance(ps, dict):
                prev_hand_lens[cc] = len(((ps.get("resourceCards") or {}).get("cards") or []))
        prev_dev_players = (state.get("mechanicDevelopmentCardsState") or {}).get("players") or {}
        prev_dev_counts = {
            str(ck): len(((pv.get("developmentCards") or {}).get("cards") or []))
            for ck, pv in prev_dev_players.items()
            if isinstance(pv, dict)
        }
        prev_action = prev_action_state

        # 2. Merge diff in place
        _deep_merge(state, diff)

        # 3. Read updated turn/phase state
        curr_state = state.get("currentState") or {}
        new_turn_state = _safe_int(curr_state.get("turnState"), 0) or 0
        new_completed_turns = _safe_int(curr_state.get("completedTurns"), prev_completed_turns) or 0
        new_turn_color = map_color(curr_state.get("currentTurnPlayerColor")) or prev_turn_color
        new_action_state = _safe_int(curr_state.get("actionState"), prev_action_state) or 0

        # 4. Collect new gameLogState entries sorted numerically
        raw_new_logs = diff.get("gameLogState") if isinstance(diff.get("gameLogState"), dict) else {}
        new_logs: list[tuple[str, dict[str, Any]]] = []
        for lk, lv in sorted(raw_new_logs.items(), key=lambda kv: _numeric_sort_key(kv[0])):
            lks = str(lk)
            if lks in seen_log_keys or not isinstance(lv, dict):
                continue
            seen_log_keys.add(lks)
            new_logs.append((lks, lv))

        has_roll_log = any(
            isinstance(lv.get("text"), dict) and _safe_int(lv["text"].get("type"), None) == 10
            for _, lv in new_logs
        )

        # 4.5. Emit setup pieces BEFORE phase transition so the final setup road
        # arriving in the same diff as turnState=1 is never mis-classified as paid build_road.
        emitted_setup_corners: set[str] = set()
        emitted_setup_edges: set[str] = set()
        diff_map = diff.get("mapState") if isinstance(diff.get("mapState"), dict) else {}
        curr_map = state.get("mapState") or {}
        if in_setup:
            for cid_k in sorted((diff_map.get("tileCornerStates") or {}).keys(), key=_numeric_sort_key):
                ck_str = str(cid_k)
                curr_c = (curr_map.get("tileCornerStates") or {}).get(cid_k)
                if not isinstance(curr_c, dict):
                    continue
                prev_owner_raw, _ = prev_corners.get(ck_str, (None, None))
                prev_owner = map_color(prev_owner_raw)
                curr_owner = map_color(curr_c.get("owner"))
                vid = corner_key_to_vid.get(ck_str)
                if curr_owner is None or vid is None or prev_owner is not None:
                    continue
                if setup_settlements[curr_owner] < 2:
                    setup_settlements[curr_owner] += 1
                    pick_turn = setup_pick_count
                    setup_pick_count += 1
                    active_setup_turn[curr_owner] = pick_turn
                    current_turn = pick_turn
                    emit(
                        {
                            "type": "setup_settlement",
                            "turn": pick_turn,
                            "actor": curr_owner,
                            "timestamp_ms": ts_ms,
                            "vertex_id": vid,
                            "round_num": setup_settlements[curr_owner],
                        }
                    )
                    emitted_setup_corners.add(ck_str)

            for eid_k in sorted((diff_map.get("tileEdgeStates") or {}).keys(), key=_numeric_sort_key):
                ek_str = str(eid_k)
                curr_e = (curr_map.get("tileEdgeStates") or {}).get(eid_k)
                if not isinstance(curr_e, dict):
                    continue
                prev_owner = map_color(prev_edges.get(ek_str))
                curr_owner = map_color(curr_e.get("owner"))
                eid = edge_key_to_eid.get(ek_str)
                if curr_owner is None or eid is None or prev_owner is not None:
                    continue
                if setup_roads[curr_owner] < 2:
                    setup_roads[curr_owner] += 1
                    pick_turn = active_setup_turn.get(curr_owner, max(0, setup_pick_count - 1))
                    current_turn = pick_turn
                    emit(
                        {
                            "type": "setup_road",
                            "turn": pick_turn,
                            "actor": curr_owner,
                            "timestamp_ms": ts_ms,
                            "edge_id": eid,
                            "round_num": setup_roads[curr_owner],
                        }
                    )
                    emitted_setup_edges.add(ek_str)

        # 5. Handle phase/turn transitions before emitting main-phase events
        if in_setup and (new_turn_state >= 1 or has_roll_log):
            in_setup = False
            current_turn = max(1, setup_pick_count)
            turn_rolled = False
            prev_completed_turns = new_completed_turns
            prev_turn_color = new_turn_color
        elif not in_setup:
            if not turn_rolled:
                prev_turn_color = new_turn_color
            if new_completed_turns > prev_completed_turns or (new_turn_color != prev_turn_color and turn_rolled):
                flush_pending_dev()
                if current_turn >= 1:
                    emit(
                        {
                            "type": "end_turn",
                            "turn": current_turn,
                            "actor": prev_turn_color,
                            "timestamp_ms": ts_ms,
                        }
                    )
                current_turn += 1
                turn_rolled = False
                last_move_robber_event = None
                prev_completed_turns = new_completed_turns
                prev_turn_color = new_turn_color

        # 6. Process new gameLogState entries
        robber_log_actor: Optional[Color] = None
        diff_steal_indices: list[int] = []
        diff_steal_revealed = False
        diff_steal_victim: Optional[Color] = None
        diff_winner_color: Optional[Color] = None

        for _, lv in new_logs:
            txt = lv.get("text")
            if not isinstance(txt, dict):
                continue
            ltype_num = _safe_int(txt.get("type"), None)
            if ltype_num is None:
                continue
            ltype = log_types.get(ltype_num)
            actor = map_color(txt.get("playerColor", lv.get("from"))) or new_turn_color

            if ltype == "roll":
                if in_setup:
                    in_setup = False
                    current_turn = max(1, setup_pick_count)
                if not turn_rolled:
                    d1 = _safe_int(txt.get("firstDice", txt.get("dice1")), 3) or 3
                    d2 = _safe_int(txt.get("secondDice", txt.get("dice2")), 3) or 3
                    d1 = max(1, min(6, d1))
                    d2 = max(1, min(6, d2))
                    emit(
                        {
                            "type": "roll_dice",
                            "turn": max(1, current_turn),
                            "actor": actor,
                            "timestamp_ms": ts_ms,
                            "die1": d1,
                            "die2": d2,
                            "total": d1 + d2,
                        }
                    )
                    prev_turn_color = actor
                    turn_rolled = True

            elif ltype == "move_robber":
                robber_log_actor = actor

            elif ltype == "discard":
                cards = _norm_resource_bundle(txt.get("cardEnums"))
                if sum(cards.values()) > 0:
                    emit(
                        {
                            "type": "discard",
                            "turn": max(1, current_turn),
                            "actor": actor,
                            "timestamp_ms": ts_ms,
                            "cards": cards,
                        }
                    )

            elif ltype == "steal_pov_thief":
                victim = map_color(txt.get("playerColor")) or prev_turn_color
                card_enums = txt.get("cardEnums") or []
                res = _norm_resource(card_enums[0]) if card_enums else None
                ev = emit(
                    {
                        "type": "steal",
                        "turn": max(1, current_turn),
                        "actor": pov_color,
                        "timestamp_ms": ts_ms,
                        "victim": victim,
                        "resource": res,
                    }
                )
                diff_steal_indices.append(ev["seq"])
                diff_steal_revealed = True
                diff_steal_victim = victim
                if last_move_robber_event is not None and last_move_robber_event.get("turn") == max(1, current_turn):
                    if last_move_robber_event.get("victim") is None:
                        last_move_robber_event["victim"] = victim

            elif ltype == "steal_pov_victim":
                thief = map_color(txt.get("playerColor")) or new_turn_color
                card_enums = txt.get("cardEnums") or []
                res = _norm_resource(card_enums[0]) if card_enums else None
                ev = emit(
                    {
                        "type": "steal",
                        "turn": max(1, current_turn),
                        "actor": thief,
                        "timestamp_ms": ts_ms,
                        "victim": pov_color,
                        "resource": res,
                    }
                )
                diff_steal_indices.append(ev["seq"])
                diff_steal_revealed = True
                diff_steal_victim = pov_color
                if last_move_robber_event is not None and last_move_robber_event.get("turn") == max(1, current_turn):
                    if last_move_robber_event.get("victim") is None:
                        last_move_robber_event["victim"] = pov_color

            elif ltype == "steal_hidden":
                if diff_steal_revealed:
                    continue
                thief = map_color(txt.get("playerColorThief")) or new_turn_color
                victim = map_color(txt.get("playerColorVictim")) or prev_turn_color
                ev = emit(
                    {
                        "type": "steal",
                        "turn": max(1, current_turn),
                        "actor": thief,
                        "timestamp_ms": ts_ms,
                        "victim": victim,
                        "resource": None,
                    }
                )
                diff_steal_indices.append(ev["seq"])
                diff_steal_victim = victim
                if last_move_robber_event is not None and last_move_robber_event.get("turn") == max(1, current_turn):
                    if last_move_robber_event.get("victim") is None:
                        last_move_robber_event["victim"] = victim

            elif ltype == "buy_dev":
                raw_ck = str(txt.get("playerColor", lv.get("from", "")))
                dev_players = (state.get("mechanicDevelopmentCardsState") or {}).get("players") or {}
                cards_list = ((dev_players.get(raw_ck) or {}).get("developmentCards") or {}).get("cards") or []
                card_type: Optional[DevCardType] = None
                if len(cards_list) > prev_dev_counts.get(raw_ck, 0) and cards_list:
                    card_type = _norm_dev_card(cards_list[-1])
                emit(
                    {
                        "type": "buy_dev_card",
                        "turn": max(1, current_turn),
                        "actor": actor,
                        "timestamp_ms": ts_ms,
                        "card": card_type,
                    }
                )

            elif ltype == "play_dev":
                card = _norm_dev_card(txt.get("cardEnum")) or "knight"
                if card == "knight":
                    emit(
                        {
                            "type": "play_dev_card",
                            "turn": max(1, current_turn),
                            "actor": actor,
                            "timestamp_ms": ts_ms,
                            "card": "knight",
                        }
                    )
                elif card == "road_building":
                    free_roads_left[actor] = 2
                    emit(
                        {
                            "type": "play_dev_card",
                            "turn": max(1, current_turn),
                            "actor": actor,
                            "timestamp_ms": ts_ms,
                            "card": "road_building",
                        }
                    )
                elif card in ("year_of_plenty", "monopoly"):
                    flush_pending_dev()
                    pending_dev_play = {
                        "type": "play_dev_card",
                        "turn": max(1, current_turn),
                        "actor": actor,
                        "timestamp_ms": ts_ms,
                        "card": card,
                    }
                else:
                    emit(
                        {
                            "type": "play_dev_card",
                            "turn": max(1, current_turn),
                            "actor": actor,
                            "timestamp_ms": ts_ms,
                            "card": "vp",
                        }
                    )

            elif ltype == "yop_cards":
                taken = [r for x in (txt.get("cardEnums") or []) if (r := _norm_resource(x)) is not None]
                if pending_dev_play is not None and pending_dev_play.get("card") == "year_of_plenty" and pending_dev_play.get("actor") == actor:
                    pending_dev_play["resources_taken"] = taken or None
                    flush_pending_dev()
                else:
                    emit(
                        {
                            "type": "play_dev_card",
                            "turn": max(1, current_turn),
                            "actor": actor,
                            "timestamp_ms": ts_ms,
                            "card": "year_of_plenty",
                            "resources_taken": taken or None,
                        }
                    )

            elif ltype == "monopoly":
                m_res = _norm_resource(txt.get("cardEnum"))
                gains: dict[Color, int] = {}
                for ck, ps in (state.get("playerStates") or {}).items():
                    cc = map_color(ck)
                    if cc is None or cc == actor or not isinstance(ps, dict):
                        continue
                    curr_len = len(((ps.get("resourceCards") or {}).get("cards") or []))
                    drop = prev_hand_lens.get(cc, curr_len) - curr_len
                    if drop > 0:
                        gains[cc] = drop
                if pending_dev_play is not None and pending_dev_play.get("card") == "monopoly" and pending_dev_play.get("actor") == actor:
                    pending_dev_play["monopoly_resource"] = m_res
                    pending_dev_play["monopoly_gains"] = gains or None
                    flush_pending_dev()
                else:
                    emit(
                        {
                            "type": "play_dev_card",
                            "turn": max(1, current_turn),
                            "actor": actor,
                            "timestamp_ms": ts_ms,
                            "card": "monopoly",
                            "monopoly_resource": m_res,
                            "monopoly_gains": gains or None,
                        }
                    )

            elif ltype == "maritime_trade":
                _emit_maritime_trades(
                    actor=actor,
                    turn=max(1, current_turn),
                    ts_ms=ts_ms,
                    given_enums=txt.get("givenCardEnums"),
                    recv_enums=txt.get("receivedCardEnums"),
                    emit_fn=emit,
                )

            elif ltype == "trade_execute":
                creator = map_color(txt.get("playerColor")) or actor
                partner = map_color(txt.get("acceptingPlayerColor")) or prev_turn_color
                give = _norm_resource_bundle(txt.get("givenCardEnums"))
                receive = _norm_resource_bundle(txt.get("receivedCardEnums"))
                matched_tid = _match_active_trade_id(creator, partner, give, receive)
                tid = matched_tid or f"tr-{len(events)}"
                executed_trade_ids.add(tid)
                emit(
                    {
                        "type": "trade_execute",
                        "turn": max(1, current_turn),
                        "actor": creator,
                        "timestamp_ms": ts_ms,
                        "trade_id": tid,
                        "partner": partner,
                        "give": give,
                        "receive": receive,
                    }
                )

            elif ltype == "game_winner":
                diff_winner_color = map_color(txt.get("playerColor", lv.get("from")))

        # 7. Dice fallback if no type=10 log appeared in this diff
        if not turn_rolled and isinstance(diff.get("diceState"), dict):
            ds = state.get("diceState") or {}
            d1 = _safe_int(ds.get("dice1"), None)
            d2 = _safe_int(ds.get("dice2"), None)
            if ds.get("diceThrown") is True and d1 is not None and d2 is not None:
                dice_changed = (
                    prev_dice.get("diceThrown") is not True
                    or (d1, d2) != (prev_dice.get("dice1"), prev_dice.get("dice2"))
                )
                if dice_changed:
                    if in_setup:
                        in_setup = False
                        current_turn = max(1, setup_pick_count)
                    d1 = max(1, min(6, d1))
                    d2 = max(1, min(6, d2))
                    emit(
                        {
                            "type": "roll_dice",
                            "turn": max(1, current_turn),
                            "actor": new_turn_color,
                            "timestamp_ms": ts_ms,
                            "die1": d1,
                            "die2": d2,
                            "total": d1 + d2,
                        }
                    )
                    prev_turn_color = new_turn_color
                    turn_rolled = True

        # 8. Robber movement diff (ensure move_robber precedes any steal from this same diff)
        curr_robber_key = str((state.get("mechanicRobberState") or {}).get("locationTileIndex"))
        if curr_robber_key != prev_robber_key and curr_robber_key in hex_key_to_id:
            rob_ev: dict[str, Any] = {
                "type": "move_robber",
                "seq": len(events),
                "turn": max(1, current_turn),
                "actor": robber_log_actor or new_turn_color,
                "timestamp_ms": ts_ms,
                "hex_id": hex_key_to_id[curr_robber_key],
                "victim": diff_steal_victim,
            }
            if diff_steal_indices:
                insert_at = min(diff_steal_indices)
                events.insert(insert_at, rob_ev)
                for i in range(insert_at, len(events)):
                    events[i]["seq"] = i
            else:
                events.append(rob_ev)
            last_move_robber_event = rob_ev

        # 9. Board piece diffs (corners & edges — setup pieces already handled in Step 4.5)
        for cid_k in sorted((diff_map.get("tileCornerStates") or {}).keys(), key=_numeric_sort_key):
            ck_str = str(cid_k)
            if ck_str in emitted_setup_corners:
                continue
            curr_c = (curr_map.get("tileCornerStates") or {}).get(cid_k)
            if not isinstance(curr_c, dict):
                continue
            prev_owner_raw, prev_btype = prev_corners.get(ck_str, (None, None))
            prev_owner = map_color(prev_owner_raw)
            curr_owner = map_color(curr_c.get("owner"))
            curr_btype = _safe_int(curr_c.get("buildingType"), None)
            vid = corner_key_to_vid.get(ck_str)
            if curr_owner is None or vid is None:
                continue
            if prev_owner is None:
                emit(
                    {
                        "type": "build_settlement",
                        "turn": max(1, current_turn),
                        "actor": curr_owner,
                        "timestamp_ms": ts_ms,
                        "vertex_id": vid,
                    }
                )
            elif _safe_int(prev_btype, None) == 1 and curr_btype == 2:
                emit(
                    {
                        "type": "build_city",
                        "turn": max(1, current_turn),
                        "actor": curr_owner,
                        "timestamp_ms": ts_ms,
                        "vertex_id": vid,
                    }
                )

        for eid_k in sorted((diff_map.get("tileEdgeStates") or {}).keys(), key=_numeric_sort_key):
            ek_str = str(eid_k)
            if ek_str in emitted_setup_edges:
                continue
            curr_e = (curr_map.get("tileEdgeStates") or {}).get(eid_k)
            if not isinstance(curr_e, dict):
                continue
            prev_owner = map_color(prev_edges.get(ek_str))
            curr_owner = map_color(curr_e.get("owner"))
            eid = edge_key_to_eid.get(ek_str)
            if curr_owner is None or eid is None or prev_owner is not None:
                continue
            is_free = (prev_action in free_road_states) or (free_roads_left[curr_owner] > 0)
            if free_roads_left[curr_owner] > 0:
                free_roads_left[curr_owner] -= 1
            emit(
                {
                    "type": "build_road",
                    "turn": max(1, current_turn),
                    "actor": curr_owner,
                    "timestamp_ms": ts_ms,
                    "edge_id": eid,
                    "free": is_free,
                }
            )

        # 10. Trade offer & response diffs
        diff_trade = diff.get("tradeState") if isinstance(diff.get("tradeState"), dict) else {}
        diff_active = diff_trade.get("activeOffers") if isinstance(diff_trade.get("activeOffers"), dict) else {}
        state_active = (state.get("tradeState") or {}).get("activeOffers") or {}
        for tid_raw, offer_patch in diff_active.items():
            tid = str(tid_raw)
            if offer_patch is None:
                tracked = active_trades.pop(tid, None)
                if tracked is not None and tid not in executed_trade_ids:
                    emit(
                        {
                            "type": "trade_cancel",
                            "turn": max(1, current_turn),
                            "actor": tracked["proposer"],
                            "timestamp_ms": ts_ms,
                            "trade_id": tid,
                        }
                    )
                continue

            merged_offer = state_active.get(tid_raw)
            if not isinstance(merged_offer, dict):
                continue

            if tid not in active_trades:
                creator = map_color(merged_offer.get("creator")) or new_turn_color
                counter_of_raw = merged_offer.get("counterOfferInResponseToTradeId")
                counter_of = str(counter_of_raw) if counter_of_raw is not None else None
                if counter_of and creator != new_turn_color:
                    give = _norm_resource_bundle(merged_offer.get("wantedResources"))
                    receive = _norm_resource_bundle(merged_offer.get("offeredResources"))
                else:
                    give = _norm_resource_bundle(merged_offer.get("offeredResources"))
                    receive = _norm_resource_bundle(merged_offer.get("wantedResources"))
                if sum(give.values()) > 0 or sum(receive.values()) > 0:
                    targets = [
                        c
                        for ck in (merged_offer.get("playerResponses") or {})
                        if (c := map_color(ck)) is not None and c != creator
                    ]
                    active_trades[tid] = {
                        "proposer": creator,
                        "give": give,
                        "receive": receive,
                        "counter_of": counter_of,
                    }
                    emit(
                        {
                            "type": "trade_offer",
                            "turn": max(1, current_turn),
                            "actor": creator,
                            "timestamp_ms": ts_ms,
                            "trade_id": tid,
                            "give": give,
                            "receive": receive,
                            "target_players": targets,
                            "counter_of": counter_of,
                        }
                    )
                    if counter_of and (counter_of, creator, "counter") not in emitted_trade_responses:
                        emitted_trade_responses.add((counter_of, creator, "counter"))
                        emit(
                            {
                                "type": "trade_response",
                                "turn": max(1, current_turn),
                                "actor": creator,
                                "timestamp_ms": ts_ms,
                                "trade_id": counter_of,
                                "response": "counter",
                            }
                        )

            patch_resps = offer_patch.get("playerResponses") if isinstance(offer_patch, dict) else None
            if isinstance(patch_resps, dict):
                for rk, status in patch_resps.items():
                    responder = map_color(rk)
                    status_i = _safe_int(status, None)
                    resp_str = "accept" if status_i == 1 else ("decline" if status_i in (2, 3) else None)
                    if responder is not None and resp_str is not None and (tid, responder, resp_str) not in emitted_trade_responses:
                        emitted_trade_responses.add((tid, responder, resp_str))
                        emit(
                            {
                                "type": "trade_response",
                                "turn": max(1, current_turn),
                                "actor": responder,
                                "timestamp_ms": ts_ms,
                                "trade_id": tid,
                                "response": resp_str,
                            }
                        )

        # 11. Chat diffs
        diff_chat = diff.get("gameChatState") if isinstance(diff.get("gameChatState"), dict) else {}
        for chat_k, entry in sorted(diff_chat.items(), key=lambda kv: _numeric_sort_key(kv[0])):
            cks = str(chat_k)
            if cks in seen_chat_keys_idx or not isinstance(entry, dict):
                continue
            seen_chat_keys_idx.add(cks)
            text_obj = entry.get("text") if isinstance(entry.get("text"), dict) else {}
            msg = str(text_obj.get("message") or entry.get("message") or "").strip()
            sender = map_color(text_obj.get("from", entry.get("from")))
            if msg and sender is not None:
                seen_chat_dedup.add((current_turn, sender, msg.lower()))
                emit(
                    {
                        "type": "chat_message",
                        "turn": current_turn,
                        "actor": sender,
                        "timestamp_ms": ts_ms,
                        "text": msg,
                    }
                )

        # 12. Game Over detection
        end_state = diff.get("endGameState") if isinstance(diff.get("endGameState"), dict) else None
        if not game_over_emitted and (
            end_state is not None or diff_winner_color is not None or new_turn_state == 3
        ):
            _emit_game_over(
                ts_ms,
                end_game_state=end_state,
                explicit_winner=diff_winner_color,
            )

        prev_action_state = new_action_state

    flush_pending_dev()
    _merge_dom_chat_and_winner(
        dom_logs=dom_logs,
        events=events,
        seen_chat_dedup=seen_chat_dedup,
        name_to_color=name_to_color,
        pov_color=pov_color,
        default_turn=current_turn,
        game_over_emitted=game_over_emitted,
        players=players,
    )

    # Renumber sequentially preserving causal order
    for i, e in enumerate(events):
        e["seq"] = i

    has_ws_gameplay = any(
        e["type"] in ("setup_settlement", "roll_dice", "build_settlement", "build_road", "build_city")
        for e in events
    )
    source = "colonist_ws" if has_ws_gameplay else "colonist_dom"
    pov_player = next((p for p in players if p.color == pov_color), players[0])
    raw_account = str(meta.get("account") or meta.get("youPlayerName") or "").strip()
    pov_account = raw_account if raw_account else pov_player.name

    return MatchTrace.model_validate(
        {
            "schema_version": "1.0",
            "match_id": raw_match_id,
            "source": source,
            "created_at": created_at,
            "title": title,
            "pov_color": pov_color,
            "pov_account": pov_account,
            "players": [p.model_dump() for p in players],
            "board": board.model_dump(),
            "events": events,
        }
    )


def _build_board_from_snapshot(snap: dict[str, Any]) -> BoardSpec:
    tiles_raw = snap.get("tiles") or snap.get("hexes") or []
    if len(tiles_raw) != 19:
        return build_standard_board_spec()

    hexes: list[HexSpec] = []
    robber_hex = 9
    for idx, t in enumerate(tiles_raw):
        q = int(t.get("q", t.get("x", 0)))
        r = int(t.get("r", t.get("y", 0)))
        raw_terr = t.get("terrain", t.get("type", 0))
        terr: Terrain = COLONIST_SCHEMA_MAP["tile_type_to_terrain"].get(
            raw_terr.lower() if isinstance(raw_terr, str) else raw_terr,
            "desert",
        )
        num = t.get("number", t.get("diceNumber"))
        num_int = int(num) if (num is not None and terr != "desert" and 2 <= int(num) <= 12) else None
        if terr == "desert":
            robber_hex = idx
        hexes.append(HexSpec(id=int(t.get("id", idx)), q=q, r=r, terrain=terr, number=num_int))

    temp_spec = BoardSpec(hexes=hexes, ports=[], initial_robber_hex=robber_hex)
    graph = BoardGraph(temp_spec)
    ports: list[PortSpec] = []
    ports_raw = snap.get("ports") or []
    if len(ports_raw) == 9:
        for idx, p in enumerate(ports_raw):
            raw_pt = p.get("port_type", p.get("type", "3:1"))
            pt: PortType = COLONIST_SCHEMA_MAP["port_type_map"].get(
                raw_pt.lower() if isinstance(raw_pt, str) else raw_pt, "3:1"
            )
            verts = p.get("vertices")
            if verts and len(verts) == 2:
                v1, v2 = int(verts[0]), int(verts[1])
                eid = graph.vertices_to_edge.get((v1, v2), int(p.get("edge_id", graph.coastal_edges[idx])))
                ports.append(PortSpec(id=idx, edge_id=eid, vertices=(v1, v2), port_type=pt))
            else:
                eid = int(p.get("edge_id", graph.coastal_edges[idx % len(graph.coastal_edges)]))
                v1, v2 = graph.edge_to_vertices.get(eid, (0, 1))
                ports.append(PortSpec(id=idx, edge_id=eid, vertices=(v1, v2), port_type=pt))
    else:
        ports = list(graph.ports)

    if "robber_hex" in snap and snap["robber_hex"] is not None:
        robber_hex = int(snap["robber_hex"])

    return BoardSpec(hexes=hexes, ports=ports, initial_robber_hex=robber_hex)


def parse_colonist_raw(payload: dict[str, Any]) -> MatchTrace:
    """Parse raw Colonist extension capture JSON into canonical MatchTrace v1."""
    meta = payload.get("metadata") or {}
    ws_frames: list[dict[str, Any]] = payload.get("ws_frames") or []
    dom_logs: list[dict[str, Any]] = payload.get("dom_logs") or []

    # Dispatch real Colonist.io 2026 MessagePack state-diff captures automatically
    if _is_live_colonist_ws(ws_frames):
        return _parse_colonist_live_ws(payload, ws_frames, dom_logs, meta)

    match_id = str(
        meta.get("match_id")
        or meta.get("gameId")
        or payload.get("gameId")
        or f"colonist-{int(datetime.now(timezone.utc).timestamp())}"
    )
    created_at = str(meta.get("created_at") or datetime.now(timezone.utc).isoformat())
    title = meta.get("title") or f"Colonist Match {match_id}"

    # Extract board & players from snapshot frame (if present) or metadata
    snapshot: dict[str, Any] = {}
    for frame in ws_frames:
        f_type = str(frame.get("type") or frame.get("kind") or "").lower()
        body = frame.get("payload") if isinstance(frame.get("payload"), dict) else frame
        if f_type in ("snapshot", "initial_state", "game_init") or "tiles" in body or "hexes" in body:
            snapshot = body
            break

    board = _build_board_from_snapshot(snapshot)

    raw_players = snapshot.get("players") or meta.get("players") or []
    players: list[PlayerInfo] = []
    name_to_color: dict[str, Color] = {}
    for idx in range(4):
        if idx < len(raw_players):
            rp = raw_players[idx]
            color = _norm_color(rp.get("color"), fallback=COLORS[idx])
            name = str(rp.get("name") or rp.get("username") or color.title())
            seat = int(rp.get("seat_index", rp.get("seat", idx)))
        else:
            color = COLORS[idx]
            name = color.title()
            seat = idx
        players.append(PlayerInfo(color=color, name=name, seat_index=seat))
        name_to_color[name.lower()] = color
        name_to_color[color] = color

    pov_color = _norm_color(meta.get("pov_color") or meta.get("youColor"), fallback=players[0].color)
    you_name = str(meta.get("youPlayerName") or "").lower()
    if you_name and you_name in name_to_color:
        pov_color = name_to_color[you_name]

    events: list[dict[str, Any]] = []
    seq = 0
    seen_chat_keys: set[tuple[int, str, str]] = set()

    for frame in ws_frames:
        f_type = str(frame.get("type") or frame.get("kind") or "").lower()
        body = frame.get("payload") if isinstance(frame.get("payload"), dict) else frame
        if f_type in ("snapshot", "initial_state", "game_init"):
            continue

        turn = int(body.get("turn", frame.get("turn", 0)))
        ts = int(body.get("timestamp_ms", frame.get("timestamp_ms", 0)))
        actor = _norm_color(body.get("actor", body.get("color", body.get("player"))), fallback=pov_color)

        if f_type in ("event", "canonical") and isinstance(body.get("event"), dict):
            ev_copy = dict(body["event"])
            ev_copy.setdefault("seq", seq)
            ev_copy.setdefault("turn", turn)
            ev_copy.setdefault("actor", actor)
            ev_copy.setdefault("timestamp_ms", ts)
            events.append(ev_copy)
            seq += 1
            continue

        mapped: Optional[dict[str, Any]] = None
        if f_type == "setup_settlement":
            mapped = {
                "type": "setup_settlement",
                "vertex_id": int(body["vertex_id"]),
                "round_num": int(body.get("round_num", 1)),
            }
        elif f_type == "setup_road":
            mapped = {
                "type": "setup_road",
                "edge_id": int(body["edge_id"]),
                "round_num": int(body.get("round_num", 1)),
            }
        elif f_type == "roll_dice":
            d1 = int(body.get("die1", 3))
            d2 = int(body.get("die2", 3))
            total = int(body.get("total", d1 + d2))
            mapped = {"type": "roll_dice", "die1": d1, "die2": d2, "total": total}
        elif f_type == "discard":
            mapped = {"type": "discard", "cards": _norm_resource_bundle(body.get("cards"))}
        elif f_type == "move_robber":
            vic = body.get("victim")
            mapped = {
                "type": "move_robber",
                "hex_id": int(body.get("hex_id", body.get("tile_id", 9))),
                "victim": _norm_color(vic) if vic is not None else None,
            }
        elif f_type == "steal":
            mapped = {
                "type": "steal",
                "victim": _norm_color(body.get("victim")),
                "resource": _norm_resource(body.get("resource")),
            }
        elif f_type == "build_road":
            mapped = {
                "type": "build_road",
                "edge_id": int(body["edge_id"]),
                "free": bool(body.get("free", False)),
            }
        elif f_type == "build_settlement":
            mapped = {"type": "build_settlement", "vertex_id": int(body["vertex_id"])}
        elif f_type == "build_city":
            mapped = {"type": "build_city", "vertex_id": int(body["vertex_id"])}
        elif f_type == "buy_dev_card":
            mapped = {"type": "buy_dev_card", "card": _norm_dev_card(body.get("card"))}
        elif f_type == "play_dev_card":
            card = _norm_dev_card(body.get("card")) or "knight"
            mapped = {
                "type": "play_dev_card",
                "card": card,
                "resources_taken": [
                    r for x in (body.get("resources_taken") or []) if (r := _norm_resource(x)) is not None
                ] or None,
                "monopoly_resource": _norm_resource(body.get("monopoly_resource")),
                "monopoly_gains": {
                    _norm_color(k): int(v) for k, v in (body.get("monopoly_gains") or {}).items()
                } or None,
            }
        elif f_type == "maritime_trade":
            gr = _norm_resource(body.get("give_resource")) or "wood"
            rr = _norm_resource(body.get("receive_resource")) or "wheat"
            mapped = {
                "type": "maritime_trade",
                "give_resource": gr,
                "give_count": int(body.get("give_count", 4)),
                "receive_resource": rr,
                "receive_count": int(body.get("receive_count", 1)),
            }
        elif f_type == "trade_offer":
            mapped = {
                "type": "trade_offer",
                "trade_id": str(body.get("trade_id", f"t-{seq}")),
                "give": _norm_resource_bundle(body.get("give")),
                "receive": _norm_resource_bundle(body.get("receive")),
                "target_players": [_norm_color(c) for c in (body.get("target_players") or [])],
                "counter_of": body.get("counter_of"),
            }
        elif f_type == "trade_response":
            resp = str(body.get("response", "decline")).lower()
            if resp not in ("accept", "decline", "counter"):
                resp = "decline"
            mapped = {
                "type": "trade_response",
                "trade_id": str(body.get("trade_id", "")),
                "response": resp,
            }
        elif f_type == "trade_execute":
            mapped = {
                "type": "trade_execute",
                "trade_id": str(body.get("trade_id", f"t-{seq}")),
                "partner": _norm_color(body.get("partner")),
                "give": _norm_resource_bundle(body.get("give")),
                "receive": _norm_resource_bundle(body.get("receive")),
            }
        elif f_type == "trade_cancel":
            mapped = {"type": "trade_cancel", "trade_id": str(body.get("trade_id", ""))}
        elif f_type == "chat_message":
            txt = str(body.get("text", "")).strip()
            if txt:
                key = (turn, actor, txt.lower())
                seen_chat_keys.add(key)
                mapped = {"type": "chat_message", "text": txt}
        elif f_type == "end_turn":
            mapped = {"type": "end_turn"}
        elif f_type == "game_over":
            mapped = {
                "type": "game_over",
                "winner": _norm_color(body.get("winner"), fallback=pov_color),
                "final_vp": {
                    _norm_color(k): int(v) for k, v in (body.get("final_vp") or {}).items()
                },
            }

        if mapped is not None:
            mapped["seq"] = seq
            mapped["turn"] = turn
            mapped["actor"] = actor
            mapped["timestamp_ms"] = ts
            events.append(mapped)
            seq += 1

    # Enrich chat messages (and fallback game events if WS frames had none) from DOM logs
    has_ws_gameplay = any(e["type"] == "roll_dice" for e in events)
    for entry in dom_logs:
        text = str(entry.get("text") or "").strip()
        if not text:
            continue
        turn = int(entry.get("turn", 0))
        ts = int(entry.get("timestamp_ms", 0))
        raw_sender = entry.get("player")

        if raw_sender and str(entry.get("kind", "")).lower() == "chat":
            actor = name_to_color.get(str(raw_sender).lower(), _norm_color(raw_sender, fallback=pov_color))
            key = (turn, actor, text.lower())
            if key not in seen_chat_keys:
                seen_chat_keys.add(key)
                events.append(
                    {
                        "type": "chat_message",
                        "seq": seq,
                        "turn": turn,
                        "actor": actor,
                        "timestamp_ms": ts,
                        "text": text,
                    }
                )
                seq += 1
            continue

        m_chat = _RE_CHAT.match(text)
        if m_chat:
            sender_name = m_chat.group("player").strip()
            msg_txt = m_chat.group("text").strip()
            actor = name_to_color.get(sender_name.lower())
            if actor is not None:
                key = (turn, actor, msg_txt.lower())
                if key not in seen_chat_keys:
                    seen_chat_keys.add(key)
                    events.append(
                        {
                            "type": "chat_message",
                            "seq": seq,
                            "turn": turn,
                            "actor": actor,
                            "timestamp_ms": ts,
                            "text": msg_txt,
                        }
                    )
                    seq += 1
                continue

        if not has_ws_gameplay:
            m_roll = _RE_ROLL.match(text)
            if m_roll:
                actor = name_to_color.get(m_roll.group("player").strip().lower(), pov_color)
                d1, d2 = int(m_roll.group("d1")), int(m_roll.group("d2"))
                events.append(
                    {
                        "type": "roll_dice",
                        "seq": seq,
                        "turn": turn,
                        "actor": actor,
                        "timestamp_ms": ts,
                        "die1": d1,
                        "die2": d2,
                        "total": d1 + d2,
                    }
                )
                seq += 1

    # Ensure deterministic seq ordering sorted by (turn, seq)
    events.sort(key=lambda e: (e["turn"], e["seq"]))
    for i, e in enumerate(events):
        e["seq"] = i

    source = "colonist_ws" if has_ws_gameplay else "colonist_dom"
    pov_player = next((p for p in players if p.color == pov_color), players[0])
    raw_account = str(meta.get("account") or meta.get("youPlayerName") or "").strip()
    pov_account = raw_account if raw_account else pov_player.name

    return MatchTrace.model_validate(
        {
            "schema_version": "1.0",
            "match_id": match_id,
            "source": source,
            "created_at": created_at,
            "title": title,
            "pov_color": pov_color,
            "pov_account": pov_account,
            "players": [p.model_dump() for p in players],
            "board": board.model_dump(),
            "events": events,
        }
    )


def detect_and_normalize(payload: dict[str, Any]) -> MatchTrace:
    """Accept either canonical MatchTrace v1 JSON or raw Colonist extension capture JSON."""
    override_raw = payload.get("account_override")
    account_override = str(override_raw).strip() if isinstance(override_raw, str) and override_raw.strip() else None

    trace: MatchTrace
    if payload.get("schema_version") == "1.0" and "board" in payload and "events" in payload:
        trace = MatchTrace.model_validate(payload)
    elif payload.get("format") == "colonist_raw" or "ws_frames" in payload or "dom_logs" in payload:
        trace = parse_colonist_raw(payload)
    else:
        raise ValueError(
            "Unrecognized match format. Expected canonical MatchTrace v1 (schema_version='1.0') "
            "or raw Colonist capture (format='colonist_raw')."
        )

    if account_override:
        trace.pov_account = account_override
    elif not trace.pov_account:
        pov_player = next((p for p in trace.players if p.color == trace.pov_color), trace.players[0])
        trace.pov_account = pov_player.name
    return trace
