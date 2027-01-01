import React, { useCallback, useEffect, useRef, useState } from "react";
import { type CoachHistoryItem, askCoachStream } from "../api";
import type { HighlightTarget } from "../types";
import type { BoardLookup } from "../utils/boardRefs";
import { RichText } from "./RichText";

interface CoachMessage {
  id: number;
  role: "user" | "assistant";
  turn: number;
  text: string;
  mode?: "llm" | "local_engine";
  fallbackReason?: string | null;
  thinking?: string;
  thinkingDurationSec?: number;
  thinkingExpanded?: boolean;
  startedAtMs?: number;
  streaming?: boolean;
  status?: string;
}

export interface CoachQuestionRequest {
  id: number;
  text: string;
}

interface CoachChatProps {
  matchId: string;
  currentTurn: number;
  coachMode: "llm" | "local_engine";
  llmModel?: string | null;
  defaultStarters: string[];
  lookup: BoardLookup;
  isActiveTab: boolean;
  onHoverRef?: (target: HighlightTarget | null) => void;
  onPinRef?: (target: HighlightTarget) => void;
  pinnedTarget?: HighlightTarget | null;
  onStreamingChange?: (streaming: boolean) => void;
  onJumpToTurn?: (turn: number) => void;
  /** Question pushed from elsewhere in the app (e.g. Turn Review "Ask coach"). Sent once per id. */
  pendingQuestion?: CoachQuestionRequest | null;
}

function storageKeyFor(matchId: string): string {
  return `catanreview.coachChat.v1.${matchId}`;
}

function loadStoredMessages(matchId: string): CoachMessage[] {
  try {
    const raw = window.sessionStorage.getItem(storageKeyFor(matchId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((m) => m && (m.role === "user" || m.role === "assistant") && typeof m.text === "string")
      .map((m) => ({ ...m, streaming: false, status: undefined }));
  } catch {
    return [];
  }
}

function saveStoredMessages(matchId: string, messages: CoachMessage[]): void {
  try {
    const persistable = messages
      .filter((m) => !m.streaming && (m.text.trim().length > 0 || Boolean(m.thinking)))
      .slice(-40)
      .map(({ streaming: _s, status: _st, ...rest }) => rest);
    if (persistable.length === 0) {
      window.sessionStorage.removeItem(storageKeyFor(matchId));
    } else {
      window.sessionStorage.setItem(storageKeyFor(matchId), JSON.stringify(persistable));
    }
  } catch {
    // ignore storage quota or privacy-mode errors
  }
}

interface MessageViewProps {
  m: CoachMessage;
  /** Only non-zero for the message currently streaming, so finished rows stay memoized. */
  elapsedSec: number;
  llmModel?: string | null;
  lookup: BoardLookup;
  onHoverRef?: (target: HighlightTarget | null) => void;
  onPinRef?: (target: HighlightTarget) => void;
  pinnedTarget?: HighlightTarget | null;
  onToggleThinking: (id: number) => void;
  onJumpToTurn?: (turn: number) => void;
}

const MessageView = React.memo(function MessageView({
  m,
  elapsedSec,
  llmModel,
  lookup,
  onHoverRef,
  onPinRef,
  pinnedTarget,
  onToggleThinking,
  onJumpToTurn,
}: MessageViewProps) {
  const [copied, setCopied] = useState(false);

  if (m.role === "user") {
    return <div className="coach-msg-user">{m.text}</div>;
  }

  const isActivelyThinking = Boolean(m.streaming && !m.text && (m.thinking || m.status === "Thinking..."));
  const hasThinkingTrace = Boolean(m.thinking && m.thinking.trim().length > 0);
  const showInitialLoading = Boolean(m.streaming && !m.text && !isActivelyThinking);
  const elapsed = Math.max(1, elapsedSec);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(m.text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1400);
    } catch {
      // clipboard may be unavailable (non-secure context); fail silently
    }
  };

  return (
    <div className="coach-msg-assistant">
      <div className="msg-meta">
        <span>Coach ·</span>
        {onJumpToTurn ? (
          <button
            type="button"
            className="msg-turn-link"
            onClick={() => onJumpToTurn(m.turn)}
            title={`Jump the board to Turn ${m.turn}`}
          >
            Turn {m.turn}
          </button>
        ) : (
          <span>Turn {m.turn}</span>
        )}
        <span>· {m.mode === "llm" ? (llmModel ?? "LLM") : "Deterministic Engine"}</span>
        {!m.streaming && m.text && (
          <button
            type="button"
            className={`msg-copy-btn ${copied ? "copied" : ""}`}
            onClick={handleCopy}
            title="Copy answer"
            aria-label="Copy answer"
          >
            {copied ? "Copied" : "Copy"}
          </button>
        )}
      </div>

      {m.fallbackReason && (
        <div className="msg-fallback-note">
          LLM unavailable ({m.fallbackReason}) — showing deterministic engine summary.
        </div>
      )}

      {showInitialLoading && (
        <div className="coach-thinking-pill-row">
          <span className="coach-shimmer-dot" aria-hidden="true" />
          <span className="coach-thinking-label">{m.status ?? `Analyzing Turn ${m.turn}...`}</span>
          <span className="coach-elapsed">{elapsed}s</span>
        </div>
      )}

      {(isActivelyThinking || hasThinkingTrace) && (
        <div className="coach-thinking-block">
          <button
            type="button"
            className="coach-thinking-toggle"
            onClick={() => onToggleThinking(m.id)}
            aria-expanded={Boolean(m.thinkingExpanded)}
          >
            {isActivelyThinking ? (
              <>
                <span className="coach-shimmer-dot" aria-hidden="true" />
                <span>Thinking...</span>
                <span className="coach-elapsed">{elapsed}s</span>
              </>
            ) : (
              <span>Thought{m.thinkingDurationSec ? ` for ${m.thinkingDurationSec}s` : ""}</span>
            )}
            <span className="coach-chevron" aria-hidden="true">
              {m.thinkingExpanded ? "▾" : "▸"}
            </span>
          </button>
          {m.thinkingExpanded && (
            <div className="coach-thinking-body">
              {hasThinkingTrace ? m.thinking : "Waiting for reasoning trace..."}
            </div>
          )}
        </div>
      )}

      {m.text && (
        <div className="coach-answer-content">
          <RichText
            text={m.text}
            lookup={lookup}
            onHoverRef={onHoverRef}
            onPinRef={onPinRef}
            pinnedTarget={pinnedTarget}
          />
          {m.streaming && <span className="stream-cursor" aria-hidden="true" />}
        </div>
      )}
    </div>
  );
});

