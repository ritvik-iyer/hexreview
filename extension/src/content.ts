/**
 * Strictly passive content script for Colonist.io.
 *
 * Captures WS frames forwarded by ws_hook.js and visible chat/game-log lines via
 * MutationObserver, storing them in chrome.storage.local under "match:<gameId>".
 * Renders ZERO elements on the Colonist.io page.
 */
import { DomLogEntry, LogDeduplicator, extractGameIdFromUrl, parseDomLogLine } from "./log_parser";
import { inspectColonistFrame } from "./ws_protocol";

export interface DomPlayerHint {
  colorHint?: string;
  name: string;
}

export interface RecordedMatch {
  format: "colonist_raw";
  metadata: {
    gameId: string;
    title: string;
    created_at: string;
    url: string;
    eventCount: number;
    status: "recording" | "completed";
    account?: string;
    youPlayerName?: string;
    hasSnapshot?: boolean;
    gameplayEvents?: number;
    domPlayers?: DomPlayerHint[];
    syncStatus?: "pending" | "synced" | "offline" | "error";
    syncedMatchId?: string;
    syncedAt?: string;
  };
  ws_frames: Array<{ direction: string; timestamp_ms: number; payload: unknown }>;
  dom_logs: DomLogEntry[];
}

const WS_SOURCE = "colonist-review-ws";
const CONTENT_READY_SOURCE = "colonist-review-content-ready";
const MAX_STORED_MATCHES = 20;
const MAX_RECENT_META_FRAMES = 15;

const deduper = new LogDeduplicator();
const seenFrameSeqs = new Set<number>();
const recentMetaFrames: Array<{ direction: string; timestamp_ms: number; payload: unknown }> = [];

let gameId = extractGameIdFromUrl(window.location.href);
let turnCounter = 0;
let flushTimer: number | null = null;
let cachedActiveAccount = "";
let currentBoardFingerprint: string | undefined;
let lastDatabaseGameId: string | undefined;
let chatObserverAttached = false;
let autoSyncTriggeredForKey = "";
let recording: RecordedMatch = createEmptyMatch(gameId);

chrome.storage.local.get(["activeAccount"], (res) => {
  if (typeof res.activeAccount === "string") {
    cachedActiveAccount = res.activeAccount.trim();
  }
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.activeAccount) {
    const val = changes.activeAccount.newValue;
    cachedActiveAccount = typeof val === "string" ? val.trim() : "";
  }
});

function detectVisibleUsername(): string | undefined {
  if (!document.body) return undefined;
  const headerUser = document.getElementsByClassName("web-header-username")[0];
  const headerTxt = headerUser?.textContent?.trim();
  if (headerTxt && headerTxt.length >= 2 && headerTxt.length <= 32) {
    return headerTxt;
  }
  const selectors = [
    "[data-testid='profile-username']",
    "[class*='profile'][class*='name']",
    "[class*='header'][class*='username']",
  ];
  for (const sel of selectors) {
    const el = document.querySelector(sel);
    const txt = el?.textContent?.trim();
    if (txt && txt.length >= 2 && txt.length <= 32) {
      return txt;
    }
  }
  return undefined;
}

function scrapeDomPlayers(): DomPlayerHint[] {
  if (!document.body) return [];
  const container = document.querySelector("[data-player-information-container]");
  if (!container) return [];
  const blocks = container.querySelectorAll("[data-player-color]");
  const results: DomPlayerHint[] = [];
  blocks.forEach((block) => {
    const colorHint = block.getAttribute("data-player-color")?.trim().toLowerCase() || undefined;
    const nameEl =
      block.querySelector("[class*='playerName'], [class*='username'], [class*='name']") ?? block;
    const rawName = (nameEl.textContent ?? "").replace(/\s+/g, " ").trim();
    if (rawName && rawName.length >= 1 && rawName.length <= 32) {
      results.push({ colorHint, name: rawName });
    }
  });
  return results;
}

function createEmptyMatch(id: string): RecordedMatch {
  const detected = detectVisibleUsername();
  const acct = cachedActiveAccount || detected;
  return {
    format: "colonist_raw",
    metadata: {
      gameId: id,
      title: `Colonist Match ${id}`,
      created_at: new Date().toISOString(),
      url: window.location.href,
      eventCount: 0,
      status: "recording",
      hasSnapshot: false,
      gameplayEvents: 0,
      syncStatus: "pending",
      ...(acct ? { account: acct, youPlayerName: acct } : {}),
    },
    ws_frames: [],
    dom_logs: [],
  };
}

function persistRecording(): string {
  const acct = cachedActiveAccount || recording.metadata.account || detectVisibleUsername();
  if (acct) {
    recording.metadata.account = acct;
    recording.metadata.youPlayerName = acct;
  }
  const domPlayers = scrapeDomPlayers();
  if (domPlayers.length > 0) {
    recording.metadata.domPlayers = domPlayers;
  }
  recording.metadata.eventCount = recording.ws_frames.length + recording.dom_logs.length;
  const key = `match:${recording.metadata.gameId}`;
  chrome.storage.local.set({ [key]: recording }, () => {
    pruneOldMatches();
  });
  chrome.runtime
    .sendMessage({
      type: "RECORDING_PROGRESS",
      gameId: recording.metadata.gameId,
      eventCount: recording.metadata.eventCount,
      status: recording.metadata.status,
    })
    .catch(() => {});
  return key;
}

function scheduleFlush(): void {
  if (flushTimer !== null) return;
  flushTimer = window.setTimeout(() => {
    flushTimer = null;
    persistRecording();
  }, 1500);
}

