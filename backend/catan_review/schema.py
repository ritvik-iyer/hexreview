"""Canonical MatchTrace v1 and ReviewReport Pydantic schemas."""

from __future__ import annotations

from typing import Annotated, Literal, Optional, Union
from pydantic import BaseModel, Field

Color = Literal["red", "blue", "orange", "white"]
Resource = Literal["wood", "brick", "sheep", "wheat", "ore"]
Terrain = Literal["wood", "brick", "sheep", "wheat", "ore", "desert"]
PortType = Literal["3:1", "wood", "brick", "sheep", "wheat", "ore"]
DevCardType = Literal["knight", "vp", "road_building", "year_of_plenty", "monopoly"]
TradeClass = Literal[
    "brilliant_leverage",
    "smart_underdog",
    "good",
    "fair",
    "overpay",
    "leader_feeding",
    "declined_offer",
]

COLORS: tuple[Color, ...] = ("red", "blue", "orange", "white")
RESOURCES: tuple[Resource, ...] = ("wood", "brick", "sheep", "wheat", "ore")
DEV_CARD_TYPES: tuple[DevCardType, ...] = (
    "knight",
    "vp",
    "road_building",
    "year_of_plenty",
    "monopoly",
)


class PlayerInfo(BaseModel):
    color: Color
    name: str
    seat_index: int = Field(ge=0, le=3)


class HexSpec(BaseModel):
    id: int = Field(ge=0, le=18)
    q: int
    r: int
    terrain: Terrain
    number: Optional[int] = Field(default=None, ge=2, le=12)


class PortSpec(BaseModel):
    id: int = Field(ge=0, le=8)
    edge_id: int
    vertices: tuple[int, int]
    port_type: PortType


class BoardSpec(BaseModel):
    hexes: list[HexSpec]
    ports: list[PortSpec]
    initial_robber_hex: int


# --- Discriminated Union of Canonical Events ---


class BaseEvent(BaseModel):
    seq: int
    turn: int = Field(ge=0)
    actor: Color
    timestamp_ms: int = 0


class SetupSettlementEvent(BaseEvent):
    type: Literal["setup_settlement"] = "setup_settlement"
    vertex_id: int = Field(ge=0, le=53)
    round_num: int = Field(ge=1, le=2)


class SetupRoadEvent(BaseEvent):
    type: Literal["setup_road"] = "setup_road"
    edge_id: int = Field(ge=0, le=71)
    round_num: int = Field(ge=1, le=2)


class RollDiceEvent(BaseEvent):
    type: Literal["roll_dice"] = "roll_dice"
    die1: int = Field(ge=1, le=6)
    die2: int = Field(ge=1, le=6)
    total: int = Field(ge=2, le=12)


class DiscardEvent(BaseEvent):
    type: Literal["discard"] = "discard"
    cards: dict[Resource, int]


class MoveRobberEvent(BaseEvent):
    type: Literal["move_robber"] = "move_robber"
    hex_id: int = Field(ge=0, le=18)
    victim: Optional[Color] = None


class StealEvent(BaseEvent):
    type: Literal["steal"] = "steal"
    victim: Color
    resource: Optional[Resource] = None  # None when hidden from POV public log


class BuildRoadEvent(BaseEvent):
    type: Literal["build_road"] = "build_road"
    edge_id: int = Field(ge=0, le=71)
    free: bool = False  # True during Road Building dev card


class BuildSettlementEvent(BaseEvent):
    type: Literal["build_settlement"] = "build_settlement"
    vertex_id: int = Field(ge=0, le=53)


class BuildCityEvent(BaseEvent):
    type: Literal["build_city"] = "build_city"
    vertex_id: int = Field(ge=0, le=53)


class BuyDevCardEvent(BaseEvent):
    type: Literal["buy_dev_card"] = "buy_dev_card"
    card: Optional[DevCardType] = None  # None when opponent's card is hidden


class PlayDevCardEvent(BaseEvent):
    type: Literal["play_dev_card"] = "play_dev_card"
    card: DevCardType
    resources_taken: Optional[list[Resource]] = None  # year_of_plenty
    monopoly_resource: Optional[Resource] = None  # monopoly
    monopoly_gains: Optional[dict[Color, int]] = None  # observed public losses