export const CoachChat: React.FC<CoachChatProps> = ({
  matchId,
  currentTurn,
  coachMode,
  llmModel,
  defaultStarters,
  lookup,
  isActiveTab,
  onHoverRef,
  onPinRef,
  pinnedTarget,
  onStreamingChange,
  onJumpToTurn,
  pendingQuestion,
}) => {
  const [messages, setMessages] = useState<CoachMessage[]>(() => loadStoredMessages(matchId));
  const [starters, setStarters] = useState<string[]>(defaultStarters);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const abortRef = useRef<AbortController | null>(null);
  const feedRef = useRef<HTMLDivElement | null>(null);
  const feedBottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const isNearBottomRef = useRef(true);
  const activeMatchRef = useRef(matchId);
  const activeRequestIdRef = useRef(0);
  const lastPendingIdRef = useRef<number | null>(null);
  const idCounterRef = useRef(
    Math.max(1, ...loadStoredMessages(matchId).map((m) => (m.id ?? 0) + 1))
  );

  // Sync streaming state to parent tab indicator
  useEffect(() => {
    onStreamingChange?.(loading);
  }, [loading, onStreamingChange]);

  // Live elapsed timer while streaming/thinking (1s granularity is enough for a seconds counter)
  useEffect(() => {
    if (!loading) return;
    setNowMs(Date.now());
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [loading]);

  // Persist completed messages per match across tab switches / reloads within session.
  // Skip writes while tokens stream in; the final message is persisted once streaming ends.
  useEffect(() => {
    if (loading) return;
    saveStoredMessages(matchId, messages);
  }, [matchId, messages, loading]);

  // Only reset/reload when switching matches (NEVER on tab switch!)
  useEffect(() => {
    if (activeMatchRef.current === matchId) return;
    activeMatchRef.current = matchId;
    activeRequestIdRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    const restored = loadStoredMessages(matchId);
    idCounterRef.current = Math.max(1, ...restored.map((m) => (m.id ?? 0) + 1));
    setMessages(restored);
    setStarters(defaultStarters);
    setInput("");
    setLoading(false);
    setError(null);
  }, [matchId, defaultStarters]);

  // Abort active stream cleanly on full unmount
  useEffect(() => {
    return () => {
      activeRequestIdRef.current += 1;
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (messages.length === 0) {
      setStarters(defaultStarters);
    }
  }, [defaultStarters, messages.length]);

  // Auto-grow composer textarea cleanly
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 128)}px`;
  }, [input]);

  // Respect user scroll position and never scroll while tab is hidden
  useEffect(() => {
    if (!isActiveTab || !isNearBottomRef.current) return;
    feedBottomRef.current?.scrollIntoView({ block: "end" });
  }, [messages, isActiveTab]);

  const handleFeedScroll = () => {
    const el = feedRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    isNearBottomRef.current = distance < 80;
  };

  const stopStreaming = () => {
    activeRequestIdRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    setLoading(false);
    setMessages((prev) =>
      prev.map((m) =>
        m.streaming
          ? {
              ...m,
              streaming: false,
              status: undefined,
              thinkingDurationSec:
                m.thinkingDurationSec ??
                (m.startedAtMs ? Math.max(1, Math.round((Date.now() - m.startedAtMs) / 1000)) : undefined),
            }
          : m
      )
    );
  };

  const handleReset = () => {
    activeRequestIdRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    setLoading(false);
    setError(null);
    setInput("");
    setMessages([]);
    setStarters(defaultStarters);
    try {
      window.sessionStorage.removeItem(storageKeyFor(matchId));
    } catch {
      // ignore
    }
    textareaRef.current?.focus();
  };

  const toggleThinking = useCallback((id: number) => {
    setMessages((prev) =>
      prev.map((m) => (m.id === id ? { ...m, thinkingExpanded: !m.thinkingExpanded } : m))
    );
  }, []);

  const submitQuestion = async (question: string) => {
    const q = question.trim();
    if (!q || loading) return;

    const requestMatchId = matchId;
    const requestId = ++activeRequestIdRef.current;

    const history: CoachHistoryItem[] = messages
      .filter((m) => m.text.trim().length > 0 && !m.streaming)
      .slice(-10)
      .map((m) => ({ role: m.role, text: m.text }));

    const userMsgId = idCounterRef.current++;
    const assistantMsgId = idCounterRef.current++;
    const anchoredTurn = currentTurn;
    const startTs = Date.now();

    isNearBottomRef.current = true;
    setError(null);
    setInput("");
    setLoading(true);
    setNowMs(startTs);
    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: "user", turn: anchoredTurn, text: q },
      {
        id: assistantMsgId,
        role: "assistant",
        turn: anchoredTurn,
        text: "",
        thinking: "",
        thinkingExpanded: false,
        startedAtMs: startTs,
        mode: coachMode,
        streaming: true,
        status: `Analyzing Turn ${anchoredTurn}...`,
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    const isCurrent = () =>
      activeMatchRef.current === requestMatchId && activeRequestIdRef.current === requestId;

    try {
      await askCoachStream(
        requestMatchId,
        anchoredTurn,
        q,
        history,
        {
          onStatus: (status) => {
            if (!isCurrent()) return;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId && !m.text
                  ? { ...m, status: status === "thinking" ? "Thinking..." : status }
                  : m
              )
            );
          },
          onThinking: (delta) => {
            if (!isCurrent()) return;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? {
                      ...m,
                      thinking: (m.thinking ?? "") + delta,
                      status: !m.text ? "Thinking..." : undefined,
                    }
                  : m
              )
            );
          },
          onDelta: (delta) => {
            if (!isCurrent()) return;
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== assistantMsgId) return m;
                const dur =
                  m.thinkingDurationSec ??
                  (m.thinking && m.startedAtMs
                    ? Math.max(1, Math.round((Date.now() - m.startedAtMs) / 1000))
                    : undefined);
                return {
                  ...m,
                  text: m.text + delta,
                  status: undefined,
                  thinkingDurationSec: dur,
                };
              })
            );
          },
          onDone: (resp) => {
            if (!isCurrent()) return;
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== assistantMsgId) return m;
                const dur =
                  m.thinkingDurationSec ??
                  (m.thinking && m.startedAtMs
                    ? Math.max(1, Math.round((Date.now() - m.startedAtMs) / 1000))
                    : undefined);
                return {
                  ...m,
                  turn: resp.turn,
                  text: resp.answer || m.text || "No response returned.",
                  mode: resp.mode,
                  fallbackReason: resp.fallback_reason ?? null,
                  thinkingDurationSec: dur,
                  streaming: false,
                  status: undefined,
                };
              })
            );
            if (resp.suggested_questions?.length) {
              setStarters(resp.suggested_questions);
            }
          },
        },
        controller.signal
      );
    } catch (err) {
      if (!isCurrent()) return;
      if (err instanceof DOMException && err.name === "AbortError") {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsgId
              ? { ...m, streaming: false, status: undefined }
              : m
          )
        );
      } else {
        setError(err instanceof Error ? err.message : "Could not reach coach endpoint.");
        setMessages((prev) =>
          prev.filter((m) => !(m.id === assistantMsgId && !m.text && !m.thinking))
        );
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
      if (isCurrent()) {
        setLoading(false);
      }
    }
  };

  // Keep a ref to the latest submit so the pending-question effect doesn't re-fire on every render
  const submitRef = useRef(submitQuestion);
  submitRef.current = submitQuestion;

  useEffect(() => {
    if (!pendingQuestion || lastPendingIdRef.current === pendingQuestion.id) return;
    lastPendingIdRef.current = pendingQuestion.id;
    if (loading) {
      // Don't interrupt an in-flight answer; stage the question in the composer instead
      setInput(pendingQuestion.text);
      textareaRef.current?.focus();
      return;
    }
    void submitRef.current(pendingQuestion.text);
  }, [pendingQuestion, loading]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    submitQuestion(input);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submitQuestion(input);
    } else if (e.key === "Escape") {
      e.currentTarget.blur();
    }
  };

  return (
    <div className="coach-chat-shell">
      <div className="coach-header-bar">
        <div className="coach-header-left">
          <span className="coach-turn-pill">Turn {currentTurn}</span>
          <span className="coach-model-tag">
            <span className={`coach-model-dot ${coachMode === "llm" ? "live" : ""}`} aria-hidden="true" />
            {coachMode === "llm" ? (llmModel ?? "LLM") : "Local Engine"}
          </span>
        </div>
        <button
          id="coach-reset-btn"
          type="button"
          className="coach-reset-btn"
          onClick={handleReset}
          disabled={messages.length === 0 && !loading && !input}
          title="Clear conversation and start a fresh chat"
        >
          New chat
        </button>
      </div>

      <div
        ref={feedRef}
        className="chat-feed"
        role="log"
        aria-live="polite"
        onScroll={handleFeedScroll}
      >
        {messages.length === 0 ? (
          <div className="coach-empty-state">
            <div className="coach-empty-title">Ask Coach · Turn {currentTurn}</div>
            <p className="coach-empty-sub">
              Grounded in this board&apos;s exact hexes, vertices, ports, dice luck, and simulator data. Hover any <code className="md-code">V#</code>, <code className="md-code">E#</code>, or <code className="md-code">H#</code> reference in replies to highlight it on the board.
            </p>
            <div className="starter-questions">
              {starters.slice(0, 3).map((q, i) => (
                <button
                  key={`${i}-${q}`}
                  id={`coach-starter-${i}`}
                  type="button"
                  className="starter-btn"
                  onClick={() => submitQuestion(q)}
                  disabled={loading}
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <>
            {messages.map((m) => (
              <MessageView
                key={m.id}
                m={m}
                elapsedSec={
                  m.streaming && m.startedAtMs ? Math.round((nowMs - m.startedAtMs) / 1000) : 0
                }
                llmModel={llmModel}
                lookup={lookup}
                onHoverRef={onHoverRef}
                onPinRef={onPinRef}
                pinnedTarget={pinnedTarget}
                onToggleThinking={toggleThinking}
                onJumpToTurn={onJumpToTurn}
              />
            ))}

            {!loading && starters.length > 0 && (
              <div className="coach-followups">
                {starters.slice(0, 2).map((q, i) => (
                  <button
                    key={`fu-${i}-${q}`}
                    type="button"
                    className="coach-followup-chip"
                    onClick={() => submitQuestion(q)}
                  >
                    {q}
                  </button>
                ))}
              </div>
            )}
          </>
        )}
        <div ref={feedBottomRef} />
      </div>

      {error && (
        <div className="coach-error-wrap">
          <div className="error-box">{error}</div>
        </div>
      )}

      <div className="coach-composer-wrap">
        <form className="coach-composer" onSubmit={handleSubmit}>
          <textarea
            ref={textareaRef}
            id="coach-question-input"
            className="coach-textarea"
            rows={1}
            placeholder={`Ask about Turn ${currentTurn}...`}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={loading}
          />
          {loading ? (
            <button
              id="coach-stop-btn"
              type="button"
              className="coach-icon-btn stop"
              onClick={stopStreaming}
              title="Stop generating"
              aria-label="Stop generating"
            >
              <svg viewBox="0 0 16 16" width="12" height="12" fill="currentColor" aria-hidden="true">
                <rect x="3" y="3" width="10" height="10" rx="2" />
              </svg>
            </button>
          ) : (
            <button
              id="coach-send-btn"
              type="submit"
              className="coach-icon-btn send"
              disabled={!input.trim()}
              title="Send message (Enter)"
              aria-label="Send message"
            >
              <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M8 13V3" />
                <path d="M3.5 7.5 8 3l4.5 4.5" />
              </svg>
            </button>
          )}
        </form>
      </div>
    </div>
  );
};
