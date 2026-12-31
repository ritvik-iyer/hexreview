import { useCallback, useEffect, useMemo, useState } from "react";
import { getHealth, getReview, listMatches } from "./api";
import { CoachChat } from "./components/CoachChat";
import { HexBoard } from "./components/HexBoard";
import { LuckStatsPanel } from "./components/LuckStatsPanel";
import { MatchImportModal } from "./components/MatchImportModal";
import { SocialPanel } from "./components/SocialPanel";
import { TurnInspector } from "./components/TurnInspector";
import { WinProbChart } from "./components/WinProbChart";
import type { HighlightTarget, MatchListItem, ReviewReport } from "./types";

type TabId = "turn" | "social" | "coach" | "luck";

export default function App() {
  const [matches, setMatches] = useState<MatchListItem[]>([]);
  const [report, setReport] = useState<ReviewReport | null>(null);
  const [coachMode, setCoachMode] = useState<"llm" | "local_engine">("local_engine");
  const [currentIndex, setCurrentIndex] = useState(0);
  const [activeTab, setActiveTab] = useState<TabId>("turn");
  const [isPlaying, setIsPlaying] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [overlayTargets, setOverlayTargets] = useState<HighlightTarget[]>([]);
  const [overlayLabel, setOverlayLabel] = useState<string | undefined>(undefined);
  const [selectedAltId, setSelectedAltId] = useState<string | null>(null);

  const clearOverlay = useCallback(() => {
    setOverlayTargets([]);
    setOverlayLabel(undefined);
    setSelectedAltId(null);
  }, []);

  const loadMatch = useCallback(async (matchId: string) => {
    setLoading(true);
    setError(null);
    setIsPlaying(false);
    clearOverlay();
    try {
      const rep = await getReview(matchId);
      setReport(rep);
      setCurrentIndex(0);
      const url = new URL(window.location.href);
      url.searchParams.set("match", matchId);
      window.history.replaceState({}, "", url.toString());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load match review.");
    } finally {
      setLoading(false);
    }
  }, [clearOverlay]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [health, list] = await Promise.all([getHealth(), listMatches()]);
        if (!active) return;
        setCoachMode(health.coach_mode === "llm" ? "llm" : "local_engine");
        setMatches(list);
        const paramMatch = new URLSearchParams(window.location.search).get("match");
        const initialId = paramMatch && list.some((m) => m.match_id === paramMatch)
          ? paramMatch
          : list[0]?.match_id;
        if (initialId) {
          await loadMatch(initialId);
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

  // Keyboard shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!report) return;
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        clearOverlay();
        setCurrentIndex((i) => Math.max(0, i - 1));
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        clearOverlay();
        setCurrentIndex((i) => Math.min(report.timeline.length - 1, i + 1));
      } else if (e.key === " ") {
        e.preventDefault();
        setIsPlaying((p) => !p);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [report, clearOverlay]);

  const currentSnapshot = report?.timeline[currentIndex] ?? null;

  const jumpToTurn = useCallback(
    (turnNum: number) => {
      if (!report) return;
      const idx = report.timeline.findIndex((t) => t.turn === turnNum);
      if (idx >= 0) {
        clearOverlay();
        setCurrentIndex(idx);
        setActiveTab("turn");
      }
    },
    [report, clearOverlay]
  );

  const jumpNextKeyMoment = useCallback(() => {
    if (!report) return;
    const nextIdx = report.timeline.findIndex((t, i) => i > currentIndex && t.key_moment !== null);
    if (nextIdx >= 0) {
      clearOverlay();
      setCurrentIndex(nextIdx);
    } else {
      const firstIdx = report.timeline.findIndex((t) => t.key_moment !== null);
      if (firstIdx >= 0) {
        clearOverlay();
        setCurrentIndex(firstIdx);
      }
    }
  }, [report, currentIndex, clearOverlay]);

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

  const handleImported = async (newReport: ReviewReport) => {
    setShowImport(false);
    setReport(newReport);
    setCurrentIndex(0);
    setActiveTab("turn");
    clearOverlay();
    const list = await listMatches().catch(() => matches);
    setMatches(list);
    const url = new URL(window.location.href);
    url.searchParams.set("match", newReport.match_meta.match_id);
    window.history.replaceState({}, "", url.toString());
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <svg className="brand-mark" viewBox="0 0 36 36" aria-hidden="true">
            <polygon
              points="18,2 32,10 32,26 18,34 4,26 4,10"
              fill="#1C1917"
            />
            <polygon
              points="18,7 27,12.2 27,23.8 18,29 9,23.8 9,12.2"
              fill="#D9A73E"
            />
            <circle cx="18" cy="18" r="4.5" fill="#FBF8F1" />
          </svg>
          <div>
            <h1 className="brand-title">CatanReview</h1>
            <p className="brand-subtitle">Colonist.io 4-Player Post-Game Match Review</p>
          </div>
        </div>

        <div className="topbar-controls">
          {matches.length > 0 && (
            <select
              id="match-switcher"
              className="match-select"
              value={report?.match_meta.match_id ?? ""}
              onChange={(e) => loadMatch(e.target.value)}
              aria-label="Select match"
            >
              {matches.map((m) => (
                <option key={m.match_id} value={m.match_id}>
                  {m.title} ({m.overall_grade})
                </option>
              ))}
            </select>
          )}
          <span className={`coach-badge ${coachMode === "llm" ? "llm" : ""}`}>
            {coachMode === "llm" ? "Coach: LLM + Engine" : "Coach: Local Engine"}
          </span>
          <button
            id="btn-open-import"
            type="button"
            className="btn btn-primary"
            onClick={() => setShowImport(true)}
          >
            Import Match JSON
          </button>
        </div>
      </header>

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
          <h2 style={{ marginTop: 0, fontFamily: "var(--font-display)" }}>Analyzing 4-Player Match...</h2>
          <p style={{ color: "var(--muted)", margin: 0 }}>
            Replaying events, building public hand beliefs, and running CRN equity evaluations.
          </p>
        </main>
      )}

      {!error && !loading && report && currentSnapshot && (
        <>
          <section className="summary-strip" aria-label="Match scorecard summary">
            <div className="summary-bar">
              <div className="metrics-row">
                <div className="metric-item">
                  <span className="metric-label">Overall</span>
                  <span className="metric-val">{report.summary.overall_grade}</span>
                </div>
                <div className="metric-item">
                  <span className="metric-label">Placements</span>
                  <span className="metric-val">{report.summary.placement_grade}</span>
                </div>
                <div className="metric-item">
                  <span className="metric-label">Solo Score</span>
                  <span className="metric-val mono">{report.summary.solo_score}</span>
                </div>
                <div className="metric-item">
                  <span className="metric-label">Social &amp; Trade</span>
                  <span className="metric-val mono">{report.summary.social_score}</span>
                </div>
                <div className="metric-item">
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

          <main className="workspace">
            <div className="left-column">
              <HexBoard
                geometry={report.geometry}
                turnSnapshot={currentSnapshot}
                seatOrder={report.match_meta.players.map((p) => p.color)}
                povColor={report.match_meta.pov_color}
                overlayTargets={overlayTargets}
                overlayDeltaLabel={overlayLabel}
              />

              <WinProbChart
                timeline={report.timeline}
                players={report.match_meta.players}
                currentIndex={currentIndex}
                isPlaying={isPlaying}
                onSelectIndex={(idx) => {
                  clearOverlay();
                  setIsPlaying(false);
                  setCurrentIndex(idx);
                }}
                onTogglePlay={() => setIsPlaying((p) => !p)}
                onJumpKeyMoment={jumpNextKeyMoment}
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
                  >
                    {label}
                  </button>
                ))}
              </div>

              {activeTab === "turn" && (
                <TurnInspector
                  snapshot={currentSnapshot}
                  players={report.match_meta.players}
                  placements={report.placements}
                  selectedAltId={selectedAltId}
                  onPreviewOverlay={(targets, label, id) => {
                    setOverlayTargets(targets);
                    setOverlayLabel(label);
                    setSelectedAltId(id);
                  }}
                  onClearOverlay={clearOverlay}
                />
              )}

              {activeTab === "social" && (
                <SocialPanel
                  social={report.social_analysis}
                  players={report.match_meta.players}
                  onJumpToTurn={jumpToTurn}
                />
              )}

              {activeTab === "coach" && (
                <CoachChat
                  matchId={report.match_meta.match_id}
                  currentTurn={currentSnapshot.turn}
                  coachMode={report.match_meta.coach_mode}
                  defaultStarters={starterQuestions}
                />
              )}

              {activeTab === "luck" && <LuckStatsPanel luck={report.luck_stats} />}
            </aside>
          </main>
        </>
      )}

      {showImport && (
        <MatchImportModal onClose={() => setShowImport(false)} onImported={handleImported} />
      )}
    </div>
  );
}
