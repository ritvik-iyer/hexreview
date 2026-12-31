import type { CoachResponse, MatchListItem, ReviewReport } from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

export const PLAYER_HEX_COLORS: Record<string, string> = {
  red: "#C93B2B",
  blue: "#2563EB",
  orange: "#D97706",
  white: "#F8FAFC",
};

export const PLAYER_STROKE_COLORS: Record<string, string> = {
  red: "#7F1D1D",
  blue: "#1E3A8A",
  orange: "#92400E",
  white: "#334155",
};

export const PLAYER_TEXT_COLORS: Record<string, string> = {
  red: "#B91C1C",
  blue: "#1D4ED8",
  orange: "#B45309",
  white: "#475569",
};

export async function getHealth(): Promise<{ status: string; coach_mode: string; llm_provider: string }> {
  const r = await fetch(`${API_BASE}/api/health`);
  if (!r.ok) throw new Error(`Health check failed (${r.status})`);
  return r.json();
}

export async function listMatches(): Promise<MatchListItem[]> {
  const r = await fetch(`${API_BASE}/api/matches`);
  if (!r.ok) throw new Error(`Failed to load matches (${r.status})`);
  return r.json();
}

export async function getReview(matchId: string, reanalyze = false): Promise<ReviewReport> {
  const qs = reanalyze ? "?reanalyze=true" : "";
  const r = await fetch(`${API_BASE}/api/matches/${encodeURIComponent(matchId)}/review${qs}`);
  if (!r.ok) throw new Error(`Failed to load review for ${matchId} (${r.status})`);
  return r.json();
}

export async function importMatch(payload: unknown): Promise<ReviewReport> {
  const r = await fetch(`${API_BASE}/api/matches/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: `HTTP ${r.status}` }));
    throw new Error(err.detail ?? `Import failed (${r.status})`);
  }
  return r.json();
}

export async function askCoach(matchId: string, turn: number, question: string): Promise<CoachResponse> {
  const r = await fetch(`${API_BASE}/api/matches/${encodeURIComponent(matchId)}/coach`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ turn, question }),
  });
  if (!r.ok) throw new Error(`Coach request failed (${r.status})`);
  return r.json();
}
