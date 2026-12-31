import assert from "node:assert/strict";
import test from "node:test";
import { LogDeduplicator, extractGameIdFromUrl, parseDomLogLine } from "../src/log_parser.ts";

test("LogDeduplicator rejects duplicate data-index entries", () => {
  const dedup = new LogDeduplicator();
  assert.equal(dedup.accept({ dataIndex: "12", text: "Alex rolled 3 and 5", timestamp_ms: 1 }), true);
  assert.equal(dedup.accept({ dataIndex: "12", text: "Alex rolled 3 and 5", timestamp_ms: 2 }), false);
  assert.equal(dedup.accept({ dataIndex: "13", text: "Maya built a road", timestamp_ms: 3 }), true);
  assert.equal(dedup.size, 2);
});

test("parseDomLogLine separates human chat from system game logs", () => {
  const chat = parseDomLogLine("Maya: non-block for 1 ore?", "20", 14, 1000);
  assert.deepEqual(chat, {
    kind: "chat",
    dataIndex: "20",
    turn: 14,
    timestamp_ms: 1000,
    player: "Maya",
    text: "non-block for 1 ore?",
  });

  const roll = parseDomLogLine("Alex rolled 4 and 5", "21", 15, 2000);
  assert.equal(roll?.kind, "log");
  assert.equal(roll?.text, "Alex rolled 4 and 5");

  const empty = parseDomLogLine("   ", "22", 15, 3000);
  assert.equal(empty, null);
});

test("extractGameIdFromUrl parses hash fragments cleanly", () => {
  assert.equal(extractGameIdFromUrl("https://colonist.io/#ab12CD"), "ab12CD");
  assert.equal(extractGameIdFromUrl("https://colonist.io/replay/hojVtqFcL4jMvhY2"), "hojVtqFcL4jMvhY2");
});
