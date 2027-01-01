/**
 * Pure, DOM-free helpers for inspecting decoded Colonist.io MessagePack frames.
 * Kept free of browser APIs so they can be unit tested directly with Node's test runner.
 */

export interface ColonistFrameInfo {
  frameType?: string | number;
  isFullSnapshot: boolean;
  isDiff: boolean;
  isMeta: boolean;
  hasPlayerUsers: boolean;
  databaseGameId?: string;
  isGameOver: boolean;
  hasDiceRoll: boolean;
  hasBoardChange: boolean;
  boardFingerprint?: string;
}

function asRecord(val: unknown): Record<string, unknown> | null {
  return val !== null && typeof val === "object" && !Array.isArray(val)
    ? (val as Record<string, unknown>)
    : null;
}

/** Return true for heartbeat/keepalive frames that should never be stored. */
export function isNoiseFrame(decoded: unknown): boolean {
  if (decoded === null || decoded === undefined) return true;
  if (typeof decoded === "string") {
    const low = decoded.trim().toLowerCase();
    return low === "" || low === "ping" || low === "pong";
  }
  const obj = asRecord(decoded);
  if (!obj) return false;
  if (obj.id === "136" || obj.id === 136) return true;
  return false;
}

function computeBoardFingerprint(gameState: Record<string, unknown>): string | undefined {
  const mapState = asRecord(gameState.mapState);
  const hexes = asRecord(mapState?.tileHexStates);
  if (!hexes) return undefined;
  const entries = Object.values(hexes)
    .map((h) => asRecord(h))
    .filter((h): h is Record<string, unknown> => h !== null)
    .map((h) => `${h.x},${h.y}:${h.type}:${h.diceNumber ?? 0}`)
    .sort();
  return entries.length > 0 ? entries.join("|") : undefined;
}

export function inspectColonistFrame(decoded: unknown): ColonistFrameInfo {
  const empty: ColonistFrameInfo = {
    isFullSnapshot: false,
    isDiff: false,
    isMeta: false,
    hasPlayerUsers: false,
    isGameOver: false,
    hasDiceRoll: false,
    hasBoardChange: false,
  };
  const msg = asRecord(decoded);
  if (!msg) return empty;

  const data = asRecord(msg.data) ?? msg;
  const rawType = data.type;
  const frameType: number | undefined =
    typeof rawType === "number"
      ? rawType
      : typeof rawType === "string" && rawType.trim() !== "" && !Number.isNaN(Number(rawType))
        ? Number(rawType)
        : undefined;
  const payload = asRecord(data.payload) ?? data;

  const isMeta = frameType === 1;
  const rawId =
    payload.databaseGameId !== undefined && payload.databaseGameId !== null
      ? String(payload.databaseGameId).trim()
      : "";
  const databaseGameId = rawId !== "" && rawId !== "0" ? rawId : undefined;

  const gameState = asRecord(payload.gameState) ?? asRecord(data.gameState);
  const gameStateMap = asRecord(gameState?.mapState);
  const isFullSnapshot =
    (frameType === 4 && gameState !== null) ||
    (gameState !== null && gameStateMap?.tileHexStates !== undefined);

  const diff = asRecord(payload.diff) ?? asRecord(data.diff);
  const isDiff =
    (frameType === 91 && diff !== null) ||
    (diff !== null &&
      (diff.currentState !== undefined ||
        diff.mapState !== undefined ||
        diff.gameLogState !== undefined ||
        diff.diceState !== undefined ||
        diff.playerStates !== undefined));

  const hasPlayerUsers =
    Array.isArray(payload.playerUserStates) ||
    Boolean(asRecord(payload.playerUserStates)) ||
    Boolean(gameState && (Array.isArray(gameState.playerUserStates) || asRecord(gameState.playerUserStates))) ||
    Boolean(diff && (Array.isArray(diff.playerUserStates) || asRecord(diff.playerUserStates)));

  const hasEndGameState =
    Boolean(payload.endGameState) ||
    Boolean(data.endGameState) ||
    Boolean(gameState?.endGameState) ||
    Boolean(diff?.endGameState);

  let isGameOver = hasEndGameState;
  let hasDiceRoll = false;
  let hasBoardChange = false;
  let boardFingerprint: string | undefined;

  if (isFullSnapshot && gameState) {
    boardFingerprint = computeBoardFingerprint(gameState);
    const curr = asRecord(gameState.currentState);
    isGameOver = isGameOver || curr?.turnState === 3;
  }

  if (isDiff && diff) {
    const curr = asRecord(diff.currentState);
    isGameOver = isGameOver || curr?.turnState === 3;

    const dice = asRecord(diff.diceState);
    const logState = asRecord(diff.gameLogState);
    let logHasRoll = false;
    let logHasWinner = false;
    if (logState) {
      for (const entry of Object.values(logState)) {
        const e = asRecord(entry);
        const txt = asRecord(e?.text);
        if (txt?.type === 10) logHasRoll = true;
        if (txt?.type === 45) logHasWinner = true;
      }
    }
    isGameOver = isGameOver || logHasWinner;
    hasDiceRoll = dice?.diceThrown === true || logHasRoll;

    const mapDiff = asRecord(diff.mapState);
    const corners = asRecord(mapDiff?.tileCornerStates);
    const edges = asRecord(mapDiff?.tileEdgeStates);
    hasBoardChange = Boolean(
      (corners && Object.keys(corners).length > 0) ||
      (edges && Object.keys(edges).length > 0)
    );
  }

  return {
    ...(frameType !== undefined ? { frameType } : {}),
    isFullSnapshot,
    isDiff,
    isMeta,
    hasPlayerUsers,
    databaseGameId,
    isGameOver,
    hasDiceRoll,
    hasBoardChange,
    boardFingerprint,
  };
}
