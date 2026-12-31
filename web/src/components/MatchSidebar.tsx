import React from "react";
import { PLAYER_HEX_COLORS } from "../api";
import type { AccountSummary, MatchListItem } from "../types";

interface MatchSidebarProps {
  matches: MatchListItem[];
  accounts: AccountSummary[];
  selectedAccount: string;
  searchQuery: string;
  activeMatchId: string | null;
  collapsed: boolean;
  mobileOpen: boolean;
  onToggleCollapse: () => void;
  onCloseMobile: () => void;
  onAccountChange: (account: string) => void;
  onSearchChange: (q: string) => void;
  onSelectMatch: (matchId: string) => void;
  onDeleteMatch: (matchId: string, title: string) => void;
  onOpenImport: () => void;
}

function formatShortDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export const MatchSidebar: React.FC<MatchSidebarProps> = ({
  matches,
  accounts,
  selectedAccount,
  searchQuery,
  activeMatchId,
  collapsed,
  mobileOpen,
  onToggleCollapse,
  onCloseMobile,
  onAccountChange,
  onSearchChange,
  onSelectMatch,
  onDeleteMatch,
  onOpenImport,
}) => {
  const activeAccountStats = selectedAccount
    ? accounts.find((a) => a.account.toLowerCase() === selectedAccount.toLowerCase())
    : undefined;

  const totalCount = accounts.reduce((acc, a) => acc + a.match_count, 0) || matches.length;

  return (
    <>
      {mobileOpen && (
        <div
          className="sidebar-backdrop"
          onClick={onCloseMobile}
          aria-hidden="true"
        />
      )}
      <aside
        className={`match-sidebar ${collapsed ? "collapsed" : ""} ${mobileOpen ? "mobile-open" : ""}`}
        aria-label="Match Library"
      >
        {collapsed && !mobileOpen ? (
          <div className="sidebar-rail">
            <button
              id="btn-expand-sidebar"
              type="button"
              className="rail-btn"
              onClick={onToggleCollapse}
              title="Expand Match Library"
              aria-label="Expand Match Library"
            >
              <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M6 3L11 8L6 13" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
            <div className="rail-count" title={`${totalCount} stored matches`}>
              {totalCount}
            </div>
            <button
              id="rail-import-btn"
              type="button"
              className="rail-btn"
              onClick={onOpenImport}
              title="Import Match JSON"
              aria-label="Import Match JSON"
            >
              +
            </button>
          </div>
        ) : (
          <div className="sidebar-inner">
            <div className="sidebar-header">
              <div className="sidebar-title-group">
                <h2 className="sidebar-title">Match Library</h2>
                <span className="sidebar-count mono">{matches.length}</span>
              </div>
              <button
                id="btn-toggle-sidebar"
                type="button"
                className="icon-btn"
                onClick={() => {
                  if (mobileOpen) onCloseMobile();
                  else onToggleCollapse();
                }}
                title="Collapse sidebar"
                aria-label="Collapse Match Library sidebar"
              >
                <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                  <path d="M10 3L5 8L10 13" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
            </div>

            <div className="sidebar-filters">
              <label className="sidebar-field-label" htmlFor="account-filter-select">
                Account
              </label>
              <select
                id="account-filter-select"
                className="sidebar-select"
                value={selectedAccount}
                onChange={(e) => onAccountChange(e.target.value)}
                aria-label="Filter matches by Colonist account"
              >
                <option value="">All Accounts ({totalCount})</option>
                {accounts.map((a) => (
                  <option key={a.account} value={a.account}>
                    {a.account} ({a.match_count})
                  </option>
                ))}
              </select>

              {activeAccountStats && (
                <div className="account-stats-grid" aria-label={`Stats for ${activeAccountStats.account}`}>
                  <div className="acct-stat">
                    <span className="acct-stat-val mono">{activeAccountStats.match_count}</span>
                    <span className="acct-stat-lbl">Games</span>
                  </div>
                  <div className="acct-stat">
                    <span className="acct-stat-val mono">{Math.round(activeAccountStats.win_rate * 100)}%</span>
                    <span className="acct-stat-lbl">Win</span>
                  </div>
                  <div className="acct-stat">
                    <span className="acct-stat-val mono">{Math.round(activeAccountStats.avg_solo_score)}</span>
                    <span className="acct-stat-lbl">Solo</span>
                  </div>
                  <div className="acct-stat">
                    <span className="acct-stat-val mono">{Math.round(activeAccountStats.avg_social_score)}</span>
                    <span className="acct-stat-lbl">Social</span>
                  </div>
                </div>
              )}

              <input
                id="match-search-input"
                type="search"
                className="sidebar-search"
                placeholder="Search title or player..."
                value={searchQuery}
                onChange={(e) => onSearchChange(e.target.value)}
                aria-label="Search stored matches"
              />
            </div>

            <div className="sidebar-list" role="list">
              {matches.length === 0 ? (
                <div className="sidebar-empty">
                  No matches found{selectedAccount ? ` for @${selectedAccount}` : ""}.
                </div>
              ) : (
                matches.map((m) => {
                  const isActive = m.match_id === activeMatchId;
                  return (
                    <div
                      key={m.match_id}
                      role="listitem"
                      className={`sidebar-match-item ${isActive ? "active" : ""}`}
                    >
                      <button
                        id={`sidebar-match-${m.match_id}`}
                        type="button"
                        className="sidebar-match-btn"
                        onClick={() => {
                          onSelectMatch(m.match_id);
                          onCloseMobile();
                        }}
                      >
                        <div className="sm-top">
                          <span className="sm-title">{m.title}</span>
                          <span className={`sm-grade mono ${m.overall_grade.startsWith("A") || m.overall_grade.startsWith("B") ? "good" : ""}`}>
                            {m.overall_grade}
                          </span>
                        </div>
                        <div className="sm-meta">
                          <span className="sm-account">
                            <span
                              className="color-dot"
                              style={{ backgroundColor: PLAYER_HEX_COLORS[m.pov_color] }}
                            />
                            @{m.pov_account}
                          </span>
                          <span className={`sm-result ${m.pov_won ? "win" : "loss"}`}>
                            {m.pov_won ? "WIN" : "LOSS"}
                          </span>
                        </div>
                        <div className="sm-sub mono">
                          <span>Social {m.social_score}</span>
                          <span>· {m.total_turns}t</span>
                          <span>· {formatShortDate(m.created_at)}</span>
                        </div>
                      </button>
                      <button
                        type="button"
                        className="sm-delete-btn"
                        title={`Delete ${m.title}`}
                        aria-label={`Delete ${m.title}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          onDeleteMatch(m.match_id, m.title);
                        }}
                      >
                        ×
                      </button>
                    </div>
                  );
                })
              )}
            </div>

            <div className="sidebar-footer">
              <button
                id="sidebar-import-btn"
                type="button"
                className="btn btn-primary"
                style={{ width: "100%" }}
                onClick={onOpenImport}
              >
                + Import Match JSON
              </button>
            </div>
          </div>
        )}
      </aside>
    </>
  );
};