class MaritimeTradeEvent(BaseEvent):
    type: Literal["maritime_trade"] = "maritime_trade"
    give_resource: Resource
    give_count: int = Field(ge=2, le=4)
    receive_resource: Resource
    receive_count: int = Field(default=1, ge=1)


class TradeOfferEvent(BaseEvent):
    type: Literal["trade_offer"] = "trade_offer"
    trade_id: str
    give: dict[Resource, int]
    receive: dict[Resource, int]
    target_players: list[Color] = Field(default_factory=list)
    counter_of: Optional[str] = None


class TradeResponseEvent(BaseEvent):
    type: Literal["trade_response"] = "trade_response"
    trade_id: str
    response: Literal["accept", "decline", "counter"]


class TradeExecuteEvent(BaseEvent):
    type: Literal["trade_execute"] = "trade_execute"
    trade_id: str
    partner: Color
    give: dict[Resource, int]  # cards actor gives to partner
    receive: dict[Resource, int]  # cards actor receives from partner


class TradeCancelEvent(BaseEvent):
    type: Literal["trade_cancel"] = "trade_cancel"
    trade_id: str


class ChatMessageEvent(BaseEvent):
    type: Literal["chat_message"] = "chat_message"
    text: str


class EndTurnEvent(BaseEvent):
    type: Literal["end_turn"] = "end_turn"


class GameOverEvent(BaseEvent):
    type: Literal["game_over"] = "game_over"
    winner: Color
    final_vp: dict[Color, int] = Field(default_factory=dict)


MatchEvent = Annotated[
    Union[
        SetupSettlementEvent,
        SetupRoadEvent,
        RollDiceEvent,
        DiscardEvent,
        MoveRobberEvent,
        StealEvent,
        BuildRoadEvent,
        BuildSettlementEvent,
        BuildCityEvent,
        BuyDevCardEvent,
        PlayDevCardEvent,
        MaritimeTradeEvent,
        TradeOfferEvent,
        TradeResponseEvent,
        TradeExecuteEvent,
        TradeCancelEvent,
        ChatMessageEvent,
        EndTurnEvent,
        GameOverEvent,
    ],
    Field(discriminator="type"),
]


