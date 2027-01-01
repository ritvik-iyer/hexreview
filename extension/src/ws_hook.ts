/**
 * Strictly read-only MAIN-world WebSocket observer for Colonist.io.
 *
 * Fair-play guarantee:
 * - Never sends, modifies, delays, drops, or blocks any WebSocket frame.
 * - Never touches the DOM or renders any overlay/hint during gameplay.
 * - Decodes MessagePack binary frames passively and posts them to the
 *   isolated content script solely for post-game match review recording.
 */
import { decode } from "@msgpack/msgpack";
import { isNoiseFrame } from "./ws_protocol";

const MESSAGE_SOURCE = "colonist-review-ws";
const CONTENT_READY_SOURCE = "colonist-review-content-ready";
const MAX_EARLY_BUFFER = 500;

function isColonistGameSocket(url: string): boolean {
  try {
    const parsed = new URL(url, window.location.href);
    return parsed.hostname.includes("colonist.io") && (parsed.protocol === "wss:" || parsed.protocol === "ws:");
  } catch {
    return false;
  }
}

function safeDecodeFrame(data: unknown): unknown {
  if (typeof data === "string") {
    try {
      return JSON.parse(data);
    } catch {
      return data;
    }
  }
  if (data instanceof ArrayBuffer) {
    try {
      return decode(new Uint8Array(data));
    } catch {
      return null;
    }
  }
  if (ArrayBuffer.isView(data)) {
    try {
      return decode(new Uint8Array(data.buffer, data.byteOffset, data.byteLength));
    } catch {
      return null;
    }
  }
  return null;
}

function installReadOnlyHook(): void {
  const OriginalWebSocket = window.WebSocket;
  if (!OriginalWebSocket || (OriginalWebSocket as { __catanReviewHooked?: boolean }).__catanReviewHooked) {
    return;
  }

  let frameSeq = 0;
  let contentReady = false;
  const earlyBuffer: Array<Record<string, unknown>> = [];

  function dispatch(msg: Record<string, unknown>): void {
    if (!contentReady) {
      if (earlyBuffer.length >= MAX_EARLY_BUFFER) {
        earlyBuffer.shift();
      }
      earlyBuffer.push(msg);
      return;
    }
    window.postMessage(msg, window.location.origin);
  }

  window.addEventListener("message", (event: MessageEvent) => {
    if (event.source !== window || event.data?.source !== CONTENT_READY_SOURCE) {
      return;
    }
    if (!contentReady) {
      contentReady = true;
      for (const buffered of earlyBuffer) {
        window.postMessage(buffered, window.location.origin);
      }
      earlyBuffer.length = 0;
    }
  });

  function forwardDecoded(url: string, decoded: unknown): void {
    if (isNoiseFrame(decoded)) return;
    frameSeq += 1;
    dispatch({
      source: MESSAGE_SOURCE,
      direction: "in",
      url,
      frame_seq: frameSeq,
      timestamp_ms: Date.now(),
      payload: decoded,
    });
  }

  const ProxiedWebSocket = new Proxy(OriginalWebSocket, {
    construct(target, args, newTarget) {
      const ws: WebSocket = Reflect.construct(target, args, newTarget);
      const url = typeof args[0] === "string" ? args[0] : String(args[0] ?? "");

      if (isColonistGameSocket(url)) {
        ws.addEventListener("message", (event: MessageEvent) => {
          const raw = event.data;
          if (raw instanceof Blob) {
            raw
              .arrayBuffer()
              .then((buf) => forwardDecoded(url, safeDecodeFrame(buf)))
              .catch(() => {
                // Ignore unparseable frames silently
              });
            return;
          }
          forwardDecoded(url, safeDecodeFrame(raw));
        });

        ws.addEventListener("open", () => {
          dispatch({
            source: MESSAGE_SOURCE,
            event: "socket_open",
            url,
            timestamp_ms: Date.now(),
          });
        });

        ws.addEventListener("close", () => {
          dispatch({
            source: MESSAGE_SOURCE,
            event: "socket_close",
            url,
            timestamp_ms: Date.now(),
          });
        });
      }

      return ws;
    },
  });

  (ProxiedWebSocket as { __catanReviewHooked?: boolean }).__catanReviewHooked = true;
  window.WebSocket = ProxiedWebSocket;
}

installReadOnlyHook();
