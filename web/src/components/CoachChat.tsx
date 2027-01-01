import React, { useEffect, useRef, useState } from "react";
import { type CoachHistoryItem, askCoachStream } from "../api";

interface CoachMessage {
  id: number;
  role: "user" | "assistant";
  turn: number;
  text: string;
  mode?: "llm" | "local_engine";
  fallbackReason?: string | null;
  streaming?: boolean;
  status?: string;
}

interface CoachChatProps {
  matchId: string;
  currentTurn: number;
  coachMode: "llm" | "local_engine";
  llmModel?: string | null;
  defaultStarters: string[];
}

export const CoachChat: React.FC<CoachChatProps> = ({
  matchId,
  currentTurn,
  coachMode,
  llmModel,
  defaultStarters,
}) => {
  const [messages, setMessages] = useState<CoachMessage[]>([]);
  const [starters, setStarters] = useState<string[]>(defaultStarters);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const feedBottomRef = useRef<HTMLDivElement | null>(null);
  const idCounterRef = useRef(1);

  // Reset conversation and cancel any in-flight stream when switching matches
  useEffect(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setMessages([]);
    setStarters(defaultStarters);
    setInput("");
    setLoading(false);
    setError(null);
    return () => {
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, [matchId]);

  useEffect(() => {
    if (messages.length === 0) {
      setStarters(defaultStarters);
    }
  }, [defaultStarters, messages.length]);

  useEffect(() => {
    feedBottomRef.current?.scrollIntoView({ block: "end" });
  }, [messages]);

  const stopStreaming = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setLoading(false);
    setMessages((prev) =>
      prev.map((m) => (m.streaming ? { ...m, streaming: false, status: undefined } : m))
    );
  };

  const submitQuestion = async (question: string) => {
    const q = question.trim();
    if (!q || loading) return;

    const history: CoachHistoryItem[] = messages
      .filter((m) => m.text.trim().length > 0 && !m.streaming)
      .slice(-10)
      .map((m) => ({ role: m.role, text: m.text }));

    const userMsgId = idCounterRef.current++;
    const assistantMsgId = idCounterRef.current++;
    const anchoredTurn = currentTurn;

    setError(null);
    setInput("");
    setLoading(true);
    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: "user", turn: anchoredTurn, text: q },
      {
        id: assistantMsgId,
        role: "assistant",
        turn: anchoredTurn,
        text: "",
        mode: coachMode,
        streaming: true,
        status: `Analyzing Turn ${anchoredTurn}...`,
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await askCoachStream(
        matchId,
        anchoredTurn,
        q,
        history,
        {
          onStatus: (status) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId && !m.text
                  ? { ...m, status: status === "thinking" ? "Thinking..." : status }
                  : m
              )
            );
          },
          onDelta: (delta) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? { ...m, text: m.text + delta, status: undefined }
                  : m
              )
            );
          },
          onDone: (resp) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? {
                      ...m,
                      turn: resp.turn,
                      text: resp.answer || m.text || "No response returned.",
                      mode: resp.mode,
                      fallbackReason: resp.fallback_reason ?? null,
                      streaming: false,
                      status: undefined,
                    }
                  : m
              )
            );
            if (resp.suggested_questions?.length) {
              setStarters(resp.suggested_questions);
            }
          },
        },
        controller.signal
      );
    } catch (err) {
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
          prev.filter((m) => !(m.id === assistantMsgId && !m.text))
        );
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
      setLoading(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    submitQuestion(input);
  };

  return (
    <div className="coach-chat-shell">
      <div className="coach-top-strip">
        <div className="coach-anchor">
          <span>Anchored to Turn {currentTurn}</span>
          <span>{coachMode === "llm" ? `${llmModel ?? "LLM"} + Engine` : "Local Engine"}</span>
        </div>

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

      <div className="chat-feed" role="log" aria-live="polite">
        {messages.length === 0 ? (
          <div className="coach-note-box" style={{ color: "var(--muted)" }}>
            Ask about opening placements (e.g., comparing specific hex numbers like 9-5-10 vs your pick), resource scarcity, trades, robber targeting, or dice luck. Responses stream live and stay grounded in the board geometry and simulator data.
          </div>
        ) : (
          messages.map((m) => (
            <div key={m.id} className={`msg ${m.role}`}>
              {m.role === "assistant" && (
                <>
                  <div className="msg-meta">
                    Coach · Turn {m.turn} ·{" "}
                    {m.mode === "llm" ? (llmModel ?? "LLM") : "Deterministic Engine"}
                  </div>
                  {m.fallbackReason && (
                    <div className="msg-fallback-note">
                      LLM unavailable ({m.fallbackReason}) — showing deterministic engine summary.
                    </div>
                  )}
                </>
              )}
              {m.text ? (
                <>
                  {m.text}
                  {m.streaming && <span className="stream-cursor" aria-hidden="true" />}
                </>
              ) : (
                <span className="msg-status">{m.status ?? "Analyzing..."}</span>
              )}
            </div>
          ))
        )}
        <div ref={feedBottomRef} />
      </div>

      {error && (
        <div className="coach-error-wrap">
          <div className="error-box">{error}</div>
        </div>
      )}

      <form className="chat-form" onSubmit={handleSubmit}>
        <input
          id="coach-question-input"
          type="text"
          className="chat-input"
          placeholder={`Ask about Turn ${currentTurn}...`}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={loading}
        />
        {loading ? (
          <button
            id="coach-stop-btn"
            type="button"
            className="btn btn-secondary"
            onClick={stopStreaming}
          >
            Stop
          </button>
        ) : (
          <button
            id="coach-send-btn"
            type="submit"
            className="btn btn-primary"
            disabled={!input.trim()}
          >
            Ask
          </button>
        )}
      </form>
    </div>
  );
};