class MatchTrace(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    match_id: str
    source: Literal["colonist_ws", "colonist_dom", "synthetic"] = "synthetic"
    created_at: str
    title: Optional[str] = None
    pov_color: Color
    pov_account: Optional[str] = None
    players: list[PlayerInfo] = Field(min_length=4, max_length=4)
    board: BoardSpec
    events: list[MatchEvent]


# --- Precomputed Geometry for Exact SVG Rendering ---


class Point2D(BaseModel):
    x: float
    y: float


class HexGeometry(BaseModel):
    id: int
    q: int
    r: int
    terrain: Terrain
    number: Optional[int]
    pips: int
    center: Point2D
    corners: list[Point2D]
    vertices: list[int]


class VertexGeometry(BaseModel):
    id: int
    x: float
    y: float
    adjacent_hexes: list[int]


class EdgeGeometry(BaseModel):
    id: int
    v1: int
    v2: int
    x1: float
    y1: float
    x2: float
    y2: float


class PortGeometry(BaseModel):
    id: int
    edge_id: int
    vertices: tuple[int, int]
    port_type: PortType
    x: float
    y: float
    angle_deg: float
    anchor1: Point2D
    anchor2: Point2D


class BoardGeometryPayload(BaseModel):
    hex_size: float
    view_box: tuple[float, float, float, float]
    hexes: list[HexGeometry]
    vertices: list[VertexGeometry]
    edges: list[EdgeGeometry]
    ports: list[PortGeometry]


# --- Review Report Output Models ---


class BoardSnapshot(BaseModel):
    robber_hex: int
    settlements: dict[int, Color]  # vertex_id -> owner color
    cities: dict[int, Color]  # vertex_id -> owner color
    roads: dict[int, Color]  # edge_id -> owner color


class PlayerSnapshot(BaseModel):
    color: Color
    name: str
    public_vp: int
    estimated_total_vp: int
    settlements_count: int
    cities_count: int
    roads_count: int
    longest_road_len: int
    has_longest_road: bool
    knights_played: int
    has_largest_army: bool
    dev_cards_held: int
    total_cards: int
    hand_belief: dict[Resource, float]
    is_exact_hand: bool
    ports: list[PortType]
    pip_production: dict[Resource, int]


class HighlightTarget(BaseModel):
    kind: Literal["vertex", "edge", "hex", "pair"]
    vertex_id: Optional[int] = None
    edge_id: Optional[int] = None
    hex_id: Optional[int] = None
    label: str = ""


class AlternativeMove(BaseModel):
    id: str
    label: str
    action_type: str
    description: str
    win_prob: float
    win_prob_delta: float  # alternative - actual
    win_prob_se: Optional[float] = None
    within_noise: bool = False
    engine_reason: Optional[str] = None
    highlights: list[HighlightTarget] = Field(default_factory=list)


class KeyMomentInfo(BaseModel):
    category: Literal["solo", "social", "placement", "robber"]
    severity: Literal["brilliant", "good", "inaccuracy", "mistake", "blunder"]
    headline: str
    win_prob_delta: float  # POV delta


class ChatEntry(BaseModel):
    seq: int
    turn: int
    actor: Color
    actor_name: str
    text: str
    timestamp_ms: int


class TurnSnapshot(BaseModel):
    turn: int
    phase: Literal["setup", "main", "game_over"]
    active_player: Color
    roll_total: Optional[int] = None
    board_state: BoardSnapshot
    players_state: dict[Color, PlayerSnapshot]
    win_probs: dict[Color, float]
    win_prob_deltas: dict[Color, float]
    events: list[dict]
    chat_messages: list[ChatEntry]
    actual_highlights: list[HighlightTarget] = Field(default_factory=list)
    key_moment: Optional[KeyMomentInfo] = None
    alternatives: list[AlternativeMove] = Field(default_factory=list)
    coach_note: str = ""


class PlacementCandidate(BaseModel):
    vertex_id: int
    road_edge_id: int
    score: float
    win_prob: float
    win_prob_delta: float
    pips: int
    resources: list[str]
    port_type: Optional[PortType] = None
    reason: str


class PlacementGrade(BaseModel):
    pick_index: int  # 0..7
    round_num: int  # 1 or 2
    turn: int
    player: Color
    vertex_id: int
    road_edge_id: int
    is_pov: bool
    grade: Optional[str] = None
    score: float
    win_prob: float
    win_prob_delta: float  # actual - best
    win_prob_se: Optional[float] = None
    within_noise: bool = False
    best_road_edge_id: Optional[int] = None
    road_note: Optional[str] = None
    pips: int
    resources: list[str]
    top_alternatives: list[PlacementCandidate]
    note: str


class TradeLifecycleResponse(BaseModel):
    actor: Color
    response: Literal["accept", "decline", "counter"]
    counter_give: Optional[dict[Resource, int]] = None
    counter_receive: Optional[dict[Resource, int]] = None


class TradeAnalysis(BaseModel):
    trade_id: str
    turn: int
    active_player: Color
    proposer: Color
    partner: Optional[Color] = None
    status: Literal["executed", "declined", "cancelled"]
    give: dict[Resource, int]
    receive: dict[Resource, int]
    responses: list[TradeLifecycleResponse] = Field(default_factory=list)
    is_on_pov_turn: bool
    involves_pov: bool
    win_prob_delta: dict[Color, float]
    win_prob_se: Optional[float] = None
    classification: TradeClass
    scarcity_note: Optional[str] = None
    explanation: str
    linked_chat: list[ChatEntry] = Field(default_factory=list)


class MissedTradeAlert(BaseModel):
    turn: int
    reason_trigger: Literal["bank_4_to_1", "stuck_high_hand"]
    partner: Color
    suggested_give: Resource
    suggested_receive: Resource
    pov_delta: float
    partner_delta: float
    partner_has_prob: float
    explanation: str


class RobberAnalysis(BaseModel):
    turn: int
    actor: Color
    involves_pov: bool
    chosen_hex: int
    chosen_victim: Optional[Color]
    optimal_hex: int
    optimal_victim: Optional[Color]
    win_prob_delta: float  # actual - optimal for actor
    win_prob_se: Optional[float] = None
    is_revenge_rob: bool
    revenge_context: Optional[str] = None
    linked_chat_deal: Optional[str] = None
    explanation: str


class OpponentDynamics(BaseModel):
    color: Color
    name: str
    offers_sent_by_pov: int
    accepted_by_opponent: int
    acceptance_rate: float
    robs_against_pov: int
    robs_by_pov: int


class ChatAnalysisEntry(BaseModel):
    turn: int
    actor: Color
    actor_name: str
    text: str
    tactic: str = "unclassified"
    effectiveness: Literal["strong", "neutral", "backfired", "missed_opportunity"] = "neutral"
    board_context: str = ""
    follow_up_outcome: str = ""
    analysis: str = ""


class TableTalkReport(BaseModel):
    status: Literal["analyzed", "no_chat", "llm_unavailable"]
    model_used: Optional[str] = None
    overall_assessment: str
    entries: list[ChatAnalysisEntry] = Field(default_factory=list)


class TableDynamics(BaseModel):
    opponents: list[OpponentDynamics]
    robber_matrix: dict[Color, dict[Color, int]]
    chat_deals_detected: list[str]
    table_talk: Optional[TableTalkReport] = None
    embargo_turn: Optional[int] = None
    embargo_note: Optional[str] = None
    social_score: int = Field(ge=0, le=100)


class SocialAnalysis(BaseModel):
    trades: list[TradeAnalysis]
    missed_trades: list[MissedTradeAlert]
    robber_events: list[RobberAnalysis]
    table_dynamics: TableDynamics


class DiceCountEntry(BaseModel):
    number: int
    actual: int
    expected: float


class PlayerLuckEntry(BaseModel):
    color: Color
    name: str
    expected_cards: float
    actual_cards: int
    delta_cards: float
    seven_out_losses: int
    by_resource_expected: dict[Resource, float]
    by_resource_actual: dict[Resource, int]


class LuckStats(BaseModel):
    total_rolls: int
    dice_distribution: list[DiceCountEntry]
    player_luck: list[PlayerLuckEntry]


class MatchSummary(BaseModel):
    overall_grade: str
    placement_grade: str
    solo_score: int = Field(ge=0, le=100)
    social_score: int = Field(ge=0, le=100)
    dice_luck_delta: float
    winner: Color
    winner_name: str
    total_turns: int
    pov_final_vp: int
    key_moments_count: int
    leader_feeding_count: int
    missed_trades_count: int
    top_takeaways: list[str]


class MatchMeta(BaseModel):
    match_id: str
    title: str
    source: str
    created_at: str
    pov_color: Color
    pov_account: str
    players: list[PlayerInfo]
    analysis_ms: int
    coach_mode: Literal["llm", "local_engine"]
    engine_version: str = "2.0-cae"
    playouts_total: int = 0
    capture_warning: Optional[str] = None


class ReviewReport(BaseModel):
    match_meta: MatchMeta
    geometry: BoardGeometryPayload
    summary: MatchSummary
    timeline: list[TurnSnapshot]
    placements: list[PlacementGrade]
    social_analysis: SocialAnalysis
    luck_stats: LuckStats


class MatchListItem(BaseModel):
    match_id: str
    title: str
    source: str
    created_at: str
    pov_color: Color
    pov_account: str
    winner: Color
    winner_name: str
    pov_won: bool
    overall_grade: str
    placement_grade: str
    solo_score: int
    social_score: int
    total_turns: int
    engine_version: str = "2.0-cae"
    players: list[PlayerInfo]


class AccountSummary(BaseModel):
    account: str
    match_count: int
    wins: int
    win_rate: float
    avg_solo_score: float
    avg_social_score: float


class MatchUpdateRequest(BaseModel):
    pov_account: Optional[str] = Field(default=None, max_length=64)
    title: Optional[str] = Field(default=None, max_length=140)


class CoachChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=4000)


class CoachRequest(BaseModel):
    turn: int = Field(ge=0)
    question: str = Field(min_length=1, max_length=2000)
    history: list[CoachChatMessage] = Field(default_factory=list, max_length=20)


class CoachResponse(BaseModel):
    turn: int
    answer: str
    mode: Literal["llm", "local_engine"]
    suggested_questions: list[str]
    fallback_reason: Optional[str] = None
