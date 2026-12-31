/**
 * MV3 background service worker for CatanReview Passive Match Recorder.
 * Updates toolbar badge and handles optional POST to local review backend.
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

  if (message?.type === "UPLOAD_AND_REVIEW" && message.key) {
    chrome.storage.local.get([message.key], async (res) => {
      const payload = res[message.key];
      if (!payload) {
        sendResponse({ ok: false, error: "Recorded match not found in local storage." });
        return;
      }
      try {
        const resp = await fetch(`${API_BASE}/api/matches/import`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (!resp.ok) {
          const text = await resp.text();
          sendResponse({ ok: false, error: `Backend HTTP ${resp.status}: ${text.slice(0, 120)}` });
          return;
        }
        const report = await resp.json();
        const matchId = report?.match_meta?.match_id;
        await chrome.tabs.create({ url: `${REVIEW_APP_BASE}/?match=${encodeURIComponent(matchId)}` });
        sendResponse({ ok: true, matchId });
      } catch (err) {
        sendResponse({
          ok: false,
          error: `Could not reach local backend at ${API_BASE}. Start it with "make dev-backend".`,
        });
      }
    });
    return true; // keep channel open for async sendResponse
  }

  if (message?.type === "REFRESH_BADGE") {
    refreshMatchCountBadge();
    return false;
  }

  return false;
});
