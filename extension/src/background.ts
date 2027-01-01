/**
 * MV3 background service worker for HexReview Passive Match Recorder.
 * Updates toolbar badge and syncs finished matches to the local review backend.
 */
const API_BASE = "http://127.0.0.1:8000";
const REVIEW_APP_BASE = "http://localhost:5173";

function refreshMatchCountBadge(): void {
  chrome.storage.local.get(null, (all) => {
    const count = Object.keys(all).filter((k) => k.startsWith("match:")).length;
    chrome.action.setBadgeText({ text: count > 0 ? String(count) : "" });
    chrome.action.setBadgeBackgroundColor({ color: "#2563EB" });
  });
}

async function uploadMatchToBackend(
  key: string,
  openTab: boolean
): Promise<{ ok: boolean; matchId?: string; error?: string }> {
  const res = await chrome.storage.local.get([key]);
  const payload = res[key];
  if (!payload) {
    return { ok: false, error: "Recorded match not found in local storage." };
  }
  if (payload.metadata?.status === "recording") {
    return { ok: false, error: "Strictly post-game only: wait until the match finishes." };
  }
  try {
    const resp = await fetch(`${API_BASE}/api/matches/import`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const text = await resp.text();
      if (payload.metadata) {
        payload.metadata.syncStatus = "error";
        await chrome.storage.local.set({ [key]: payload });
      }
      return { ok: false, error: `Backend HTTP ${resp.status}: ${text.slice(0, 120)}` };
    }
    const report = await resp.json();
    const matchId: string | undefined = report?.match_meta?.match_id;
    if (payload.metadata && matchId) {
      payload.metadata.syncStatus = "synced";
      payload.metadata.syncedMatchId = matchId;
      payload.metadata.syncedAt = new Date().toISOString();
      await chrome.storage.local.set({ [key]: payload });
    }
    chrome.action.setBadgeText({ text: "✓" });
    chrome.action.setBadgeBackgroundColor({ color: "#16A34A" });
    if (openTab && matchId) {
      await chrome.tabs.create({ url: `${REVIEW_APP_BASE}/?match=${encodeURIComponent(matchId)}` });
    }
    return { ok: true, matchId };
  } catch {
    if (payload.metadata) {
      payload.metadata.syncStatus = "offline";
      await chrome.storage.local.set({ [key]: payload });
    }
    return {
      ok: false,
      error: `Could not reach local backend at ${API_BASE}. Start it with "make start".`,
    };
  }
}

chrome.runtime.onInstalled.addListener(() => {
  refreshMatchCountBadge();
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "RECORDING_PROGRESS") {
    if (message.status === "recording") {
      chrome.action.setBadgeText({ text: "REC" });
      chrome.action.setBadgeBackgroundColor({ color: "#C93B2B" });
    } else {
      refreshMatchCountBadge();
    }
    return false;
  }

  if (message?.type === "AUTO_SYNC_MATCH" && message.key) {
    chrome.storage.local.get(["autoSync"], async (cfg) => {
      if (cfg.autoSync === false) {
        refreshMatchCountBadge();
        sendResponse({ ok: false, skipped: true });
        return;
      }
      const result = await uploadMatchToBackend(message.key, false);
      sendResponse(result);
    });
    return true;
  }

  if (message?.type === "UPLOAD_AND_REVIEW" && message.key) {
    uploadMatchToBackend(message.key, true).then(sendResponse);
    return true;
  }

  if (message?.type === "OPEN_SYNCED_REVIEW" && message.matchId) {
    chrome.tabs
      .create({ url: `${REVIEW_APP_BASE}/?match=${encodeURIComponent(message.matchId)}` })
      .then(() => sendResponse({ ok: true }))
      .catch(() => sendResponse({ ok: false }));
    return true;
  }

  if (message?.type === "REFRESH_BADGE") {
    refreshMatchCountBadge();
    return false;
  }

  return false;
});
