/**
 * Strictly read-only MAIN-world WebSocket observer core for Colonist.io.
 *
 * Fair-play guarantee:
 * - Never wraps or touches ws.send; never sends, modifies, delays, drops, or blocks any frame.
 * - Never touches the DOM or renders any overlay/hint during gameplay.
 * - Always posts decoded frames immediately to avoid content/hook startup deadlocks,
 *   while keeping a bounded early replay buffer in case content.js attaches later.
 */
import { safeDecodeFrame } from "./ws_decode.ts";
import { inspectColonistFrame, isNoiseFrame } from "./ws_protocol.ts";

export const HOOK_VERSION = "0.4.0";
export const MESSAGE_SOURCE = "colonist-review-ws";
export const CONTENT_READY_SOURCE = "colonist-review-content-ready";

const MAX_EARLY_BUFFER = 300;
const MAX_RECENT_META = 15;
const MAX_OPENED_SOCKETS = 20;

export interface WebSocketConstructorLike {
  new (url: string | URL, protocols?: string | string[]): WebSocket;
  prototype: WebSocket;
  readonly CONNECTING: number;
  readonly OPEN: number;
  readonly CLOSING: number;
  readonly CLOSED: number;
  __catanReviewHooked?: boolean;
}

export interface HookWindowLike {
  WebSocket: WebSocketConstructorLike;
  location: { href: string; origin: string };
  postMessage: (message: unknown, targetOrigin: string) => void;
  addEventListener: (
    type: string,
    listener: (event: MessageEvent) => void
  ) => void;
}

function isObservableSocketUrl(url: string, baseHref: string): boolean {
  try {
    const parsed = new URL(url, baseHref);
    return parsed.protocol === "wss:" || parsed.protocol === "ws:";
  } catch {
    return false;
  }
}

