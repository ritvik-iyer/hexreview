import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  deleteMatch,
  getAnalysisProgress,
  getHealth,
  getReview,
  listAccounts,
  listMatches,
  loadDemoMatchStream,
  reanalyzeMatchStream,
  updateMatchMeta,
} from "./api";
import { CoachChat, type CoachChatHandle } from "./components/CoachChat";
import { HexBoard } from "./components/HexBoard";
import { LuckStatsPanel } from "./components/LuckStatsPanel";
import { MatchSidebar } from "./components/MatchSidebar";
import { ShortcutsDialog } from "./components/ShortcutsDialog";
import { SocialPanel } from "./components/SocialPanel";
import { TurnInspector } from "./components/TurnInspector";
import { WinProbChart } from "./components/WinProbChart";
import type { AccountSummary, AnalysisProgress, HighlightTarget, MatchListItem, ReviewReport } from "./types";
import { buildBoardLookup, sameTarget } from "./utils/boardRefs";

type TabId = "turn" | "social" | "coach" | "luck";
const TAB_ORDER: TabId[] = ["turn", "social", "coach", "luck"];
const SIDEBAR_STORAGE_KEY = "catanreview.sidebarCollapsed";
const STEP_STORAGE_PREFIX = "catanreview.lastStep.";

function readSavedStep(matchId: string): number | null {
  try {
    const raw = window.localStorage.getItem(STEP_STORAGE_PREFIX + matchId);
    if (raw === null) return null;
    const n = Number(raw);
    return Number.isInteger(n) && n >= 0 ? n : null;
  } catch {
    return null;
  }
}

function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}

