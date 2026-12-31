import React, { useState } from "react";
import { askCoach } from "../api";

interface CoachMessage {
  id: number;
  role: "user" | "assistant";
  turn: number;
  text: string;
  mode?: "llm" | "local_engine";
}

interface CoachChatProps {
  matchId: string;
  currentTurn: number;
  coachMode: "llm" | "local_engine";
  defaultStarters: string[];
}

export const CoachChat: React.FC<CoachChatProps> = ({
  matchId,
  currentTurn,
  coachMode,
  defaultStarters,
}) => {
  const [messages, setMessages] = useState<CoachMessage[]>([]);
  const [starters, setStarters] = useState<string[]>(defaultStarters);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submitQuestion = async (question: string) => {
    const q = question.trim();
    if (!q || loading) return;
    setError(null);
    setInput("");
    setMessages((prev) => [
      ...prev,
      { id: Date.now(), role: "user", turn: currentTurn, text: q },
    ]);
    setLoading(true);
    try {
      const resp = await askCoach(matchId, currentTurn, q);
      setMessages((prev) => [
        ...prev,
        {
          id: Date.now() + 1,
          role: "assistant",
          turn: resp.turn,
          text: resp.answer,
          mode: resp.mode,
        },
      ]);
      if (resp.suggested_questions?.length) {
        setStarters(resp.suggested_questions);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach coach endpoint.");
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    submitQuestion(input);
  };

  return (
    <div className="inspector-body" style={{ display: "flex", flexDirection: "column", minHeight: 420 }}>
      <div className="coach-anchor">
        <span>Anchored to Turn {currentTurn}</span>
        <span>{coachMode === "llm" ? "LLM + Engine" : "Local Engine"}</span>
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

      <div className="chat-feed">
        {messages.length === 0 ? (
          <div className="coach-note-box" style={{ color: "var(--muted)" }}>
            Ask about this turn&apos;s trades, robber targeting, opening placements, engine alternatives, or dice luck. Responses are grounded directly in simulator output.
          </div>
        ) : (
          messages.map((m) => (
            <div key={m.id} className={`msg ${m.role}`}>
              {m.role === "assistant" && (
                <div className="msg-meta">
                  Coach · Turn {m.turn} · {m.mode === "llm" ? "LLM" : "Deterministic Engine"}
                </div>
              )}
              {m.text}
            </div>
          ))
        )}
        {loading && (
          <div className="msg assistant" style={{ color: "var(--muted)" }}>
            Analyzing Turn {currentTurn}...
          </div>
        )}
      </div>

      {error && <div className="error-box">{error}</div>}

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
        <button
          id="coach-send-btn"
          type="submit"
          className="btn btn-primary"
          disabled={loading || !input.trim()}
        >
          Ask
        </button>
      </form>
    </div>
  );
};