export function installReadOnlyHook(win: HookWindowLike): void {
  const OriginalWebSocket = win.WebSocket;
  if (!OriginalWebSocket || OriginalWebSocket.__catanReviewHooked) {
    return;
  }

  const targetOrigin =
    win.location.origin && win.location.origin !== "null" ? win.location.origin : "*";

  let frameSeq = 0;
  let contentReady = false;
  let latestSnapshot: Record<string, unknown> | null = null;
  const recentMeta: Array<Record<string, unknown>> = [];
  const earlyBuffer: Array<Record<string, unknown>> = [];
  const openedSockets: string[] = [];
  const observedSockets = new WeakSet<object>();

  function recordSocketUrl(url: string): void {
    if (!url || openedSockets.includes(url)) return;
    if (openedSockets.length >= MAX_OPENED_SOCKETS) {
      openedSockets.shift();
    }
    openedSockets.push(url);
  }

  function postToContent(msg: Record<string, unknown>): void {
    try {
      win.postMessage(msg, targetOrigin);
    } catch {
      // Never break page execution if postMessage fails
    }
  }

  function postHookReady(): void {
    postToContent({
      source: MESSAGE_SOURCE,
      event: "hook_ready",
      version: HOOK_VERSION,
      socketsOpened: [...openedSockets],
      timestamp_ms: Date.now(),
    });
  }

  function dispatchFrame(msg: Record<string, unknown>, isSnapshot: boolean, isMetaLike: boolean): void {
    if (isSnapshot) {
      latestSnapshot = msg;
    }
    if (isMetaLike) {
      recentMeta.push(msg);
      if (recentMeta.length > MAX_RECENT_META) {
        recentMeta.shift();
      }
    }
    if (!contentReady) {
      if (earlyBuffer.length >= MAX_EARLY_BUFFER) {
        earlyBuffer.shift();
      }
      earlyBuffer.push(msg);
    }
    // Always post immediately — never block delivery on contentReady.
    postToContent(msg);
  }

  win.addEventListener("message", (event: MessageEvent) => {
    const srcMatches = event.source === undefined || event.source === (win as unknown as Window);
    if (!srcMatches || event.data?.source !== CONTENT_READY_SOURCE) {
      return;
    }
    const wasReady = contentReady;
    contentReady = true;
    postHookReady();

    if (!wasReady) {
      const replayedSeqs = new Set<unknown>();
      for (const m of recentMeta) {
        replayedSeqs.add(m.frame_seq);
        postToContent(m);
      }
      if (latestSnapshot && !replayedSeqs.has(latestSnapshot.frame_seq)) {
        replayedSeqs.add(latestSnapshot.frame_seq);
        postToContent(latestSnapshot);
      }
      for (const buffered of earlyBuffer) {
        if (!replayedSeqs.has(buffered.frame_seq)) {
          postToContent(buffered);
        }
      }
      earlyBuffer.length = 0;
    }
  });

  function handleDecodedPayload(url: string, raw: unknown): void {
    const result = safeDecodeFrame(raw);
    if (!result.ok) {
      postToContent({
        source: MESSAGE_SOURCE,
        event: "decode_error",
        url,
        error: result.error,
        byteLength: result.byteLength,
        headHex: result.headHex,
        timestamp_ms: Date.now(),
      });
      return;
    }

    if (isNoiseFrame(result.value)) {
      return;
    }

    const info = inspectColonistFrame(result.value);
    frameSeq += 1;
    const msg: Record<string, unknown> = {
      source: MESSAGE_SOURCE,
      direction: "in",
      url,
      frame_seq: frameSeq,
      timestamp_ms: Date.now(),
      payload: result.value,
    };
    dispatchFrame(msg, info.isFullSnapshot, info.isMeta || info.hasPlayerUsers);
  }

  function observeSocket(ws: WebSocket, rawUrl: string): void {
    if (!ws || typeof ws !== "object" || observedSockets.has(ws)) {
      return;
    }
    if (!isObservableSocketUrl(rawUrl, win.location.href)) {
      return;
    }
    observedSockets.add(ws);
    recordSocketUrl(rawUrl);

    postToContent({
      source: MESSAGE_SOURCE,
      event: "socket_open",
      url: rawUrl,
      timestamp_ms: Date.now(),
    });

    ws.addEventListener("message", (event: MessageEvent) => {
      const data = event.data;
      if (typeof Blob !== "undefined" && data instanceof Blob) {
        data
          .arrayBuffer()
          .then((buf) => handleDecodedPayload(rawUrl, buf))
          .catch((err) => {
            postToContent({
              source: MESSAGE_SOURCE,
              event: "decode_error",
              url: rawUrl,
              error: err instanceof Error ? err.message : "Blob read failed",
              byteLength: data.size,
              headHex: "",
              timestamp_ms: Date.now(),
            });
          });
        return;
      }
      handleDecodedPayload(rawUrl, data);
    });

    ws.addEventListener("open", () => {
      recordSocketUrl(rawUrl);
      postToContent({
        source: MESSAGE_SOURCE,
        event: "socket_open",
        url: rawUrl,
        timestamp_ms: Date.now(),
      });
    });

    ws.addEventListener("close", () => {
      postToContent({
        source: MESSAGE_SOURCE,
        event: "socket_close",
        url: rawUrl,
        timestamp_ms: Date.now(),
      });
    });
  }

  function HookedWebSocket(url: string | URL, protocols?: string | string[]): WebSocket {
    const ws =
      protocols !== undefined
        ? new OriginalWebSocket(url, protocols)
        : new OriginalWebSocket(url);
    observeSocket(ws, typeof url === "string" ? url : String(url));
    return ws;
  }

  HookedWebSocket.prototype = OriginalWebSocket.prototype;
  Object.defineProperties(HookedWebSocket, {
    CONNECTING: { value: OriginalWebSocket.CONNECTING },
    OPEN: { value: OriginalWebSocket.OPEN },
    CLOSING: { value: OriginalWebSocket.CLOSING },
    CLOSED: { value: OriginalWebSocket.CLOSED },
  });
  (HookedWebSocket as unknown as WebSocketConstructorLike).__catanReviewHooked = true;
  win.WebSocket = HookedWebSocket as unknown as WebSocketConstructorLike;

  // Announce presence immediately so content.js knows the hook is alive regardless of load order.
  postHookReady();
}
