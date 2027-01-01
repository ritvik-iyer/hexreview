import assert from "node:assert/strict";
import test from "node:test";
import { ExtData, encode } from "@msgpack/msgpack";
import { safeDecodeFrame, toJsonSafe } from "../src/ws_decode.ts";

test("safeDecodeFrame decodes MessagePack integer map keys cleanly", () => {
  // Hand-crafted msgpack: fixmap(1) -> int key 0 -> fixmap(2) -> "x": 1, "y": -2
  const bytes = new Uint8Array([
    0x81, // map(1)
    0x00, // key 0
    0x82, // map(2)
    0xa1, 0x78, 0x01, // "x": 1
    0xa1, 0x79, 0xfe, // "y": -2
  ]);
  const res = safeDecodeFrame(bytes);
  assert.equal(res.ok, true);
  assert.deepEqual(res.value, { "0": { x: 1, y: -2 } });
  assert.equal(JSON.stringify(res.value), '{"0":{"x":1,"y":-2}}');
});

test("toJsonSafe sanitizes BigInt, Map, Uint8Array, ExtData, and non-finite numbers", () => {
  const m = new Map<unknown, unknown>([
    [1, "wood"],
    [2, BigInt(42)],
  ]);
  const input = {
    smallBig: BigInt(123),
    hugeBig: BigInt("99999999999999999999"),
    map: m,
    raw: new Uint8Array([1, 2, 3, 4]),
    ext: new ExtData(7, new Uint8Array([9, 8])),
    nanVal: Number.NaN,
    infVal: Number.POSITIVE_INFINITY,
  };
  const safe = toJsonSafe(input);
  const json = JSON.parse(JSON.stringify(safe));
  assert.deepEqual(json, {
    smallBig: 123,
    hugeBig: "99999999999999999999",
    map: { "1": "wood", "2": 42 },
    raw: { $binaryLen: 4 },
    ext: { $ext: 7, $len: 2 },
    nanVal: null,
    infVal: null,
  });
});

test("safeDecodeFrame falls back to decodeMulti for trailing bytes and concatenated frames", () => {
  const first = encode({ id: "130", data: { type: 4, payload: { ok: true } } });
  const second = encode({ id: "130", data: { type: 91, payload: { diff: { step: 2 } } } });
  const combined = new Uint8Array(first.length + second.length);
  combined.set(first, 0);
  combined.set(second, first.length);

  const res = safeDecodeFrame(combined.buffer);
  assert.equal(res.ok, true);
  assert.ok(Array.isArray(res.value));
  assert.equal((res.value as unknown[]).length, 2);
});

test("safeDecodeFrame parses JSON strings and falls back to raw strings", () => {
  const jsonRes = safeDecodeFrame('{"hello":"world"}');
  assert.equal(jsonRes.ok, true);
  assert.deepEqual(jsonRes.value, { hello: "world" });

  const textRes = safeDecodeFrame("pong");
  assert.equal(textRes.ok, true);
  assert.equal(textRes.value, "pong");
});

test("safeDecodeFrame reports error metadata and hex prefix for malformed binary", () => {
  // 0xc1 is the reserved invalid MessagePack prefix
  const bad = new Uint8Array([0xc1, 0xde, 0xad, 0xbe, 0xef]);
  const res = safeDecodeFrame(bad);
  assert.equal(res.ok, false);
  assert.equal(res.byteLength, 5);
  assert.equal(res.headHex, "c1deadbeef");
  assert.ok(res.error.length > 0);
});
