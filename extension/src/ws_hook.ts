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

const MESSAGE_SOURCE = "colonist-review-ws";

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
              .then((buf) => {
                const decoded = safeDecodeFrame(buf);
                if (decoded !== null) {
                  window.postMessage(
                    {
                      source: MESSAGE_SOURCE,
                      direction: "in",
                      url,
                      timestamp_ms: Date.now(),
                      payload: decoded,
                    },
                    window.location.origin
                  );
                }
              })
              .catch(() => {
                // Ignore unparseable frames silently
              });
            return;
          }
          const decoded = safeDecodeFrame(raw);
          if (decoded !== null) {
            window.postMessage(
              {
                source: MESSAGE_SOURCE,
                direction: "in",
                url,
                timestamp_ms: Date.now(),
                payload: decoded,
              },
              window.location.origin
            );
          }
        });

        ws.addEventListener("open", () => {
          window.postMessage(
            { source: MESSAGE_SOURCE, event: "socket_open", url, timestamp_ms: Date.now() },
            window.location.origin
          );
        });

        ws.addEventListener("close", () => {
          window.postMessage(
            { source: MESSAGE_SOURCE, event: "socket_close", url, timestamp_ms: Date.now() },
            window.location.origin
          );
        });
      }

      return ws;
    },
  });

  (ProxiedWebSocket as { __catanReviewHooked?: boolean }).__catanReviewHooked = true;
  window.WebSocket = ProxiedWebSocket;
}

installReadOnlyHook();
