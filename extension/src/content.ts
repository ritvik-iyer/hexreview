/**
 * Strictly passive content script for Colonist.io.
 *
 * Captures WS frames forwarded by ws_hook.js and visible chat/game-log lines via
 * MutationObserver, storing them in chrome.storage.local under "match:<gameId>".
 * Renders ZERO elements on the Colonist.io page.
 */
import { DomLogEntry, LogDeduplicator, extractGameIdFromUrl, parseDomLogLine } from "./log_parser";

export interface RecordedMatch {
  format: "colonist_raw";
  metadata: {
    gameId: string;
    title: string;
    created_at: string;
    url: string;
    eventCount: number;
    status: "recording" | "completed";
  };
  ws_frames: Array<{ direction: string; timestamp_ms: number; payload: unknown }>;
  dom_logs: DomLogEntry[];
}

const WS_SOURCE = "colonist-review-ws";
const MAX_STORED_MATCHES = 20;

const deduper = new LogDeduplicator();
let gameId = extractGameIdFromUrl(window.location.href);
let turnCounter = 0;
let flushTimer: number | null = null;
let recording: RecordedMatch = createEmptyMatch(gameId);

function createEmptyMatch(id: string): RecordedMatch {
  return {
    format: "colonist_raw",
    metadata: {
      gameId: id,
      title: `Colonist Match ${id}`,
      created_at: new Date().toISOString(),
      url: window.location.href,
      eventCount: 0,
      status: "recording",
    },
    ws_frames: [],
    dom_logs: [],
  };
}

function scheduleFlush(): void {
  if (flushTimer !== null) return;
  flushTimer = window.setTimeout(() => {
    flushTimer = null;
    recording.metadata.eventCount = recording.ws_frames.length + recording.dom_logs.length;
    const key = `match:${recording.metadata.gameId}`;
    chrome.storage.local.set({ [key]: recording }, () => {
      pruneOldMatches();
    });
    chrome.runtime.sendMessage({
      type: "RECORDING_PROGRESS",
      gameId: recording.metadata.gameId,
      eventCount: recording.metadata.eventCount,
      status: recording.metadata.status,
    }).catch(() => {});
  }, 1500);
}

function pruneOldMatches(): void {
  chrome.storage.local.get(null, (all) => {
    const keys = Object.keys(all).filter((k) => k.startsWith("match:"));
    if (keys.length <= MAX_STORED_MATCHES) return;
    keys.sort((a, b) => {
      const ta = Date.parse(all[a]?.metadata?.created_at ?? "0");
      const tb = Date.parse(all[b]?.metadata?.created_at ?? "0");
      return tb - ta;
    });
    const toDelete = keys.slice(MAX_STORED_MATCHES);
    chrome.storage.local.remove(toDelete);
  });
}

function checkGameSwitch(): void {
  const currentId = extractGameIdFromUrl(window.location.href);
  if (currentId !== gameId && recording.metadata.eventCount > 0) {
    gameId = currentId;
    turnCounter = 0;
    deduper.reset();
    recording = createEmptyMatch(gameId);
  } else {
    gameId = currentId;
  }
}

window.addEventListener("hashchange", checkGameSwitch);

window.addEventListener("message", (event: MessageEvent) => {
  if (event.source !== window || !event.data || event.data.source !== WS_SOURCE) {
    return;
  }
  checkGameSwitch();

  if (event.data.event === "socket_close" && recording.ws_frames.length > 0) {
    recording.metadata.status = "completed";
    scheduleFlush();
    return;
  }
  if (event.data.direction === "in" && event.data.payload !== undefined) {
    recording.ws_frames.push({
      direction: "in",
      timestamp_ms: event.data.timestamp_ms ?? Date.now(),
      payload: event.data.payload,
    });
    scheduleFlush();
  }
});

function scanLogNode(el: Element): void {
  const dataIndex = el.getAttribute("data-index") ?? "";
  const text = (el.textContent ?? "").trim();
  if (!text || text.length > 500) return;

  if (!deduper.accept({ dataIndex, text, timestamp_ms: Date.now() })) {
    return;
  }
  if (/rolled [1-6] and [1-6]/i.test(text)) {
    turnCounter += 1;
  }
  const entry = parseDomLogLine(text, dataIndex, turnCounter, Date.now());
  if (entry) {
    recording.dom_logs.push(entry);
    if (/won the game/i.test(text)) {
      recording.metadata.status = "completed";
    }
    scheduleFlush();
  }
}

function attachChatObserver(): void {
  const observer = new MutationObserver((mutations) => {
    for (const m of mutations) {
      for (const node of m.addedNodes) {
        if (!(node instanceof Element)) continue;
        if (node.hasAttribute("data-index") || node.className.toString().toLowerCase().includes("message")) {
          scanLogNode(node);
        }
        node.querySelectorAll?.("[data-index], [class*='message']").forEach(scanLogNode);
      }
    }
  });
  observer.observe(document.body, { childList: true, subtree: true });
}

if (document.body) {
  attachChatObserver();
}
