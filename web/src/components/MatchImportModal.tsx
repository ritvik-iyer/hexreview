import React, { useRef, useState } from "react";
import { importMatch } from "../api";
import type { AccountSummary, ReviewReport } from "../types";

interface MatchImportModalProps {
  accounts: AccountSummary[];
  defaultAccount?: string;
  onClose: () => void;
  onImported: (report: ReviewReport) => void;
}

export const MatchImportModal: React.FC<MatchImportModalProps> = ({
  accounts,
  defaultAccount = "",
  onClose,
  onImported,
}) => {
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [accountOverride, setAccountOverride] = useState(defaultAccount);
  const [dragOver, setDragOver] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleFile = async (file: File) => {
    setError(null);
    setUploading(true);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const trimmed = accountOverride.trim();
      const payload = trimmed ? { ...parsed, account_override: trimmed } : parsed;
      const report = await importMatch(payload);
      onImported(report);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to import match JSON.");
    } finally {
      setUploading(false);
    }
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="import-modal-title"
      onClick={onClose}
    >
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h2 id="import-modal-title" style={{ margin: 0, fontFamily: "var(--font-display)", fontSize: 19 }}>
            Import Match JSON
          </h2>
          <button id="close-import-modal" type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            Close
          </button>
        </div>

        <p style={{ margin: 0, fontSize: 13, color: "var(--muted)" }}>
          Drop either a canonical <code>MatchTrace v1</code> JSON file or a raw capture exported from the CatanReview Chrome extension (<code>format: &quot;colonist_raw&quot;</code>).
        </p>

        <div>
          <label
            htmlFor="import-account-input"
            style={{ display: "block", fontSize: 11.5, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.04em", color: "var(--muted)", marginBottom: 4 }}
          >
            Colonist Account tag (optional)
          </label>
          <input
            id="import-account-input"
            type="text"
            className="chat-input"
            style={{ width: "100%" }}
            list="known-accounts-list"
            placeholder="Leave blank to detect from match file"
            value={accountOverride}
            onChange={(e) => setAccountOverride(e.target.value)}
            maxLength={64}
          />
          <datalist id="known-accounts-list">
            {accounts.map((a) => (
              <option key={a.account} value={a.account} />
            ))}
          </datalist>
        </div>

        <div
          className={`dropzone ${dragOver ? "dragover" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            const file = e.dataTransfer.files?.[0];
            if (file) handleFile(file);
          }}
          onClick={() => fileRef.current?.click()}
        >
          <input
            ref={fileRef}
            id="import-file-input"
            type="file"
            accept=".json,application/json"
            style={{ display: "none" }}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) handleFile(file);
            }}
          />
          <strong>{uploading ? "Analyzing match..." : "Click to select or drop a .json file"}</strong>
          <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>
            Saved to local SQLite database in ~3–5 seconds.
          </div>
        </div>

        {error && <div className="error-box">{error}</div>}
      </div>
    </div>
  );
};
