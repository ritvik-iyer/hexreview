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

export interface CaptureDiagnostics {
  hookVersion?: string;
  hookReady: boolean;
  socketsOpened: string[];
  rawWsFrames: number;
  decodedWsFrames: number;
  decodeErrors: number;
  lastDecodeError?: string;
  frameTypesSeen: Record<string, number>;
  snapshotCount: number;
  diffCount: number;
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
    diagnostics?: CaptureDiagnostics;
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
const MAX_PRE_SNAPSHOT_FRAMES = 60;
const MAX_MATCH_WS_FRAMES = 6000;
const MAX_OPENED_SOCKETS = 20;

const deduper = new LogDeduplicator();
const seenFrameSeqs = new Set<number>();
const recentMetaFrames: Array<{ direction: string; timestamp_ms: number; payload: unknown }> = [];
const preSnapshotFrames: Array<{ direction: string; timestamp_ms: number; payload: unknown }> = [];

let contextInvalidated = false;
let chatObserver: MutationObserver | null = null;
let liveHookReady = false;
let liveHookVersion: string | undefined;
const liveSocketsOpened: string[] = [];
let liveRawWsFrames = 0;
let liveDecodedWsFrames = 0;
let liveDecodeErrors = 0;
let liveLastDecodeError: string | undefined;
const liveFrameTypesSeen: Record<string, number> = {};
let liveSnapshotCount = 0;
let liveDiffCount = 0;
let lastGeneratedGameId = "";

let activeGameSocketUrl = "";
let lastSyncedFrameCount = 0;
let gameId = makeSessionGameId(window.location.href);
let turnCounter = 0;
let flushTimer: number | null = null;
let cachedActiveAccount = "";
let currentBoardFingerprint: string | undefined;
let lastDatabaseGameId: string | undefined;
let chatObserverAttached = false;
let autoSyncTriggeredForKey = "";
let recording: RecordedMatch = createEmptyMatch(gameId);

function isContextValid(): boolean {
  if (contextInvalidated) return false;
  try {
    return Boolean(chrome.runtime?.id);
  } catch {
    contextInvalidated = true;
    return false;
  }
}

function teardownOnInvalidContext(): void {
  contextInvalidated = true;
  if (flushTimer !== null) {
    window.clearTimeout(flushTimer);
    flushTimer = null;
  }
  if (chatObserver) {
    try {
      chatObserver.disconnect();
    } catch {
      // ignore disconnect failures
    }
    chatObserver = null;
  }
  window.removeEventListener("message", onWindowMessage);
  window.removeEventListener("hashchange", checkGameSwitch);
}

function makeSessionGameId(url: string, dbId?: string): string {
  if (dbId && dbId !== "0") {
    return dbId;
  }
  const urlId = extractGameIdFromUrl(url);
  if (!urlId.startsWith("game-")) {
    return urlId;
  }
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  const base =
    `game-${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}` +
    `-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  if (base === lastGeneratedGameId) {
    const suffix = Math.random().toString(36).slice(2, 5);
    const unique = `${base}-${suffix}`;
    lastGeneratedGameId = unique;
    return unique;
  }
  lastGeneratedGameId = base;
  return base;
}

function recordSocketUrl(url: unknown): void {
  if (typeof url !== "string" || !url) return;
  if (liveSocketsOpened.includes(url)) return;
  if (liveSocketsOpened.length >= MAX_OPENED_SOCKETS) {
    liveSocketsOpened.shift();
  }
  liveSocketsOpened.push(url);
}

function snapshotDiagnostics(): CaptureDiagnostics {
  return {
    ...(liveHookVersion ? { hookVersion: liveHookVersion } : {}),
    hookReady: liveHookReady,
    socketsOpened: [...liveSocketsOpened],
    rawWsFrames: liveRawWsFrames,
    decodedWsFrames: liveDecodedWsFrames,
    decodeErrors: liveDecodeErrors,
    ...(liveLastDecodeError ? { lastDecodeError: liveLastDecodeError } : {}),
    frameTypesSeen: { ...liveFrameTypesSeen },
    snapshotCount: liveSnapshotCount,
    diffCount: liveDiffCount,
  };
}

function sendContentReady(): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  try {
    window.postMessage(
      { source: CONTENT_READY_SOURCE },
      window.location.origin && window.location.origin !== "null" ? window.location.origin : "*"
    );
  } catch {
    // Ignore postMessage errors on restricted frames
  }
}

function safeStorageGet(
  keys: string | string[] | null,
  callback: (items: Record<string, unknown>) => void
): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  try {
    chrome.storage.local.get(keys, (items) => {
      if (!isContextValid()) {
        teardownOnInvalidContext();
        return;
      }
      callback(items as Record<string, unknown>);
    });
  } catch {
    teardownOnInvalidContext();
  }
}

function safeStorageSet(items: Record<string, unknown>, callback?: () => void): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  try {
    chrome.storage.local.set(items, () => {
      if (!isContextValid()) {
        teardownOnInvalidContext();
        return;
      }
      callback?.();
    });
  } catch {
    teardownOnInvalidContext();
  }
}

function safeStorageRemove(keys: string | string[], callback?: () => void): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  try {
    chrome.storage.local.remove(keys, () => {
      if (!isContextValid()) {
        teardownOnInvalidContext();
        return;
      }
      callback?.();
    });
  } catch {
    teardownOnInvalidContext();
  }
}

function safeRuntimeSendMessage(message: unknown): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  try {
    chrome.runtime.sendMessage(message).catch(() => {});
  } catch {
    teardownOnInvalidContext();
  }
}

safeStorageGet(["activeAccount"], (res) => {
  if (typeof res.activeAccount === "string") {
    cachedActiveAccount = res.activeAccount.trim();
  }
});

if (isContextValid()) {
  try {
    chrome.storage.onChanged.addListener((changes, area) => {
      if (!isContextValid()) {
        teardownOnInvalidContext();
        return;
      }
      if (area !== "local") return;
      if (changes.activeAccount) {
        const val = changes.activeAccount.newValue;
        cachedActiveAccount = typeof val === "string" ? val.trim() : "";
      }
      const activeKey = `match:${recording.metadata.gameId}`;
      const updated = changes[activeKey]?.newValue as RecordedMatch | undefined;
      if (updated?.metadata) {
        if (updated.metadata.syncStatus) {
          recording.metadata.syncStatus = updated.metadata.syncStatus;
        }
        if (updated.metadata.syncedMatchId) {
          recording.metadata.syncedMatchId = updated.metadata.syncedMatchId;
        }
        if (updated.metadata.syncedAt) {
          recording.metadata.syncedAt = updated.metadata.syncedAt;
        }
      }
    });
  } catch {
    teardownOnInvalidContext();
  }
}

function pruneStaleLobbyEntries(): void {
  safeStorageGet(null, (all) => {
    const staleKeys = Object.entries(all)
      .filter(([k, val]) => {
        if (!k.startsWith("match:")) return false;
        const meta = (val as RecordedMatch | undefined)?.metadata;
        return meta?.hasSnapshot === false && meta?.status === "recording" && !meta?.syncedMatchId;
      })
      .map(([k]) => k);
    if (staleKeys.length > 0) {
      safeStorageRemove(staleKeys, () => {
        safeRuntimeSendMessage({ type: "REFRESH_BADGE" });
      });
    }
  });
}

pruneStaleLobbyEntries();

if (isContextValid()) {
  try {
    chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
      if (!isContextValid()) {
        teardownOnInvalidContext();
        return false;
      }
      if (message?.type === "PING_RECORDER_STATUS") {
        sendResponse({
          ok: true,
          hookReady: liveHookReady,
          hookVersion: liveHookVersion ?? null,
          socketsOpened: [...liveSocketsOpened],
          rawWsFrames: liveRawWsFrames,
          decodedWsFrames: liveDecodedWsFrames,
          decodeErrors: liveDecodeErrors,
          lastDecodeError: liveLastDecodeError ?? null,
          frameTypesSeen: { ...liveFrameTypesSeen },
          hasSnapshot: Boolean(recording.metadata.hasSnapshot),
          gameplayEvents: recording.metadata.gameplayEvents ?? 0,
          storedFrames: recording.ws_frames.length,
          gameId: recording.metadata.gameId,
          url: window.location.href,
        });
        return false;
      }
      return false;
    });
  } catch {
    teardownOnInvalidContext();
  }
}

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
      diagnostics: snapshotDiagnostics(),
      syncStatus: "pending",
      ...(acct ? { account: acct, youPlayerName: acct } : {}),
    },
    ws_frames: [],
    dom_logs: [],
  };
}

function persistRecording(onComplete?: () => void): string {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return "";
  }
  if (!recording.metadata.hasSnapshot) {
    onComplete?.();
    return "";
  }
  const acct = cachedActiveAccount || recording.metadata.account || detectVisibleUsername();
  if (acct) {
    recording.metadata.account = acct;
    recording.metadata.youPlayerName = acct;
  }
  const domPlayers = scrapeDomPlayers();
  if (domPlayers.length > 0) {
    recording.metadata.domPlayers = domPlayers;
  }
  recording.metadata.diagnostics = snapshotDiagnostics();
  recording.metadata.eventCount = recording.ws_frames.length + recording.dom_logs.length;
  const key = `match:${recording.metadata.gameId}`;
  safeStorageSet({ [key]: recording }, () => {
    pruneOldMatches();
    onComplete?.();
  });
  safeRuntimeSendMessage({
    type: "RECORDING_PROGRESS",
    gameId: recording.metadata.gameId,
    eventCount: recording.metadata.eventCount,
    status: recording.metadata.status,
  });
  return key;
}

function scheduleFlush(): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  if (!recording.metadata.hasSnapshot) return;
  if (flushTimer !== null) return;
  flushTimer = window.setTimeout(() => {
    flushTimer = null;
    persistRecording();
  }, 1500);
}

function flushNow(onComplete?: () => void): string {
  if (flushTimer !== null) {
    window.clearTimeout(flushTimer);
    flushTimer = null;
  }
  return persistRecording(onComplete);
}

function maybeTriggerAutoSync(): void {
  const hasUsefulData =
    Boolean(recording.metadata.hasSnapshot) &&
    ((recording.metadata.gameplayEvents ?? 0) >= 3 || recording.ws_frames.length >= 10);
  const needsSync =
    !recording.metadata.syncedMatchId || recording.ws_frames.length > lastSyncedFrameCount + 5;
  const shouldSync = recording.metadata.status === "completed" && hasUsefulData && needsSync;

  const framesAtFlush = recording.ws_frames.length;
  const key = flushNow(() => {
    if (shouldSync && key && (autoSyncTriggeredForKey !== key || framesAtFlush > lastSyncedFrameCount + 5)) {
      autoSyncTriggeredForKey = key;
      lastSyncedFrameCount = framesAtFlush;
      safeRuntimeSendMessage({ type: "AUTO_SYNC_MATCH", key });
    }
  });
}

function pruneOldMatches(): void {
  safeStorageGet(null, (all) => {
    const keys = Object.keys(all).filter((k) => k.startsWith("match:"));
    if (keys.length <= MAX_STORED_MATCHES) return;
    keys.sort((a, b) => {
      const ta = Date.parse((all[a] as RecordedMatch | undefined)?.metadata?.created_at ?? "0");
      const tb = Date.parse((all[b] as RecordedMatch | undefined)?.metadata?.created_at ?? "0");
      return tb - ta;
    });
    const toDelete = keys.slice(MAX_STORED_MATCHES);
    safeStorageRemove(toDelete);
  });
}

function checkGameSwitch(): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  const urlId = extractGameIdFromUrl(window.location.href);
  if (!urlId.startsWith("game-") && urlId !== gameId) {
    gameId = urlId;
    if (!recording.metadata.hasSnapshot && recording.metadata.eventCount === 0) {
      recording.metadata.gameId = urlId;
      recording.metadata.title = `Colonist Match ${urlId}`;
      recording.metadata.url = window.location.href;
    } else if (recording.metadata.status === "completed") {
      turnCounter = 0;
      deduper.reset();
      currentBoardFingerprint = undefined;
      autoSyncTriggeredForKey = "";
      activeGameSocketUrl = "";
      lastSyncedFrameCount = 0;
      recording = createEmptyMatch(urlId);
    }
  }
}

function onWindowMessage(event: MessageEvent): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  if (event.source !== window || !event.data || event.data.source !== WS_SOURCE) {
    return;
  }

  if (event.data.event === "hook_ready") {
    const wasReady = liveHookReady;
    liveHookReady = true;
    if (typeof event.data.version === "string") {
      liveHookVersion = event.data.version;
    }
    if (Array.isArray(event.data.socketsOpened)) {
      for (const u of event.data.socketsOpened) {
        recordSocketUrl(u);
      }
    }
    // Reply once so ws_hook flushes any early replay buffer if content.js loaded after it.
    if (!wasReady) {
      sendContentReady();
    }
    return;
  }

  if (event.data.event === "socket_open") {
    recordSocketUrl(event.data.url);
    return;
  }

  if (event.data.event === "decode_error") {
    liveRawWsFrames += 1;
    liveDecodeErrors += 1;
    const errText = typeof event.data.error === "string" ? event.data.error : "decode error";
    const byteLen = typeof event.data.byteLength === "number" ? event.data.byteLength : 0;
    const headHex = typeof event.data.headHex === "string" ? event.data.headHex : "";
    liveLastDecodeError = `${errText} (${byteLen}B ${headHex})`.trim();
    scheduleFlush();
    return;
  }

  if (typeof event.data.frame_seq === "number") {
    if (seenFrameSeqs.has(event.data.frame_seq)) return;
    seenFrameSeqs.add(event.data.frame_seq);
  }

  checkGameSwitch();

  if (event.data.event === "socket_close") {
    // Ignore secondary lobby/chat/analytics sockets closing mid-game.
    const isActiveGameSocket =
      activeGameSocketUrl.length > 0 && event.data.url === activeGameSocketUrl;
    const gameplay = recording.metadata.gameplayEvents ?? 0;
    if (
      isActiveGameSocket &&
      recording.metadata.hasSnapshot &&
      recording.metadata.status !== "completed" &&
      gameplay >= 8
    ) {
      recording.metadata.status = "completed";
      maybeTriggerAutoSync();
    }
    return;
  }

  if (event.data.direction !== "in" || event.data.payload === undefined) {
    return;
  }

  recordSocketUrl(event.data.url);
  liveRawWsFrames += 1;
  liveDecodedWsFrames += 1;

  const ts = typeof event.data.timestamp_ms === "number" ? event.data.timestamp_ms : Date.now();
  const entry = {
    direction: "in",
    timestamp_ms: ts,
    payload: event.data.payload,
  };
  const info = inspectColonistFrame(event.data.payload);
  const typeKey = info.frameType !== undefined ? String(info.frameType) : "other";
  liveFrameTypesSeen[typeKey] = (liveFrameTypesSeen[typeKey] ?? 0) + 1;

  if (info.isDiff) {
    liveDiffCount += 1;
  }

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
    liveSnapshotCount += 1;
    const isNewMatch =
      !recording.metadata.hasSnapshot ||
      recording.metadata.status === "completed" ||
      (info.boardFingerprint !== undefined &&
        currentBoardFingerprint !== undefined &&
        info.boardFingerprint !== currentBoardFingerprint);

    if (isNewMatch) {
      pruneStaleLobbyEntries();
      const dbId = info.databaseGameId ?? lastDatabaseGameId;
      const nextId = makeSessionGameId(window.location.href, dbId);
      gameId = nextId;
      turnCounter = 0;
      deduper.reset();
      autoSyncTriggeredForKey = "";
      lastSyncedFrameCount = 0;
      activeGameSocketUrl = typeof event.data.url === "string" ? event.data.url : "";
      currentBoardFingerprint = info.boardFingerprint;
      recording = createEmptyMatch(nextId);
      recording.metadata.hasSnapshot = true;
      recording.metadata.status = "recording";
      for (const mf of recentMetaFrames) {
        recording.ws_frames.push(mf);
      }
      preSnapshotFrames.length = 0;
    } else if (!activeGameSocketUrl && typeof event.data.url === "string") {
      activeGameSocketUrl = event.data.url;
    }
    if (recording.ws_frames.length < MAX_MATCH_WS_FRAMES) {
      recording.ws_frames.push(entry);
    }
    flushNow();
    return;
  }

  // Keep pre-snapshot lobby frames strictly in memory — never persist ghost "Recording" cards.
  if (!recording.metadata.hasSnapshot) {
    if (preSnapshotFrames.length < MAX_PRE_SNAPSHOT_FRAMES) {
      preSnapshotFrames.push(entry);
    }
    return;
  }

  // If a real gameplay diff arrives after a spurious/reconnect completion, resume recording
  // instead of silently dropping turns; ignore non-gameplay trailing frames so syncStatus stays clean.
  if (recording.metadata.status === "completed") {
    if (!info.isDiff && !info.hasDiceRoll && !info.hasBoardChange) {
      return;
    }
    recording.metadata.status = "recording";
    autoSyncTriggeredForKey = "";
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

  if (recording.ws_frames.length < MAX_MATCH_WS_FRAMES) {
    recording.ws_frames.push(entry);
  }
  if (info.isGameOver && (recording.metadata.gameplayEvents ?? 0) >= 3) {
    recording.metadata.status = "completed";
    maybeTriggerAutoSync();
    return;
  }
  scheduleFlush();
}

window.addEventListener("hashchange", checkGameSwitch);
// Attach listener BEFORE sending CONTENT_READY_SOURCE so we never miss hook_ready or early frames.
window.addEventListener("message", onWindowMessage);

// Signal MAIN-world ws_hook.js immediately and retry briefly in case content.js ran first.
sendContentReady();
for (const delayMs of [200, 1000, 3000]) {
  window.setTimeout(() => {
    if (!liveHookReady && isContextValid()) {
      sendContentReady();
    }
  }, delayMs);
}

function extractTextWithImgAlt(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) {
    return node.textContent ?? "";
  }
  if (node.nodeType !== Node.ELEMENT_NODE) {
    return "";
  }
  const el = node as Element;
  if (el.tagName === "IMG") {
    const alt = el.getAttribute("alt")?.trim();
    return alt ? ` ${alt} ` : " ";
  }
  let out = "";
  for (const child of el.childNodes) {
    out += extractTextWithImgAlt(child);
  }
  return out;
}

function scanLogNode(el: Element): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  if (!recording.metadata.hasSnapshot) {
    return;
  }
  const dataIndex = el.getAttribute("data-index") ?? "";
  const text = extractTextWithImgAlt(el).replace(/\s+/g, " ").trim();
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
    // Only system game logs (never player chat messages!) may trigger match completion.
    if (entry.kind === "log" && /won the game/i.test(text)) {
      recording.metadata.status = "completed";
      maybeTriggerAutoSync();
      return;
    }
    scheduleFlush();
  }
}

function attachChatObserver(): void {
  if (!isContextValid()) {
    teardownOnInvalidContext();
    return;
  }
  if (chatObserverAttached || !document.body) return;
  chatObserverAttached = true;
  chatObserver = new MutationObserver((mutations) => {
    if (!isContextValid()) {
      teardownOnInvalidContext();
      return;
    }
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
  chatObserver.observe(document.body, { childList: true, subtree: true });
}

if (document.body) {
  attachChatObserver();
} else {
  document.addEventListener("DOMContentLoaded", attachChatObserver, { once: true });
}
