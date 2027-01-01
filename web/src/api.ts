import type { AccountSummary, CoachResponse, MatchListItem, ReviewReport } from "./types";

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

export async function getHealth(): Promise<{
  status: string;
  storage?: string;
  coach_mode: string;
  llm_provider: string;
  llm_model?: string | null;
  matches_count: number;
  accounts_count?: number;
}> {
  const r = await fetch(`${API_BASE}/api/health`);
  if (!r.ok) throw new Error(`Health check failed (${r.status})`);
  return r.json();
}

export async function listAccounts(): Promise<AccountSummary[]> {
  const r = await fetch(`${API_BASE}/api/accounts`);
  if (!r.ok) throw new Error(`Failed to load accounts (${r.status})`);
  return r.json();
}

export async function listMatches(account?: string, search?: string): Promise<MatchListItem[]> {
  const params = new URLSearchParams();
  if (account && account.trim()) params.set("account", account.trim());
  if (search && search.trim()) params.set("search", search.trim());
  const qs = params.toString() ? `?${params.toString()}` : "";
  const r = await fetch(`${API_BASE}/api/matches${qs}`);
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

export async function updateMatchMeta(
  matchId: string,
  patch: { pov_account?: string; title?: string }
): Promise<MatchListItem> {
  const r = await fetch(`${API_BASE}/api/matches/${encodeURIComponent(matchId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: `HTTP ${r.status}` }));
    throw new Error(err.detail ?? `Update failed (${r.status})`);
  }
  return r.json();
}

export async function deleteMatch(matchId: string): Promise<void> {
  const r = await fetch(`${API_BASE}/api/matches/${encodeURIComponent(matchId)}`, {
    method: "DELETE",
  });
  if (!r.ok) throw new Error(`Failed to delete match (${r.status})`);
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

export async function analyzeSocial(matchId: string): Promise<ReviewReport> {
  const r = await fetch(`${API_BASE}/api/matches/${encodeURIComponent(matchId)}/analyze-social`, {
    method: "POST",
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: `HTTP ${r.status}` }));
    throw new Error(err.detail ?? `Table-talk analysis failed (${r.status})`);
  }
  return r.json();
}
