import assert from "node:assert/strict";
import test from "node:test";
import { inspectColonistFrame, isNoiseFrame } from "../src/ws_protocol.ts";

test("isNoiseFrame filters id=136 heartbeats and pings while preserving game frames", () => {
  assert.equal(isNoiseFrame(null), true);
  assert.equal(isNoiseFrame("ping"), true);
  assert.equal(isNoiseFrame("PONG"), true);
  assert.equal(isNoiseFrame({ id: "136", data: { timestamp: 1700000000 } }), true);
  assert.equal(isNoiseFrame({ id: 136, data: { timestamp: 1700000000 } }), true);

  assert.equal(isNoiseFrame({ id: "130", data: { type: 4, payload: { gameState: {} } } }), false);
  assert.equal(isNoiseFrame({ id: "130", data: { type: 91, payload: { diff: {} } } }), false);
});

test("inspectColonistFrame detects snapshots, fingerprints, meta IDs, rolls, and game over", () => {
  const meta = inspectColonistFrame({
    id: "130",
    data: {
      type: 1,
      payload: { databaseGameId: "998877", playerUserStates: [{ username: "Alex", selectedColor: 1 }] },
    },
  });
  assert.equal(meta.isMeta, true);
  assert.equal(meta.databaseGameId, "998877");
  assert.equal(meta.hasPlayerUsers, true);

  const snap = inspectColonistFrame({
    id: "130",
    data: {
      type: 4,
      payload: {
        gameState: {
          mapState: {
            tileHexStates: {
              "0": { x: 0, y: 0, type: 0, diceNumber: 0 },
              "1": { x: 1, y: 0, type: 1, diceNumber: 6 },
            },
          },
          currentState: { turnState: 0 },
        },
      },
    },
  });
  assert.equal(snap.isFullSnapshot, true);
  assert.equal(snap.isGameOver, false);
  assert.ok(snap.boardFingerprint && snap.boardFingerprint.includes("1,0:1:6"));

  const rollDiff = inspectColonistFrame({
    id: "130",
    data: {
      type: 91,
      payload: {
        diff: {
          diceState: { dice1: 4, dice2: 2, diceThrown: true },
          gameLogState: { "5": { text: { type: 10, firstDice: 4, secondDice: 2 } } },
        },
      },
    },
  });
  assert.equal(rollDiff.isDiff, true);
  assert.equal(rollDiff.hasDiceRoll, true);
  assert.equal(rollDiff.isGameOver, false);

  const endTurnState = inspectColonistFrame({
    id: "130",
    data: { type: 91, payload: { diff: { currentState: { turnState: 3 } } } },
  });
  assert.equal(endTurnState.isGameOver, true);

  const endStateObj = inspectColonistFrame({
    id: "130",
    data: { type: 91, payload: { diff: { endGameState: { winner: 1 } } } },
  });
  assert.equal(endStateObj.isGameOver, true);
});

test("inspectColonistFrame handles structural snapshots, zero databaseGameId, frameType, and type=43 game over", () => {
  const structuralSnap = inspectColonistFrame({
    id: "130",
    data: {
      type: 99,
      payload: {
        databaseGameId: "0",
        gameState: {
          mapState: {
            tileHexStates: {
              "0": { x: 0, y: 0, type: 0, diceNumber: 0 },
            },
          },
        },
      },
    },
  });
  assert.equal(structuralSnap.frameType, 99);
  assert.equal(structuralSnap.isFullSnapshot, true);
  assert.equal(structuralSnap.databaseGameId, undefined);

  const nonEndType43 = inspectColonistFrame({
    id: "130",
    data: { type: "43", payload: { winners: [1] } },
  });
  assert.equal(nonEndType43.frameType, 43);
  assert.equal(nonEndType43.isGameOver, false);

  const logWinner45 = inspectColonistFrame({
    id: "130",
    data: {
      type: 91,
      payload: {
        diff: {
          gameLogState: { "99": { from: 1, text: { type: 45, playerColor: 1 } } },
        },
      },
    },
  });
  assert.equal(logWinner45.isGameOver, true);

  const payloadEndState = inspectColonistFrame({
    id: "130",
    data: { type: 42, payload: { endGameState: { players: { "1": { winningPlayer: true } } } } },
  });
  assert.equal(payloadEndState.isGameOver, true);
});
