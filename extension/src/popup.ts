interface StoredMatchRecord {
  metadata?: {
    gameId: string;
    title: string;
    created_at: string;
    eventCount: number;
    status: string;
    account?: string;
    youPlayerName?: string;
  };
  ws_frames?: unknown[];
  dom_logs?: unknown[];
}

const listEl = document.getElementById("matches-list") as HTMLDivElement;
const statusEl = document.getElementById("status-msg") as HTMLParagraphElement;
const clearBtn = document.getElementById("clear-all-btn") as HTMLButtonElement;
const accountInput = document.getElementById("active-account-input") as HTMLInputElement;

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

chrome.storage.local.get(["activeAccount"], (res) => {
  if (typeof res.activeAccount === "string") {
    accountInput.value = res.activeAccount;
  }
});

accountInput.addEventListener("change", () => {
  const cleaned = accountInput.value.trim();
  accountInput.value = cleaned;
  chrome.storage.local.set({ activeAccount: cleaned }, () => {
    setStatus(cleaned ? `Tagging future matches as @${cleaned}.` : "Account tag cleared.");
  });
});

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
      empty.textContent = "No matches recorded yet. Play a game on colonist.io and return here afterward.";
      listEl.appendChild(empty);
      return;
    }

    for (const { key, value } of entries) {
      const meta = value.metadata;
      const card = document.createElement("div");
      card.className = "match-card";

      const title = document.createElement("div");
      title.className = "match-title";
      title.textContent = meta?.title ?? key;

      const info = document.createElement("div");
      info.className = "match-meta";
      const count = meta?.eventCount ?? ((value.ws_frames?.length ?? 0) + (value.dom_logs?.length ?? 0));
      const dateStr = meta?.created_at ? new Date(meta.created_at).toLocaleString() : "";
      const acctTag = meta?.account || meta?.youPlayerName;
      info.textContent = `${acctTag ? `@${acctTag} · ` : ""}${count} events · ${meta?.status ?? "saved"} · ${dateStr}`;

      const actions = document.createElement("div");
      actions.className = "match-actions";

      const reviewBtn = document.createElement("button");
      reviewBtn.type = "button";
      reviewBtn.className = "primary";
      reviewBtn.textContent = "Review Locally";
      reviewBtn.addEventListener("click", () => {
        const activeAcct = accountInput.value.trim();
        const doUpload = () => {
          setStatus("Sending match to local review app...");
          chrome.runtime.sendMessage({ type: "UPLOAD_AND_REVIEW", key }, (resp) => {
            if (resp?.ok) {
              setStatus("Opened in CatanReview!");
            } else {
              setStatus(resp?.error ?? "Upload failed.");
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
      });

      const exportBtn = document.createElement("button");
      exportBtn.type = "button";
      exportBtn.className = "secondary";
      exportBtn.textContent = "Export JSON";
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

      actions.append(reviewBtn, exportBtn);
      card.append(title, info, actions);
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
