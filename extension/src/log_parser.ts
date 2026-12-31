/**
 * Pure parser and deduplication helpers for Colonist.io DOM game log & chat lines.
 * Kept DOM-free so they can be unit tested directly with Node's test runner.
 */

export interface DomLogEntry {
  kind: "chat" | "log";
  dataIndex: string;
  turn: number;
  timestamp_ms: number;
  player?: string;
  text: string;
}

export class LogDeduplicator {
  private seen = new Set<string>();

  /** Return true if entry is new and should be recorded. */
  accept(entry: { dataIndex?: string; text: string; timestamp_ms: number }): boolean {
    const key = entry.dataIndex && entry.dataIndex.length > 0 ? `idx:${entry.dataIndex}` : `txt:${entry.text}`;
    if (this.seen.has(key)) {
      return false;
    }
    this.seen.add(key);
    return true;
  }

  get size(): number {
    return this.seen.size;
  }

  reset(): void {
    this.seen.clear();
  }
}

export function extractGameIdFromUrl(url: string): string {
  try {
    const u = new URL(url);
    const hash = u.hash.replace(/^#/, "").trim();
    if (hash) {
      return hash.replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 32) || "match";
    }
    const seg = u.pathname.split("/").filter(Boolean).pop();
    if (seg && seg !== "play") {
      return seg.replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 32);
    }
  } catch {
    // Fallback below
  }
  return `game-${new Date().toISOString().slice(0, 10)}`;
}

const CHAT_LINE_RE = /^([^:]{1,32}):\s+(.+)$/;

export function parseDomLogLine(rawText: string, dataIndex: string, currentTurn: number, timestampMs: number): DomLogEntry | null {
  const text = rawText.replace(/\s+/g, " ").trim();
  if (!text) return null;

  const chatMatch = CHAT_LINE_RE.exec(text);
  if (chatMatch && !text.toLowerCase().startsWith("system:")) {
    return {
      kind: "chat",
      dataIndex,
      turn: currentTurn,
      timestamp_ms: timestampMs,
      player: chatMatch[1].trim(),
      text: chatMatch[2].trim(),
    };
  }

  return {
    kind: "log",
    dataIndex,
    turn: currentTurn,
    timestamp_ms: timestampMs,
    text,
  };
}
