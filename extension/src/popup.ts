interface StoredMatchRecord {
  metadata?: {
    gameId: string;
    title: string;
    created_at: string;
    eventCount: number;
    status: string;
    account?: string;
    youPlayerName?: string;
    hasSnapshot?: boolean;
    syncStatus?: "pending" | "synced" | "offline" | "error";
    syncedMatchId?: string;
    syncedAt?: string;
  };
  ws_frames?: unknown[];
  dom_logs?: unknown[];
}

const listEl = document.getElementById("matches-list") as HTMLDivElement;
const statusEl = document.getElementById("status-msg") as HTMLParagraphElement;
const clearBtn = document.getElementById("clear-all-btn") as HTMLButtonElement;
const accountInput = document.getElementById("active-account-input") as HTMLInputElement;
const autoSyncToggle = document.getElementById("auto-sync-toggle") as HTMLInputElement;

function setStatus(msg: string): void {
  statusEl.textContent = msg;
}

function downloadJson(filename: string, data: unknown): void {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

chrome.storage.local.get(["activeAccount", "autoSync"], (res) => {
  if (typeof res.activeAccount === "string") {
    accountInput.value = res.activeAccount;
  }
  autoSyncToggle.checked = res.autoSync !== false;
});

accountInput.addEventListener("change", () => {
  const cleaned = accountInput.value.trim();
  accountInput.value = cleaned;
  chrome.storage.local.set({ activeAccount: cleaned }, () => {
    setStatus(cleaned ? `Tagging future matches as @${cleaned}.` : "Account tag cleared.");
  });
});

autoSyncToggle.addEventListener("change", () => {
  const enabled = autoSyncToggle.checked;
  chrome.storage.local.set({ autoSync: enabled }, () => {
    setStatus(
      enabled
        ? "Auto-sync enabled: finished games upload automatically."
        : "Auto-sync paused: use Review Locally to send matches."
    );
  });
});

function getStatusChip(meta: StoredMatchRecord["metadata"]): { label: string; cls: string } {
  if (meta?.syncStatus === "synced" && meta.syncedMatchId) {
    return { label: "Synced", cls: "chip synced" };
  }
  if (meta?.status === "recording") {
    return { label: "Recording", cls: "chip recording" };
  }
  if (meta?.syncStatus === "offline" || meta?.syncStatus === "error") {
    return { label: "Offline", cls: "chip offline" };
  }
  return { label: "Captured", cls: "chip" };
}

function uploadAndOpen(key: string, value: StoredMatchRecord): void {
  const activeAcct = accountInput.value.trim();
  const doUpload = () => {
    setStatus("Syncing match to local review app...");
    chrome.runtime.sendMessage({ type: "UPLOAD_AND_REVIEW", key }, (resp) => {
      if (resp?.ok) {
        setStatus("Synced and opened in CatanReview!");
        renderMatches();
      } else {
        setStatus(resp?.error ?? "Upload failed.");
        renderMatches();
      }
    });
  };
  if (activeAcct && value.metadata && value.metadata.account !== activeAcct) {
    value.metadata.account = activeAcct;
    value.metadata.youPlayerName = activeAcct;
    chrome.storage.local.set({ [key]: value }, doUpload);
  } else {
    doUpload();
  }
}

function renderMatches(): void {
  chrome.storage.local.get(null, (all) => {
    const entries = Object.entries(all)
      .filter(([k]) => k.startsWith("match:"))
      .map(([key, value]) => ({ key, value: value as StoredMatchRecord }))
      .sort((a, b) => {
        const ta = Date.parse(a.value.metadata?.created_at ?? "0");
        const tb = Date.parse(b.value.metadata?.created_at ?? "0");
        return tb - ta;
      });

    listEl.innerHTML = "";
    if (entries.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No matches recorded yet. Play a game on colonist.io and it will auto-sync here.";
      listEl.appendChild(empty);
      return;
    }

    for (const { key, value } of entries) {
      const meta = value.metadata;
      const card = document.createElement("div");
      card.className = "match-card";

      const head = document.createElement("div");
      head.className = "match-card-head";

      const title = document.createElement("div");
      title.className = "match-title";
      title.textContent = meta?.title ?? key;

      const chipInfo = getStatusChip(meta);
      const chip = document.createElement("span");
      chip.className = chipInfo.cls;
      chip.textContent = chipInfo.label;

      head.append(title, chip);

      const info = document.createElement("div");
      info.className = "match-meta";
      const count = meta?.eventCount ?? ((value.ws_frames?.length ?? 0) + (value.dom_logs?.length ?? 0));
      const snapLabel = meta?.hasSnapshot === true ? "full board" : meta?.hasSnapshot === false ? "no snapshot" : "";
      const dateStr = meta?.created_at ? new Date(meta.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
      const acctTag = meta?.account || meta?.youPlayerName;
      info.textContent = [acctTag ? `@${acctTag}` : "", `${count} frames`, snapLabel, dateStr]
        .filter(Boolean)
        .join(" · ");

      const actions = document.createElement("div");
      actions.className = "match-actions";

      const isSynced = Boolean(meta?.syncStatus === "synced" && meta.syncedMatchId);
      const primaryBtn = document.createElement("button");
      primaryBtn.type = "button";
      primaryBtn.className = "primary";
      primaryBtn.textContent = isSynced ? "Open Review" : "Review Locally";
      primaryBtn.addEventListener("click", () => {
        if (isSynced && meta?.syncedMatchId) {
          chrome.runtime.sendMessage(
            { type: "OPEN_SYNCED_REVIEW", matchId: meta.syncedMatchId },
            () => setStatus("Opened review!")
          );
        } else {
          uploadAndOpen(key, value);
        }
      });

      const resyncBtn = document.createElement("button");
      resyncBtn.type = "button";
      resyncBtn.className = "secondary";
      resyncBtn.textContent = "Re-sync";
      resyncBtn.addEventListener("click", () => uploadAndOpen(key, value));

      const exportBtn = document.createElement("button");
      exportBtn.type = "button";
      exportBtn.className = "secondary";
      exportBtn.textContent = "JSON";
      exportBtn.addEventListener("click", () => {
        const activeAcct = accountInput.value.trim();
        const payload = activeAcct
          ? {
              ...value,
              metadata: {
                ...value.metadata,
                account: value.metadata?.account || activeAcct,
                youPlayerName: value.metadata?.youPlayerName || activeAcct,
              },
            }
          : value;
        downloadJson(`colonist-match-${meta?.gameId ?? "export"}.json`, payload);
        setStatus("Exported JSON file.");
      });

      actions.append(primaryBtn, ...(isSynced ? [resyncBtn] : []), exportBtn);
      card.append(head, info, actions);
      listEl.appendChild(card);
    }
  });
}

clearBtn.addEventListener("click", () => {
  chrome.storage.local.get(null, (all) => {
    const keys = Object.keys(all).filter((k) => k.startsWith("match:"));
    chrome.storage.local.remove(keys, () => {
      chrome.runtime.sendMessage({ type: "REFRESH_BADGE" });
      setStatus("Cleared local recordings.");
      renderMatches();
    });
  });
});

renderMatches();