function flushNow(): string {
  if (flushTimer !== null) {
    window.clearTimeout(flushTimer);
    flushTimer = null;
  }
  return persistRecording();
}

function maybeTriggerAutoSync(): void {
  const key = flushNow();
  const hasUsefulData =
    Boolean(recording.metadata.hasSnapshot) || (recording.metadata.gameplayEvents ?? 0) > 0;
  if (
    recording.metadata.status === "completed" &&
    hasUsefulData &&
    !recording.metadata.syncedMatchId &&
    autoSyncTriggeredForKey !== key
  ) {
    autoSyncTriggeredForKey = key;
    chrome.runtime.sendMessage({ type: "AUTO_SYNC_MATCH", key }).catch(() => {});
  }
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
  if (currentId !== gameId) {
    gameId = currentId;
    if (!recording.metadata.hasSnapshot && recording.metadata.eventCount === 0) {
      recording.metadata.gameId = currentId;
      recording.metadata.title = `Colonist Match ${currentId}`;
      recording.metadata.url = window.location.href;
    } else if (recording.metadata.status === "completed") {
      turnCounter = 0;
      deduper.reset();
      currentBoardFingerprint = undefined;
      autoSyncTriggeredForKey = "";
      recording = createEmptyMatch(currentId);
    }
  }
}

window.addEventListener("hashchange", checkGameSwitch);

window.addEventListener("message", (event: MessageEvent) => {
  if (event.source !== window || !event.data || event.data.source !== WS_SOURCE) {
    return;
  }

  if (typeof event.data.frame_seq === "number") {
    if (seenFrameSeqs.has(event.data.frame_seq)) return;
    seenFrameSeqs.add(event.data.frame_seq);
  }

  checkGameSwitch();

  if (event.data.event === "socket_close") {
    const gameplay = recording.metadata.gameplayEvents ?? 0;
    if (recording.metadata.hasSnapshot && gameplay >= 5) {
      recording.metadata.status = "completed";
      maybeTriggerAutoSync();
    }
    return;
  }

  if (event.data.direction !== "in" || event.data.payload === undefined) {
    return;
  }

  const ts = typeof event.data.timestamp_ms === "number" ? event.data.timestamp_ms : Date.now();
  const entry = {
    direction: "in",
    timestamp_ms: ts,
    payload: event.data.payload,
  };
  const info = inspectColonistFrame(event.data.payload);

  // Retain recent lobby/metadata/user frames so a subsequent type=4 snapshot has names
  if (info.databaseGameId) {
    lastDatabaseGameId = info.databaseGameId;
  }
  if (info.isMeta || info.hasPlayerUsers) {
    recentMetaFrames.push(entry);
    if (recentMetaFrames.length > MAX_RECENT_META_FRAMES) {
      recentMetaFrames.shift();
    }
  }

  // Handle initial full gameState snapshot (new match vs reconnect)
  if (info.isFullSnapshot) {
    const isNewMatch =
      !recording.metadata.hasSnapshot ||
      recording.metadata.status === "completed" ||
      (info.boardFingerprint !== undefined &&
        currentBoardFingerprint !== undefined &&
        info.boardFingerprint !== currentBoardFingerprint);

    if (isNewMatch) {
      const urlId = extractGameIdFromUrl(window.location.href);
      const dbId = info.databaseGameId ?? lastDatabaseGameId;
      const nextId = dbId && urlId.startsWith("game-") ? dbId : urlId;
      gameId = nextId;
      turnCounter = 0;
      deduper.reset();
      autoSyncTriggeredForKey = "";
      currentBoardFingerprint = info.boardFingerprint;
      recording = createEmptyMatch(nextId);
      recording.metadata.hasSnapshot = true;
      recording.metadata.status = "recording";
      for (const mf of recentMetaFrames) {
        recording.ws_frames.push(mf);
      }
    }
    recording.ws_frames.push(entry);
    flushNow();
    return;
  }

  // Track real gameplay progression for smart completion & auto-sync gating
  if (info.hasDiceRoll || info.hasBoardChange) {
    recording.metadata.gameplayEvents = (recording.metadata.gameplayEvents ?? 0) + 1;
  }

  // Update generic game ID when server sends databaseGameId before hash update
  if (info.isMeta && info.databaseGameId && recording.metadata.gameId.startsWith("game-")) {
    recording.metadata.gameId = info.databaseGameId;
    recording.metadata.title = `Colonist Match ${info.databaseGameId}`;
    gameId = info.databaseGameId;
  }

  // Store frame if we have a snapshot, are inside a live diff, or captured lobby/user metadata
  if (recording.metadata.hasSnapshot || info.isDiff || info.isMeta || info.hasPlayerUsers) {
    recording.ws_frames.push(entry);
    if (info.isGameOver && (recording.metadata.gameplayEvents ?? 0) >= 3) {
      recording.metadata.status = "completed";
      maybeTriggerAutoSync();
      return;
    }
    scheduleFlush();
  }
});

// Signal MAIN-world ws_hook.js immediately so any early buffered type=4 frame is replayed
window.postMessage({ source: CONTENT_READY_SOURCE }, window.location.origin);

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
      maybeTriggerAutoSync();
      return;
    }
    scheduleFlush();
  }
}

function attachChatObserver(): void {
  if (chatObserverAttached || !document.body) return;
  chatObserverAttached = true;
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
} else {
  document.addEventListener("DOMContentLoaded", attachChatObserver, { once: true });
}
