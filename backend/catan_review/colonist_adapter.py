"""Adapter translating raw Colonist.io WS/DOM captures into canonical MatchTrace v1.

All Colonist-specific numeric IDs and frame keys are isolated inside COLONIST_SCHEMA_MAP
so future Colonist client updates only require editing one mapping dictionary.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

from .board import BoardGraph, build_standard_board_spec
from .schema import (
    BoardSpec,
    COLORS,
    Color,
    DevCardType,
    HexSpec,
    MatchEvent,
    MatchTrace,
    PlayerInfo,
    PortSpec,
    PortType,
    Resource,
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
        13: "road_building",
        14: "year_of_plenty",
        15: "monopoly",
        "knight": "knight",
        "vp": "vp",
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
}

# Regex patterns for Colonist visible game-log fallback lines
_RE_ROLL = re.compile(r"^(?P<player>.+?) rolled (?P<d1>[1-6]) and (?P<d2>[1-6])$", re.I)
_RE_BUILD = re.compile(r"^(?P<player>.+?) built a (?P<piece>settlement|city|road)$", re.I)
_RE_BUY_DEV = re.compile(r"^(?P<player>.+?) bought a? ?development card$", re.I)
_RE_PLAY_DEV = re.compile(r"^(?P<player>.+?) used (?P<card>Knight|Monopoly|Year of Plenty|Road Building)$", re.I)
_RE_STEAL = re.compile(r"^(?P<thief>.+?) stole (?P<item>.+?) from (?P<victim>.+)$", re.I)
_RE_CHAT = re.compile(r"^(?P<player>[^:]{1,32}):\s+(?P<text>.+)$")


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

    # Map explicit ports or fall back to canonical perimeter ports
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

        # Check human chat line "Name: message"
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

        # Fallback roll parsing only if WS stream didn't capture gameplay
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