export default function App() {
  const [matches, setMatches] = useState<MatchListItem[]>([]);
  const [accounts, setAccounts] = useState<AccountSummary[]>([]);
  const [selectedAccount, setSelectedAccount] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "true";
    } catch {
      return false;
    }
  });
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);

  const [report, setReport] = useState<ReviewReport | null>(null);
  const [coachMode, setCoachMode] = useState<"llm" | "local_engine">("local_engine");
  const [llmProvider, setLlmProvider] = useState<string>("none");
  const [llmModel, setLlmModel] = useState<string | null>(null);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [activeTab, setActiveTab] = useState<TabId>("turn");
  const [isPlaying, setIsPlaying] = useState(false);
  const [loadingDemo, setLoadingDemo] = useState(false);
  const [reanalyzing, setReanalyzing] = useState(false);
  const [analysisProgress, setAnalysisProgress] = useState<AnalysisProgress | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [editingAccount, setEditingAccount] = useState(false);
  const [accountDraft, setAccountDraft] = useState("");

  const [overlayTargets, setOverlayTargets] = useState<HighlightTarget[]>([]);
  const [overlayLabel, setOverlayLabel] = useState<string | undefined>(undefined);
  const [selectedAltId, setSelectedAltId] = useState<string | null>(null);
  const [inspectTarget, setInspectTarget] = useState<HighlightTarget | null>(null);
  const [pinnedTarget, setPinnedTarget] = useState<HighlightTarget | null>(null);
  const [coachStreaming, setCoachStreaming] = useState(false);
  const [showShortcuts, setShowShortcuts] = useState(false);
  const coachRef = useRef<CoachChatHandle | null>(null);
  const searchSeqRef = useRef(0);
  const searchMountedRef = useRef(false);

  const boardLookup = useMemo(
    () => (report ? buildBoardLookup(report.geometry) : null),
    [report]
  );

  const clearOverlay = useCallback(() => {
    setOverlayTargets([]);
    setOverlayLabel(undefined);
    setSelectedAltId(null);
    setInspectTarget(null);
  }, []);

  const handlePinRef = useCallback((target: HighlightTarget) => {
    setPinnedTarget((prev) => (sameTarget(prev, target) ? null : target));
  }, []);

  const toggleSidebar = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(next));
      } catch {
        // ignore storage errors
      }
      return next;
    });
  }, []);

  const refreshLibrary = useCallback(
    async (acct: string = selectedAccount, q: string = searchQuery) => {
      const [acctList, matchList] = await Promise.all([
        listAccounts(),
        listMatches(acct || undefined, q || undefined),
      ]);
      setAccounts(acctList);
      setMatches(matchList);
      return matchList;
    },
    [selectedAccount, searchQuery]
  );

  const loadMatch = useCallback(
    async (matchId: string, preferredStep: number | null = null) => {
      setLoading(true);
      setError(null);
      setIsPlaying(false);
      setEditingAccount(false);
      clearOverlay();
      setPinnedTarget(null);
      try {
        const rep = await getReview(matchId);
        setReport(rep);
        setAccountDraft(rep.match_meta.pov_account);
        // Resume where you left off in this match (URL step > saved step > start)
        const wanted = preferredStep ?? readSavedStep(matchId) ?? 0;
        setCurrentIndex(Math.max(0, Math.min(rep.timeline.length - 1, wanted)));
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load match review.");
      } finally {
        setLoading(false);
      }
    },
    [clearOverlay]
  );

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [health, acctList, list] = await Promise.all([
          getHealth(),
          listAccounts(),
          listMatches(),
        ]);
        if (!active) return;
        setCoachMode(health.coach_mode === "llm" ? "llm" : "local_engine");
        setLlmProvider(health.llm_provider || "none");
        setLlmModel(health.llm_model ?? null);
        setAccounts(acctList);
        setMatches(list);
        const paramMatch = new URLSearchParams(window.location.search).get("match");
        const initialId =
          paramMatch && list.some((m) => m.match_id === paramMatch)
            ? paramMatch
            : list[0]?.match_id;
        if (initialId) {
          const stepParam = Number(new URLSearchParams(window.location.search).get("step"));
          const urlStep =
            initialId === paramMatch && Number.isInteger(stepParam) && stepParam >= 1 ? stepParam - 1 : null;
          await loadMatch(initialId, urlStep);
        } else {
          setLoading(false);
        }
      } catch (err) {
        if (!active) return;
        setError(
          err instanceof Error
            ? `${err.message}. Ensure the FastAPI backend is running on port 8000.`
            : "Could not reach backend."
        );
        setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [loadMatch]);

  // Automatically refresh the match library when returning to HexReview after a game
  useEffect(() => {
    let lastRefreshMs = 0;
    const triggerRefresh = () => {
      if (document.visibilityState === "hidden") return;
      const now = Date.now();
      if (now - lastRefreshMs < 3000) return;
      lastRefreshMs = now;
      refreshLibrary(selectedAccount, searchQuery).catch(() => {});
    };
    window.addEventListener("focus", triggerRefresh);
    document.addEventListener("visibilitychange", triggerRefresh);
    return () => {
      window.removeEventListener("focus", triggerRefresh);
      document.removeEventListener("visibilitychange", triggerRefresh);
    };
  }, [refreshLibrary, selectedAccount, searchQuery]);

  const handleAccountFilterChange = useCallback(
    async (acct: string) => {
      setSelectedAccount(acct);
      try {
        const list = await listMatches(acct || undefined, searchQuery || undefined);
        setMatches(list);
        if (list.length > 0 && (!report || !list.some((m) => m.match_id === report.match_meta.match_id))) {
          await loadMatch(list[0].match_id);
        }
      } catch {
        // keep current view on transient filter error
      }
    },
    [searchQuery, report, loadMatch]
  );

  const handleSearchChange = useCallback((q: string) => setSearchQuery(q), []);

  // Debounced library search; a sequence guard drops out-of-order responses
  useEffect(() => {
    if (!searchMountedRef.current) {
      searchMountedRef.current = true;
      return;
    }
    const seq = ++searchSeqRef.current;
    const timer = window.setTimeout(async () => {
      try {
        const list = await listMatches(selectedAccount || undefined, searchQuery || undefined);
        if (seq === searchSeqRef.current) setMatches(list);
      } catch {
        // ignore transient search error
      }
    }, 180);
    return () => window.clearTimeout(timer);
    // selectedAccount changes are fetched by handleAccountFilterChange
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchQuery]);

  const handleDeleteMatch = useCallback(
    async (matchId: string, title: string) => {
      if (!window.confirm(`Delete "${title}" from your local SQLite match library?`)) return;
      try {
        await deleteMatch(matchId);
        const list = await refreshLibrary(selectedAccount, searchQuery);
        if (report?.match_meta.match_id === matchId) {
          if (list.length > 0) {
            await loadMatch(list[0].match_id);
          } else {
            const allList = await refreshLibrary("", "");
            setSelectedAccount("");
            setSearchQuery("");
            if (allList.length > 0) await loadMatch(allList[0].match_id);
            else setReport(null);
          }
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to delete match.");
      }
    },
    [refreshLibrary, selectedAccount, searchQuery, report, loadMatch]
  );

  const handleSaveAccountTag = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      if (!report) return;
      const trimmed = accountDraft.trim();
      if (!trimmed) {
        setEditingAccount(false);
        setAccountDraft(report.match_meta.pov_account);
        return;
      }
      try {
        await updateMatchMeta(report.match_meta.match_id, { pov_account: trimmed });
        setReport({
          ...report,
          match_meta: { ...report.match_meta, pov_account: trimmed },
        });
        setEditingAccount(false);
        await refreshLibrary(selectedAccount, searchQuery);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to update account tag.");
      }
    },
    [report, accountDraft, refreshLibrary, selectedAccount, searchQuery]
  );

  // Playback timer
  useEffect(() => {
    if (!isPlaying || !report) return;
    const timer = window.setInterval(() => {
      setCurrentIndex((prev) => {
        if (prev >= report.timeline.length - 1) {
          setIsPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 900);
    return () => window.clearInterval(timer);
  }, [isPlaying, report]);

  const currentSnapshot = report?.timeline[currentIndex] ?? null;

  // Persist position per match and mirror it into the URL (?match=…&step=…) for reload/deep links
  useEffect(() => {
    if (!report) return;
    const matchId = report.match_meta.match_id;
    try {
      window.localStorage.setItem(STEP_STORAGE_PREFIX + matchId, String(currentIndex));
    } catch {
      // ignore storage errors
    }
    const url = new URL(window.location.href);
    url.searchParams.set("match", matchId);
    url.searchParams.set("step", String(currentIndex + 1));
    window.history.replaceState({}, "", url.toString());
  }, [report, currentIndex]);

  const timelineLength = report?.timeline.length ?? 0;

  const selectIndex = useCallback(
    (idx: number) => {
      if (timelineLength === 0) return;
      clearOverlay();
      setIsPlaying(false);
      setCurrentIndex(Math.max(0, Math.min(timelineLength - 1, idx)));
    },
    [timelineLength, clearOverlay]
  );

  const stepBy = useCallback(
    (delta: number) => {
      if (timelineLength === 0) return;
      clearOverlay();
      setCurrentIndex((i) => Math.max(0, Math.min(timelineLength - 1, i + delta)));
    },
    [timelineLength, clearOverlay]
  );

  const togglePlay = useCallback(() => setIsPlaying((p) => !p), []);

  const findIndexFrom = useCallback(
    (from: number, direction: 1 | -1, predicate: (t: ReviewReport["timeline"][number]) => boolean, wrap: boolean) => {
      if (!report) return -1;
      const n = report.timeline.length;
      for (let step = 1; step <= n; step += 1) {
        let i = from + direction * step;
        if (i < 0 || i >= n) {
          if (!wrap) return -1;
          i = (i + n) % n;
        }
        if (predicate(report.timeline[i])) return i;
      }
      return -1;
    },
    [report]
  );

  const jumpKeyMoment = useCallback(
    (direction: 1 | -1) => {
      const idx = findIndexFrom(currentIndex, direction, (t) => t.key_moment !== null, true);
      if (idx >= 0) selectIndex(idx);
    },
    [findIndexFrom, currentIndex, selectIndex]
  );

  const jumpPovTurn = useCallback(
    (direction: 1 | -1) => {
      if (!report) return;
      const pov = report.match_meta.pov_color;
      const idx = findIndexFrom(currentIndex, direction, (t) => t.active_player === pov, false);
      if (idx >= 0) selectIndex(idx);
    },
    [report, findIndexFrom, currentIndex, selectIndex]
  );

  const focusCoachComposer = useCallback(() => {
    setActiveTab("coach");
    window.requestAnimationFrame(() => {
      document.getElementById("coach-question-input")?.focus();
    });
  }, []);

  const askCoach = useCallback((question: string) => {
    setActiveTab("coach");
    coachRef.current?.ask(question);
  }, []);

  // Keyboard shortcuts (see ShortcutsDialog for the list)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "Escape") {
        if (showShortcuts) setShowShortcuts(false);
        else {
          clearOverlay();
          setPinnedTarget(null);
        }
        return;
      }
      if (isTypingTarget(e.target)) return;
      if (e.key === "?") {
        e.preventDefault();
        setShowShortcuts((v) => !v);
        return;
      }
      if (showShortcuts) return;
      if (e.key === "/") {
        e.preventDefault();
        if (sidebarCollapsed && window.innerWidth > 1160) toggleSidebar();
        if (window.innerWidth <= 1160) setMobileSidebarOpen(true);
        window.requestAnimationFrame(() => document.getElementById("match-search-input")?.focus());
        return;
      }
      if (!report) return;
      switch (e.key) {
        case "ArrowLeft":
          e.preventDefault();
          if (e.shiftKey) jumpPovTurn(-1);
          else stepBy(-1);
          break;
        case "ArrowRight":
          e.preventDefault();
          if (e.shiftKey) jumpPovTurn(1);
          else stepBy(1);
          break;
        case "Home":
          e.preventDefault();
          selectIndex(0);
          break;
        case "End":
          e.preventDefault();
          selectIndex(report.timeline.length - 1);
          break;
        case " ":
          e.preventDefault();
          togglePlay();
          break;
        case "n":
        case "N":
          jumpKeyMoment(1);
          break;
        case "p":
        case "P":
          jumpKeyMoment(-1);
          break;
        case "c":
        case "C":
          e.preventDefault();
          focusCoachComposer();
          break;
        case "1":
        case "2":
        case "3":
        case "4":
          setActiveTab(TAB_ORDER[Number(e.key) - 1]);
          break;
        default:
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [
    report,
    showShortcuts,
    sidebarCollapsed,
    toggleSidebar,
    clearOverlay,
    stepBy,
    selectIndex,
    togglePlay,
    jumpKeyMoment,
    jumpPovTurn,
    focusCoachComposer,
  ]);

  const jumpToTurn = useCallback(
    (turnNum: number) => {
      if (!report) return;
      const idx = report.timeline.findIndex((t) => t.turn === turnNum);
      if (idx >= 0) {
        selectIndex(idx);
        setActiveTab("turn");
      }
    },
    [report, selectIndex]
  );

  // From a coach reply: move the board but stay in the chat
  const jumpToTurnKeepTab = useCallback(
    (turnNum: number) => {
      if (!report) return;
      const idx = report.timeline.findIndex((t) => t.turn === turnNum);
      if (idx >= 0) selectIndex(idx);
    },
    [report, selectIndex]
  );

  const previewOverlay = useCallback((targets: HighlightTarget[], label: string, id: string | null) => {
    setOverlayTargets(targets);
    setOverlayLabel(label);
    setSelectedAltId(id);
  }, []);

  const closeMobileSidebar = useCallback(() => setMobileSidebarOpen(false), []);
  const openShortcuts = useCallback(() => setShowShortcuts(true), []);

  const seatOrder = useMemo(() => (report ? report.match_meta.players.map((p) => p.color) : []), [report]);

  const starterQuestions = useMemo(() => {
    if (!report || !currentSnapshot) return [];
    const qs: string[] = [];
    if (report.social_analysis.trades.some((t) => t.turn === currentSnapshot.turn)) {
      qs.push("Why did that trade shift the 4-player win probabilities this way?");
    }
    if (report.social_analysis.robber_events.some((r) => r.turn === currentSnapshot.turn)) {
      qs.push("Who should have been blocked by the robber on this turn?");
    }
    if (report.social_analysis.missed_trades.some((m) => m.turn === currentSnapshot.turn)) {
      qs.push("What trade could I have offered instead of going to the bank?");
    }
    if (currentSnapshot.phase === "setup") {
      qs.push("How did my opening placements compare to the top alternatives?");
    }
    if (qs.length < 3) qs.push("What was the strongest engine alternative on this turn?");
    if (qs.length < 3) qs.push("How much did dice luck vs decisions affect this match?");
    if (qs.length < 3) qs.push("Who was the real table leader at this moment?");
    return qs.slice(0, 3);
  }, [report, currentSnapshot]);

  // Poll backend for extension-triggered background imports when no local SSE stream is active
  const bgWasActiveRef = useRef(false);
  useEffect(() => {
    if (loadingDemo || reanalyzing) return;
    let alive = true;
    let timer: number | undefined;

    const check = async () => {
      if (!alive || document.visibilityState === "hidden") {
        if (alive) timer = window.setTimeout(check, 2500);
        return;
      }
      try {
        const prog = await getAnalysisProgress();
        if (!alive) return;
        if (prog.active) {
          bgWasActiveRef.current = true;
          setAnalysisProgress(prog);
          timer = window.setTimeout(check, 500);
          return;
        }
        if (bgWasActiveRef.current) {
          bgWasActiveRef.current = false;
          setAnalysisProgress(null);
          const list = await refreshLibrary(selectedAccount, searchQuery).catch(() => []);
          if (alive && list.length > 0 && (!report || list[0].match_id !== report.match_meta.match_id)) {
            await loadMatch(list[0].match_id);
          }
        }
      } catch {
        // ignore transient polling errors
      }
      if (alive) timer = window.setTimeout(check, 2500);
    };

    timer = window.setTimeout(check, 1200);
    return () => {
      alive = false;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [loadingDemo, reanalyzing, refreshLibrary, selectedAccount, searchQuery, report, loadMatch]);

  const handleLoadDemo = async () => {
    setLoadingDemo(true);
    setError(null);
    setAnalysisProgress({
      active: true,
      stage: "opening",
      percent: 2,
      message: "Starting Engine v2 deep analysis...",
      elapsed_ms: 0,
    });
    try {
      const demoReport = await loadDemoMatchStream((p) => setAnalysisProgress(p));
      setReport(demoReport);
      setAccountDraft(demoReport.match_meta.pov_account);
      setCurrentIndex(0);
      setActiveTab("turn");
      clearOverlay();
      setSelectedAccount("");
      await refreshLibrary("", searchQuery).catch(() => {});
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load sample match.");
    } finally {
      setLoadingDemo(false);
      setAnalysisProgress(null);
    }
  };

  const handleReanalyze = async () => {
    if (!report || reanalyzing) return;
    const matchId = report.match_meta.match_id;
    const prevIdx = currentIndex;
    setReanalyzing(true);
    setError(null);
    setAnalysisProgress({
      active: true,
      match_id: matchId,
      title: report.match_meta.title,
      stage: "opening",
      percent: 2,
      message: "Re-running Engine v2 deep analysis...",
      elapsed_ms: 0,
    });
    try {
      const updated = await reanalyzeMatchStream(matchId, (p) => setAnalysisProgress(p));
      setReport(updated);
      setAccountDraft(updated.match_meta.pov_account);
      setCurrentIndex(Math.max(0, Math.min(updated.timeline.length - 1, prevIdx)));
      clearOverlay();
      await refreshLibrary(selectedAccount, searchQuery).catch(() => {});
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to re-analyze match.");
    } finally {
      setReanalyzing(false);
      setAnalysisProgress(null);
    }
  };

  const progressPct = Math.max(0, Math.min(100, analysisProgress?.percent ?? 0));
  const progressElapsedSec = analysisProgress?.elapsed_ms
    ? `${(analysisProgress.elapsed_ms / 1000).toFixed(1)}s`
    : "";

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <button
            id="btn-topbar-sidebar"
            type="button"
            className="btn btn-secondary btn-sm sidebar-topbar-toggle"
            onClick={() => {
              if (window.innerWidth <= 1160) setMobileSidebarOpen((v) => !v);
              else toggleSidebar();
            }}
            aria-label="Toggle Match Library sidebar"
            title="Toggle Match Library"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="M2 4H14M2 8H14M2 12H14" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
            </svg>
          </button>
          <svg className="brand-mark" viewBox="0 0 36 36" aria-hidden="true">
            <polygon points="18,2 32,10 32,26 18,34 4,26 4,10" fill="#1C1917" />
            <polygon points="18,7 27,12.2 27,23.8 18,29 9,23.8 9,12.2" fill="#D9A73E" />
            <circle cx="18" cy="18" r="4.5" fill="#FBF8F1" />
          </svg>
          <div>
            <h1 className="brand-title">HexReview</h1>
            <p className="brand-subtitle">
              {report ? report.match_meta.title : "Colonist.io 4-Player Post-Game Match Review"}
            </p>
          </div>
        </div>

        <div className="topbar-controls">
          {report && (
            <button
              id="btn-reanalyze"
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={handleReanalyze}
              disabled={reanalyzing}
              title={
                report.match_meta.playouts_total
                  ? `Re-run Engine v2 Deep analysis (last run: ${report.match_meta.playouts_total.toLocaleString()} playouts)`
                  : "Re-run Engine v2 Deep analysis on this match"
              }
            >
              {reanalyzing ? "Analyzing..." : "Re-analyze"}
            </button>
          )}
          {report && (
            editingAccount ? (
              <form className="account-edit-form" onSubmit={handleSaveAccountTag}>
                <input
                  id="edit-account-input"
                  type="text"
                  className="account-edit-input"
                  value={accountDraft}
                  onChange={(e) => setAccountDraft(e.target.value)}
                  maxLength={64}
                  autoFocus
                  aria-label="Edit match Colonist account tag"
                />
                <button type="submit" className="btn btn-primary btn-sm">Save</button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => {
                    setEditingAccount(false);
                    setAccountDraft(report.match_meta.pov_account);
                  }}
                >
                  Cancel
                </button>
              </form>
            ) : (
              <button
                id="btn-edit-account-tag"
                type="button"
                className="account-tag-pill"
                onClick={() => {
                  setAccountDraft(report.match_meta.pov_account);
                  setEditingAccount(true);
                }}
                title="Click to edit Colonist account tag"
              >
                @{report.match_meta.pov_account}
              </button>
            )
          )}
          <span className={`coach-badge ${coachMode === "llm" ? "llm" : ""}`}>
            {coachMode === "llm"
              ? `Coach: ${llmProvider}${llmModel ? ` (${llmModel})` : ""}`
              : "Coach: Local Engine"}
          </span>
        </div>
      </header>

      <div className="app-body-layout">
        <MatchSidebar
          matches={matches}
          accounts={accounts}
          selectedAccount={selectedAccount}
          searchQuery={searchQuery}
          activeMatchId={report?.match_meta.match_id ?? null}
          collapsed={sidebarCollapsed}
          mobileOpen={mobileSidebarOpen}
          onToggleCollapse={toggleSidebar}
          onCloseMobile={closeMobileSidebar}
          onAccountChange={handleAccountFilterChange}
          onSearchChange={handleSearchChange}
          onSelectMatch={loadMatch}
          onDeleteMatch={handleDeleteMatch}
        />

        <div className="app-main-area">
          {analysisProgress?.active && report && (
            <div className="analysis-progress-banner-wrap">
              <div className="analysis-progress-banner" role="status" aria-live="polite">
                <div className="analysis-progress-head">
                  <span className="analysis-progress-msg">
                    {analysisProgress.message || "Running Engine v2 deep analysis..."}
                  </span>
                  <span className="analysis-progress-meta mono">
                    {progressPct}%{progressElapsedSec ? ` · ${progressElapsedSec}` : ""}
                  </span>
                </div>
                <div
                  className="analysis-progress-track"
                  role="progressbar"
                  aria-valuenow={progressPct}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div className="analysis-progress-fill" style={{ width: `${progressPct}%` }} />
                </div>
              </div>
            </div>
          )}

          {error && (
            <main className="loading-state">
              <h2 style={{ marginTop: 0, fontFamily: "var(--font-display)" }}>Unable to Load Review</h2>
              <div className="error-box" style={{ textAlign: "left" }}>
                {error}
              </div>
            </main>
          )}

          {!error && loading && (
            <main className="loading-state">
              <h2 style={{ marginTop: 0, fontFamily: "var(--font-display)" }}>Loading Match Review...</h2>
              <p style={{ color: "var(--muted)", margin: 0 }}>
                Reading match library and preparing board state.
              </p>
            </main>
          )}

          {!error && !loading && !report && (
            <main className="loading-state">
              <h2 style={{ marginTop: 0, fontFamily: "var(--font-display)" }}>
                {analysisProgress?.active ? "Analyzing 4-Player Match" : "Ready for Your First Match"}
              </h2>
              {analysisProgress?.active ? (
                <div className="analysis-progress-card" role="status" aria-live="polite">
                  <div className="analysis-progress-head">
                    <span className="analysis-progress-msg">
                      {analysisProgress.message || "Running deep MAP-Elites playouts..."}
                    </span>
                    <span className="analysis-progress-meta mono">
                      {progressPct}%{progressElapsedSec ? ` · ${progressElapsedSec}` : ""}
                    </span>
                  </div>
                  <div
                    className="analysis-progress-track"
                    role="progressbar"
                    aria-valuenow={progressPct}
                    aria-valuemin={0}
                    aria-valuemax={100}
                  >
                    <div className="analysis-progress-fill" style={{ width: `${progressPct}%` }} />
                  </div>
                  <p className="analysis-progress-sub">
                    Running full-game 4-player playouts across opening picks, timeline, turn decisions, and trades.
                  </p>
                </div>
              ) : (
                <>
                  <p style={{ color: "var(--muted)", margin: "0 0 10px", lineHeight: 1.5 }}>
                    Your local match library is clean and empty. Play a 4-player game on <strong>colonist.io</strong> with
                    the passive HexReview Chrome extension loaded, and it will auto-sync right into your sidebar when the game ends.
                  </p>
                  <p style={{ color: "var(--muted)", fontSize: 12.5, margin: "0 0 18px" }}>
                    {coachMode === "llm"
                      ? `Table-talk LLM analysis ready via ${llmProvider}${llmModel ? ` (${llmModel})` : ""}.`
                      : "Optional: run Ollama locally (e.g. ollama pull gemma4:26b, or gemma4:12b on 16 GB RAM) or configure a cloud LLM key in .env for AI coaching and table-talk analysis."}
                  </p>
                  <button
                    id="btn-load-demo"
                    type="button"
                    className="btn btn-primary"
                    onClick={handleLoadDemo}
                    disabled={loadingDemo}
                  >
                    {loadingDemo ? "Analyzing Sample Match..." : "Load Sample Match"}
                  </button>
                </>
              )}
            </main>
          )}

          {!error && !loading && report && currentSnapshot && boardLookup && (
            <>
              <section className="summary-strip" aria-label="Match scorecard summary">
                <div className="summary-bar">
                  <div className="metrics-row">
                    <div className="metric-item" title="Blend of Solo and Social scores (50/50 when you traded or moved the robber, otherwise Solo only)">
                      <span className="metric-label">Overall</span>
                      <span className="metric-val">{report.summary.overall_grade}</span>
                    </div>
                    <div className="metric-item" title="Grade for your two opening settlement + road picks vs the engine's top candidates">
                      <span className="metric-label">Placements</span>
                      <span className="metric-val">{report.summary.placement_grade}</span>
                    </div>
                    <div className="metric-item" title="0–100: average win equity you gave up vs the engine's best line on your picks and turns (100 = matched the engine)">
                      <span className="metric-label">Solo Score</span>
                      <span className="metric-val mono">{report.summary.solo_score}</span>
                    </div>
                    <div className="metric-item" title="0–100 rating of your trades, robber targeting, and missed trade chances">
                      <span className="metric-label">Social &amp; Trade</span>
                      <span className="metric-val mono">{report.summary.social_score}</span>
                    </div>
                    <div className="metric-item" title="Resource cards you collected minus the dice-expected amount for your buildings (positive = lucky)">
                      <span className="metric-label">Dice Luck</span>
                      <span
                        className={`metric-val mono ${
                          report.summary.dice_luck_delta >= 0 ? "pos" : "neg"
                        }`}
                      >
                        {report.summary.dice_luck_delta >= 0 ? "+" : ""}
                        {report.summary.dice_luck_delta.toFixed(1)}
                      </span>
                    </div>
                    <div className="metric-item">
                      <span className="metric-label">Winner</span>
                      <span className="metric-val" style={{ fontSize: 17 }}>
                        {report.summary.winner_name}
                      </span>
                    </div>
                  </div>

                  <ul className="takeaways-list">
                    {report.summary.top_takeaways.map((t, idx) => (
                      <li key={idx}>{t}</li>
                    ))}
                  </ul>
                </div>
              </section>

              {report.match_meta.capture_warning && (
                <div className="capture-warning-wrap">
                  <div className="capture-warning-banner" role="alert">
                    <span className="capture-warning-icon" aria-hidden="true">⚠</span>
                    <div>
                      <strong>Incomplete Capture:</strong> {report.match_meta.capture_warning}
                    </div>
                  </div>
                </div>
              )}

              <main className="workspace">
                <div className="left-column">
                  <HexBoard
                    geometry={report.geometry}
                    lookup={boardLookup}
                    turnSnapshot={currentSnapshot}
                    seatOrder={seatOrder}
                    povColor={report.match_meta.pov_color}
                    overlayTargets={overlayTargets}
                    overlayDeltaLabel={overlayLabel}
                    inspectTarget={inspectTarget}
                    pinnedTarget={pinnedTarget}
                    onPinTarget={setPinnedTarget}
                    onClearOverlay={clearOverlay}
                    headerNav={
                      <div className="board-stepper" role="group" aria-label="Turn navigation">
                        <button
                          type="button"
                          className="stepper-btn"
                          onClick={() => stepBy(-1)}
                          disabled={currentIndex === 0}
                          title="Previous turn (←) · Shift+← your previous turn"
                          aria-label="Previous turn"
                        >
                          ‹
                        </button>
                        <span className="stepper-count mono" title="Shift+←/→ jumps between your own turns">
                          {currentIndex + 1}/{report.timeline.length}
                        </span>
                        <button
                          type="button"
                          className="stepper-btn"
                          onClick={() => stepBy(1)}
                          disabled={currentIndex >= report.timeline.length - 1}
                          title="Next turn (→) · Shift+→ your next turn"
                          aria-label="Next turn"
                        >
                          ›
                        </button>
                      </div>
                    }
                  />

                  <WinProbChart
                    timeline={report.timeline}
                    players={report.match_meta.players}
                    povColor={report.match_meta.pov_color}
                    currentIndex={currentIndex}
                    isPlaying={isPlaying}
                    onSelectIndex={selectIndex}
                    onTogglePlay={togglePlay}
                    onJumpKeyMoment={jumpKeyMoment}
                    onShowShortcuts={openShortcuts}
                  />
                </div>

                <aside className="panel inspector-panel" aria-label="Turn and social analysis inspector">
                  <div className="tab-bar" role="tablist">
                    {(
                      [
                        ["turn", "Turn Review"],
                        ["social", "Social & Trades"],
                        ["coach", "Ask Coach"],
                        ["luck", "Luck & Stats"],
                      ] as Array<[TabId, string]>
                    ).map(([id, label]) => (
                      <button
                        key={id}
                        id={`tab-${id}`}
                        type="button"
                        role="tab"
                        aria-selected={activeTab === id}
                        className={`tab-btn ${activeTab === id ? "active" : ""}`}
                        onClick={() => setActiveTab(id)}
                        title={`${label} (${TAB_ORDER.indexOf(id) + 1})`}
                      >
                        <span>{label}</span>
                        {id === "coach" && coachStreaming && activeTab !== "coach" && (
                          <span className="tab-live-dot" aria-label="Coach responding" />
                        )}
                      </button>
                    ))}
                  </div>

                  {activeTab === "turn" && (
                    <TurnInspector
                      snapshot={currentSnapshot}
                      players={report.match_meta.players}
                      placements={report.placements}
                      geometry={report.geometry}
                      lookup={boardLookup}
                      povColor={report.match_meta.pov_color}
                      selectedAltId={selectedAltId}
                      pinnedTarget={pinnedTarget}
                      onHoverRef={setInspectTarget}
                      onPinRef={handlePinRef}
                      onPreviewOverlay={previewOverlay}
                      onClearOverlay={clearOverlay}
                      onAskCoach={askCoach}
                    />
                  )}

                  {activeTab === "social" && (
                    <SocialPanel
                      social={report.social_analysis}
                      players={report.match_meta.players}
                      onJumpToTurn={jumpToTurn}
                      matchId={report.match_meta.match_id}
                      coachMode={coachMode}
                      onReportUpdated={setReport}
                    />
                  )}

                  <div className="coach-tab-panel" hidden={activeTab !== "coach"}>
                    <CoachChat
                      ref={coachRef}
                      matchId={report.match_meta.match_id}
                      currentTurn={currentSnapshot.turn}
                      coachMode={coachMode}
                      llmModel={llmModel}
                      defaultStarters={starterQuestions}
                      lookup={boardLookup}
                      isActiveTab={activeTab === "coach"}
                      onHoverRef={setInspectTarget}
                      onPinRef={handlePinRef}
                      pinnedTarget={pinnedTarget}
                      onStreamingChange={setCoachStreaming}
                      onJumpToTurn={jumpToTurnKeepTab}
                    />
                  </div>

                  {activeTab === "luck" && <LuckStatsPanel luck={report.luck_stats} />}
                </aside>
              </main>
            </>
          )}
        </div>
      </div>

      {showShortcuts && <ShortcutsDialog onClose={() => setShowShortcuts(false)} />}

    </div>
  );
}
