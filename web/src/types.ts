export type Color = "red" | "blue" | "orange" | "white";
export type Resource = "wood" | "brick" | "sheep" | "wheat" | "ore";
export type Terrain = Resource | "desert";
export type PortType = "3:1" | Resource;

export interface PlayerInfo {
  color: Color;
  name: string;
  seat_index: number;
}

export interface Point2D {
  x: number;
  y: number;
}

export interface HexGeometry {
  id: number;
  q: number;
  r: number;
  terrain: Terrain;
  number: number | null;
  pips: number;
  center: Point2D;
  corners: Point2D[];
  vertices: number[];
}

export interface VertexGeometry {
  id: number;
  x: number;
  y: number;
  adjacent_hexes: number[];
}

export interface EdgeGeometry {
  id: number;
  v1: number;
  v2: number;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface PortGeometry {
  id: number;
  edge_id: number;
  vertices: [number, number];
  port_type: PortType;
  x: number;
  y: number;
  angle_deg: number;
  anchor1: Point2D;
  anchor2: Point2D;
}

export interface BoardGeometryPayload {
  hex_size: number;
  view_box: [number, number, number, number];
  hexes: HexGeometry[];
  vertices: VertexGeometry[];
  edges: EdgeGeometry[];
  ports: PortGeometry[];
}

export interface BoardSnapshot {
  robber_hex: number;
  settlements: Record<string, Color>;
  cities: Record<string, Color>;
  roads: Record<string, Color>;
}

export interface PlayerSnapshot {
  color: Color;
  name: string;
  public_vp: number;
  estimated_total_vp: number;
  settlements_count: number;
  cities_count: number;
  roads_count: number;
  longest_road_len: number;
  has_longest_road: boolean;
  knights_played: number;
  has_largest_army: boolean;
  dev_cards_held: number;
  total_cards: number;
  hand_belief: Record<Resource, number>;
  is_exact_hand: boolean;
  ports: PortType[];
  pip_production: Record<Resource, number>;
}

export interface HighlightTarget {
  kind: "vertex" | "edge" | "hex" | "pair";
  vertex_id?: number | null;
  edge_id?: number | null;
  hex_id?: number | null;
  label: string;
}

export interface AlternativeMove {
  id: string;
  label: string;
  action_type: string;
  description: string;
  win_prob: number;
  win_prob_delta: number;
  win_prob_se?: number | null;
  within_noise?: boolean;
  engine_reason?: string | null;
  highlights: HighlightTarget[];
}

export interface KeyMomentInfo {
  category: "solo" | "social" | "placement" | "robber";
  severity: "brilliant" | "good" | "inaccuracy" | "mistake" | "blunder";
  headline: string;
  win_prob_delta: number;
}

export interface ChatEntry {
  seq: number;
  turn: number;
  actor: Color;
  actor_name: string;
  text: string;
  timestamp_ms: number;
}

export interface TurnSnapshot {
  turn: number;
  phase: "setup" | "main" | "game_over";
  active_player: Color;
  roll_total: number | null;
  board_state: BoardSnapshot;
  players_state: Record<Color, PlayerSnapshot>;
  win_probs: Record<Color, number>;
  win_prob_deltas: Record<Color, number>;
  events: Array<Record<string, unknown>>;
  chat_messages: ChatEntry[];
  actual_highlights: HighlightTarget[];
  key_moment: KeyMomentInfo | null;
  alternatives: AlternativeMove[];
  coach_note: string;
}

export interface PlacementCandidate {
  vertex_id: number;
  road_edge_id: number;
  score: number;
  win_prob: number;
  win_prob_delta: number;
  pips: number;
  resources: string[];
  port_type: PortType | null;
  reason: string;
}

export interface PlacementGrade {
  pick_index: number;
  round_num: number;
  turn: number;
  player: Color;
  vertex_id: number;
  road_edge_id: number;
  is_pov: boolean;
  grade: string | null;
  score: number;
  win_prob: number;
  win_prob_delta: number;
  win_prob_se?: number | null;
  within_noise?: boolean;
  best_road_edge_id?: number | null;
  road_note?: string | null;
  pips: number;
  resources: string[];
  top_alternatives: PlacementCandidate[];
  note: string;
}

export interface TradeLifecycleResponse {
  actor: Color;
  response: "accept" | "decline" | "counter";
  counter_give?: Partial<Record<Resource, number>> | null;
  counter_receive?: Partial<Record<Resource, number>> | null;
}

export interface TradeAnalysis {
  trade_id: string;
  turn: number;
  active_player: Color;
  proposer: Color;
  partner: Color | null;
  status: "executed" | "declined" | "cancelled";
  give: Record<Resource, number>;
  receive: Record<Resource, number>;
  responses: TradeLifecycleResponse[];
  is_on_pov_turn: boolean;
  involves_pov: boolean;
  win_prob_delta: Record<Color, number>;
  win_prob_se?: number | null;
  classification:
    | "brilliant_leverage"
    | "smart_underdog"
    | "good"
    | "fair"
    | "overpay"
    | "leader_feeding"
    | "declined_offer";
  scarcity_note: string | null;
  explanation: string;
  linked_chat: ChatEntry[];
}

export interface MissedTradeAlert {
  turn: number;
  reason_trigger: "bank_4_to_1" | "stuck_high_hand";
  partner: Color;
  suggested_give: Resource;
  suggested_receive: Resource;
  pov_delta: number;
  partner_delta: number;
  partner_has_prob: number;
  explanation: string;
}

export interface RobberAnalysis {
  turn: number;
  actor: Color;
  involves_pov: boolean;
  chosen_hex: number;
  chosen_victim: Color | null;
  optimal_hex: number;
  optimal_victim: Color | null;
  win_prob_delta: number;
  win_prob_se?: number | null;
  is_revenge_rob: boolean;
  revenge_context: string | null;
  linked_chat_deal: string | null;
  explanation: string;
}

export interface OpponentDynamics {
  color: Color;
  name: string;
  offers_sent_by_pov: number;
  accepted_by_opponent: number;
  acceptance_rate: number;
  robs_against_pov: number;
  robs_by_pov: number;
}

export interface ChatAnalysisEntry {
  turn: number;
  actor: Color;
  actor_name: string;
  text: string;
  tactic: string;
  effectiveness: "strong" | "neutral" | "backfired" | "missed_opportunity";
  board_context: string;
  follow_up_outcome: string;
  analysis: string;
}

export interface TableTalkReport {
  status: "analyzed" | "no_chat" | "llm_unavailable";
  model_used?: string | null;
  overall_assessment: string;
  entries: ChatAnalysisEntry[];
}

export interface TableDynamics {
  opponents: OpponentDynamics[];
  robber_matrix: Record<Color, Record<Color, number>>;
  chat_deals_detected: string[];
  table_talk?: TableTalkReport | null;
  embargo_turn: number | null;
  embargo_note: string | null;
  social_score: number;
}

export interface SocialAnalysis {
  trades: TradeAnalysis[];
  missed_trades: MissedTradeAlert[];
  robber_events: RobberAnalysis[];
  table_dynamics: TableDynamics;
}

export interface DiceCountEntry {
  number: number;
  actual: number;
  expected: number;
}

export interface PlayerLuckEntry {
  color: Color;
  name: string;
  expected_cards: number;
  actual_cards: number;
  delta_cards: number;
  seven_out_losses: number;
  by_resource_expected: Record<Resource, number>;
  by_resource_actual: Record<Resource, number>;
}

export interface LuckStats {
  total_rolls: number;
  dice_distribution: DiceCountEntry[];
  player_luck: PlayerLuckEntry[];
}

export interface MatchSummary {
  overall_grade: string;
  placement_grade: string;
  solo_score: number;
  social_score: number;
  dice_luck_delta: number;
  winner: Color;
  winner_name: string;
  total_turns: number;
  pov_final_vp: number;
  key_moments_count: number;
  leader_feeding_count: number;
  missed_trades_count: number;
  top_takeaways: string[];
}

export interface MatchMeta {
  match_id: string;
  title: string;
  source: string;
  created_at: string;
  pov_color: Color;
  pov_account: string;
  players: PlayerInfo[];
  analysis_ms: number;
  coach_mode: "llm" | "local_engine";
  capture_warning?: string | null;
  engine_version?: string;
  playouts_total?: number;
}

export interface ReviewReport {
  match_meta: MatchMeta;
  geometry: BoardGeometryPayload;
  summary: MatchSummary;
  timeline: TurnSnapshot[];
  placements: PlacementGrade[];
  social_analysis: SocialAnalysis;
  luck_stats: LuckStats;
}

export interface MatchListItem {
  match_id: string;
  title: string;
  source: string;
  created_at: string;
  pov_color: Color;
  pov_account: string;
  winner: Color;
  winner_name: string;
  pov_won: boolean;
  overall_grade: string;
  placement_grade: string;
  solo_score: number;
  social_score: number;
  total_turns: number;
  engine_version?: string;
  players: PlayerInfo[];
}

export interface AccountSummary {
  account: string;
  match_count: number;
  wins: number;
  win_rate: number;
  avg_solo_score: number;
  avg_social_score: number;
}

export interface CoachResponse {
  turn: number;
  answer: string;
  mode: "llm" | "local_engine";
  suggested_questions: string[];
  fallback_reason?: string | null;
}

export interface AnalysisProgress {
  active: boolean;
  job_id?: string;
  match_id?: string;
  title?: string;
  stage?: string;
  percent?: number;
  message?: string;
  elapsed_ms?: number;
}
