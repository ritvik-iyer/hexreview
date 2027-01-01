import assert from "node:assert/strict";
import test from "node:test";
import { encode } from "@msgpack/msgpack";
import {
  CONTENT_READY_SOURCE,
  HOOK_VERSION,
  MESSAGE_SOURCE,
  type HookWindowLike,
  installReadOnlyHook,
} from "../src/ws_hook_core.ts";

class FakeWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  static lastInstance: FakeWebSocket | null = null;

  url: string;
  private listeners = new Map<string, Array<(ev: unknown) => void>>();

  constructor(url: string | URL, _protocols?: string | string[]) {
    this.url = String(url);
    FakeWebSocket.lastInstance = this;
  }

  send(_data: unknown): void {
    // intentionally untouched by passive observer
  }

  addEventListener(type: string, cb: (ev: unknown) => void): void {
    const arr = this.listeners.get(type) ?? [];
    arr.push(cb);
    this.listeners.set(type, arr);
  }

  emit(type: string, ev: unknown): void {
    for (const cb of this.listeners.get(type) ?? []) {
      cb(ev);
    }
  }
}

function createFakeWindow(): {
  win: HookWindowLike;
  posted: Array<Record<string, unknown>>;
  triggerMessage: (data: unknown) => void;
} {
  const listeners = new Map<string, Array<(ev: MessageEvent) => void>>();
  const posted: Array<Record<string, unknown>> = [];

  const win: HookWindowLike = {
    WebSocket: FakeWebSocket as unknown as HookWindowLike["WebSocket"],
    location: { href: "https://colonist.io/", origin: "https://colonist.io" },
    addEventListener(type: string, listener: (ev: MessageEvent) => void) {
      const arr = listeners.get(type) ?? [];
      arr.push(listener);
      listeners.set(type, arr);
    },
    postMessage(message: unknown, _targetOrigin: string) {
      const msg = message as Record<string, unknown>;
      posted.push(msg);
      // Deliver synchronously to registered listeners just like content/hook messaging
      for (const listener of listeners.get("message") ?? []) {
        listener({ source: win, data: msg } as unknown as MessageEvent);
      }
    },
  };

  return {
    win,
    posted,
    triggerMessage(data: unknown) {
      for (const listener of listeners.get("message") ?? []) {
        listener({ source: win, data } as unknown as MessageEvent);
      }
    },
  };
}

test("Test A: content loads BEFORE ws_hook (no handshake deadlock)", () => {
  const { win, posted, triggerMessage } = createFakeWindow();
  const received: Array<Record<string, unknown>> = [];

  // Content script attaches and sends CONTENT_READY_SOURCE before ws_hook installs
  win.addEventListener("message", (ev: MessageEvent) => {
    if (ev.data?.source === MESSAGE_SOURCE) {
      received.push(ev.data);
    }
  });
  triggerMessage({ source: CONTENT_READY_SOURCE });

  // Now ws_hook installs late
  installReadOnlyHook(win);

  const ws = new win.WebSocket("wss://socket.svr.colonist.io/game") as unknown as FakeWebSocket;
  ws.emit("open", {});
  ws.emit("message", { data: encode({ id: "130", data: { type: 1, payload: { databaseGameId: "4242" } } }).slice().buffer });
  ws.emit("message", {
    data: encode({
      id: "130",
      data: { type: 4, payload: { gameState: { mapState: { tileHexStates: { "0": { x: 0, y: 0, type: 0 } } } } } },
    }).slice().buffer,
  });
  ws.emit("message", { data: encode({ id: "130", data: { type: 91, payload: { diff: { diceState: { diceThrown: true } } } } }).slice().buffer });

  assert.ok(received.some((m) => m.event === "hook_ready" && m.version === HOOK_VERSION));
  assert.ok(received.some((m) => m.event === "socket_open" && m.url === "wss://socket.svr.colonist.io/game"));
  const frames = received.filter((m) => m.direction === "in");
  assert.equal(frames.length, 3);
  assert.deepEqual(
    frames.map((f) => ((f.payload as { data: { type: number } }).data.type)),
    [1, 4, 91]
  );
  assert.ok(posted.length >= 5);
});

test("Test B: ws_hook loads BEFORE content and replays early type=1 and type=4 frames", () => {
  const { win, triggerMessage } = createFakeWindow();
  installReadOnlyHook(win);

  const ws = new win.WebSocket("wss://socket.svr.colonist.io/game") as unknown as FakeWebSocket;
  ws.emit("open", {});
  ws.emit("message", { data: encode({ id: "130", data: { type: 1, payload: { databaseGameId: "8888" } } }).slice().buffer });
  ws.emit("message", {
    data: encode({
      id: "130",
      data: { type: 4, payload: { gameState: { mapState: { tileHexStates: { "0": { x: 0, y: 0, type: 1 } } } } } },
    }).slice().buffer,
  });

  // Content attaches AFTER frames already arrived
  const receivedAfterAttach: Array<Record<string, unknown>> = [];
  win.addEventListener("message", (ev: MessageEvent) => {
    if (ev.data?.source === MESSAGE_SOURCE) {
      receivedAfterAttach.push(ev.data);
    }
  });
  triggerMessage({ source: CONTENT_READY_SOURCE });

  const replayedTypes = receivedAfterAttach
    .filter((m) => m.direction === "in")
    .map((m) => ((m.payload as { data: { type: number } }).data.type));
  assert.deepEqual(replayedTypes, [1, 4]);
  assert.ok(receivedAfterAttach.some((m) => m.event === "hook_ready"));
});

test("Test C: non-colonist.io WebSocket URLs are still observed", () => {
  const { win } = createFakeWindow();
  const received: Array<Record<string, unknown>> = [];
  win.addEventListener("message", (ev: MessageEvent) => {
    if (ev.data?.source === MESSAGE_SOURCE) {
      received.push(ev.data);
    }
  });
  installReadOnlyHook(win);

  const ws = new win.WebSocket("wss://game-us1.colonist.gg/ws") as unknown as FakeWebSocket;
  ws.emit("open", {});
  ws.emit("message", { data: encode({ id: "130", data: { type: 1, payload: { ok: true } } }).slice().buffer });

  assert.ok(received.some((m) => m.event === "socket_open" && m.url === "wss://game-us1.colonist.gg/ws"));
  assert.equal(received.filter((m) => m.direction === "in").length, 1);
});

test("Test D: fair-play guarantee leaves ws.send strictly untouched", () => {
  const { win } = createFakeWindow();
  installReadOnlyHook(win);

  const ws = new win.WebSocket("wss://socket.svr.colonist.io/game") as unknown as FakeWebSocket;
  assert.equal(ws.send, FakeWebSocket.prototype.send);
  assert.equal(Object.prototype.hasOwnProperty.call(ws, "send"), false);
  assert.equal(win.WebSocket.CONNECTING, FakeWebSocket.CONNECTING);
  assert.equal(win.WebSocket.OPEN, FakeWebSocket.OPEN);
  assert.equal(win.WebSocket.CLOSING, FakeWebSocket.CLOSING);
  assert.equal(win.WebSocket.CLOSED, FakeWebSocket.CLOSED);
  assert.ok(ws instanceof FakeWebSocket);
});
