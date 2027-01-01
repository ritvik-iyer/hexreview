import type { AccountSummary, AnalysisProgress, CoachResponse, MatchListItem, ReviewReport } from "./types";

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
  engine_version?: string;
  engine_elites?: number;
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

export async function getAnalysisProgress(): Promise<AnalysisProgress> {
  const r = await fetch(`${API_BASE}/api/analysis/progress`);
  if (!r.ok) return { active: false };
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

export async function loadDemoMatch(): Promise<ReviewReport> {
  const r = await fetch(`${API_BASE}/api/matches/demo`, { method: "POST" });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: `HTTP ${r.status}` }));
    throw new Error(err.detail ?? `Failed to load sample match (${r.status})`);
  }
  return r.json();
}

async function readAnalysisStream(
  url: string,
  onProgress: (p: AnalysisProgress) => void
): Promise<ReviewReport> {
  const r = await fetch(url, {
    method: "POST",
    headers: { Accept: "text/event-stream" },
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: `HTTP ${r.status}` }));
    throw new Error(err.detail ?? `Analysis failed (${r.status})`);
  }
  if (!r.body) {
    throw new Error("Streaming response body unavailable");
  }

  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalReport: ReviewReport | null = null;
  let streamError: string | null = null;

  const processLine = (rawLine: string) => {
    const line = rawLine.trim();
    if (!line.startsWith("data:")) return;
    const payloadStr = line.slice(5).trim();
    if (!payloadStr) return;
    let ev: Record<string, unknown>;
    try {
      ev = JSON.parse(payloadStr) as Record<string, unknown>;
    } catch {
      return;
    }
    if (ev.type === "progress") {
      onProgress({
        active: true,
        stage: typeof ev.stage === "string" ? ev.stage : "opening",
        percent: typeof ev.percent === "number" ? ev.percent : 0,
        message: typeof ev.message === "string" ? ev.message : "Analyzing...",
        elapsed_ms: typeof ev.elapsed_ms === "number" ? ev.elapsed_ms : 0,
      });
    } else if (ev.type === "complete" && ev.report) {
      finalReport = ev.report as ReviewReport;
    } else if (ev.type === "error") {
      streamError = typeof ev.detail === "string" ? ev.detail : "Analysis failed";
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? "";
    for (const line of lines) processLine(line);
  }
  buffer += decoder.decode();
  if (buffer.trim()) {
    for (const line of buffer.split(/\r?\n/)) processLine(line);
  }
  if (streamError) throw new Error(streamError);
  if (!finalReport) throw new Error("Analysis stream ended before completing");
  return finalReport;
}

export async function loadDemoMatchStream(
  onProgress: (p: AnalysisProgress) => void
): Promise<ReviewReport> {
  return readAnalysisStream(`${API_BASE}/api/matches/demo/stream`, onProgress);
}

export async function reanalyzeMatchStream(
  matchId: string,
  onProgress: (p: AnalysisProgress) => void
): Promise<ReviewReport> {
  return readAnalysisStream(
    `${API_BASE}/api/matches/${encodeURIComponent(matchId)}/reanalyze/stream`,
    onProgress
  );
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

export interface CoachHistoryItem {
  role: "user" | "assistant";
  text: string;
}

export interface CoachStreamHandlers {
  onStatus?: (status: string) => void;
  onThinking?: (delta: string) => void;
  onDelta: (delta: string) => void;
  onDone: (resp: CoachResponse) => void;
}

export async function askCoach(
  matchId: string,
  turn: number,
  question: string,
  history: CoachHistoryItem[] = []
): Promise<CoachResponse> {
  const r = await fetch(`${API_BASE}/api/matches/${encodeURIComponent(matchId)}/coach`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ turn, question, history }),
  });
  if (!r.ok) throw new Error(`Coach request failed (${r.status})`);
  return r.json();
}

export async function askCoachStream(
  matchId: string,
  turn: number,
  question: string,
  history: CoachHistoryItem[],
  handlers: CoachStreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const r = await fetch(`${API_BASE}/api/matches/${encodeURIComponent(matchId)}/coach/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify({ turn, question, history }),
    signal,
  });
  if (!r.ok) {
    throw new Error(`Coach stream failed (${r.status})`);
  }
  if (!r.body) {
    const fallback = await askCoach(matchId, turn, question, history);
    handlers.onDelta(fallback.answer);
    handlers.onDone(fallback);
    return;
  }

  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let doneCalled = false;
  let accumulatedAnswer = "";
  let sawLlmActivity = false;

  const processLine = (rawLine: string) => {
    const line = rawLine.trim();
    if (!line.startsWith("data:")) return;
    const payloadStr = line.slice(5).trim();
    if (!payloadStr) return;
    let ev: Record<string, unknown>;
    try {
      ev = JSON.parse(payloadStr) as Record<string, unknown>;
    } catch {
      return;
    }
    if (ev.type === "status" && typeof ev.status === "string") {
      sawLlmActivity = true;
      handlers.onStatus?.(ev.status);
    } else if (ev.type === "thinking" && typeof ev.delta === "string") {
      sawLlmActivity = true;
      handlers.onThinking?.(ev.delta);
    } else if (ev.type === "delta" && typeof ev.delta === "string") {
      accumulatedAnswer += ev.delta;
      handlers.onDelta(ev.delta);
    } else if (ev.type === "done") {
      doneCalled = true;
      handlers.onDone({
        turn: typeof ev.turn === "number" ? ev.turn : turn,
        answer: typeof ev.answer === "string" && ev.answer.length > 0 ? ev.answer : accumulatedAnswer,
        mode: ev.mode === "llm" ? "llm" : "local_engine",
        suggested_questions: Array.isArray(ev.suggested_questions)
          ? ev.suggested_questions.map((x) => String(x))
          : [],
        fallback_reason: typeof ev.fallback_reason === "string" ? ev.fallback_reason : null,
      });
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      processLine(line);
    }
  }
  buffer += decoder.decode();
  if (buffer.trim()) {
    for (const line of buffer.split(/\r?\n/)) {
      processLine(line);
    }
  }
  if (!doneCalled) {
    handlers.onDone({
      turn,
      answer: accumulatedAnswer,
      mode: sawLlmActivity ? "llm" : "local_engine",
      suggested_questions: [],
      fallback_reason: accumulatedAnswer ? null : "Stream closed before completion",
    });
  }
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
