/**
 * Pure MessagePack / JSON decoding and JSON-safety sanitization helpers.
 * Kept free of browser APIs so they can be unit tested directly with Node.
 */
import { ExtData, decode, decodeMulti } from "@msgpack/msgpack";

export type DecodeResult =
  | { ok: true; value: unknown }
  | { ok: false; error: string; byteLength: number; headHex: string };

const MAX_DEPTH = 20;
const HEAD_HEX_BYTES = 24;

function toHexPrefix(bytes: Uint8Array, limit = HEAD_HEX_BYTES): string {
  const end = Math.min(bytes.byteLength, limit);
  const parts: string[] = [];
  for (let i = 0; i < end; i += 1) {
    parts.push(bytes[i].toString(16).padStart(2, "0"));
  }
  return parts.join("");
}

/**
 * Recursively convert decoded MessagePack values (BigInt, Map, Uint8Array, ExtData,
 * non-finite numbers) into plain values safe for postMessage, chrome.storage.local,
 * and JSON.stringify.
 */
export function toJsonSafe(value: unknown, depth = 0): unknown {
  if (depth > MAX_DEPTH) {
    return null;
  }
  if (value === null || value === undefined) {
    return value;
  }
  if (typeof value === "bigint") {
    return value >= BigInt(Number.MIN_SAFE_INTEGER) && value <= BigInt(Number.MAX_SAFE_INTEGER)
      ? Number(value)
      : value.toString();
  }
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string" || typeof value === "boolean") {
    return value;
  }
  if (value instanceof ExtData) {
    return {
      $ext: value.type,
      $len: value.data instanceof Uint8Array ? value.data.byteLength : 0,
    };
  }
  if (value instanceof Uint8Array) {
    return { $binaryLen: value.byteLength };
  }
  if (value instanceof ArrayBuffer) {
    return { $binaryLen: value.byteLength };
  }
  if (ArrayBuffer.isView(value)) {
    return { $binaryLen: value.byteLength };
  }
  if (value instanceof Map) {
    const out: Record<string, unknown> = {};
    for (const [k, v] of value.entries()) {
      out[String(k)] = toJsonSafe(v, depth + 1);
    }
    return out;
  }
  if (Array.isArray(value)) {
    return value.map((item) => toJsonSafe(item, depth + 1));
  }
  if (typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      if (v !== undefined) {
        out[k] = toJsonSafe(v, depth + 1);
      }
    }
    return out;
  }
  return String(value);
}

/**
 * Decode an incoming WebSocket message (JSON text, plain string, or binary MessagePack).
 * Falls back to decodeMulti when trailing bytes or concatenated objects are present.
 */
export function safeDecodeFrame(data: unknown): DecodeResult {
  if (typeof data === "string") {
    try {
      return { ok: true, value: toJsonSafe(JSON.parse(data)) };
    } catch {
      return { ok: true, value: data };
    }
  }

  let bytes: Uint8Array | null = null;
  if (data instanceof ArrayBuffer) {
    bytes = new Uint8Array(data);
  } else if (ArrayBuffer.isView(data)) {
    bytes = new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  }

  if (!bytes) {
    return {
      ok: false,
      error: `Unsupported frame type: ${typeof data}`,
      byteLength: 0,
      headHex: "",
    };
  }

  try {
    return { ok: true, value: toJsonSafe(decode(bytes)) };
  } catch (primaryErr) {
    try {
      const items = Array.from(decodeMulti(bytes));
      if (items.length === 1) {
        return { ok: true, value: toJsonSafe(items[0]) };
      }
      if (items.length > 1) {
        return { ok: true, value: toJsonSafe(items) };
      }
      return {
        ok: false,
        error: "Empty MessagePack payload",
        byteLength: bytes.byteLength,
        headHex: toHexPrefix(bytes),
      };
    } catch {
      return {
        ok: false,
        error: primaryErr instanceof Error ? primaryErr.message : String(primaryErr),
        byteLength: bytes.byteLength,
        headHex: toHexPrefix(bytes),
      };
    }
  }
}
