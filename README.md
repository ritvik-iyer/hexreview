# CatanReview — Colonist.io 4-Player Post-Game Match Review

A local-first, fair-play **post-game match review** toolkit for 4-player base Catan on Colonist.io. It passively records completed matches with zero in-game UI or automation, replays them through a pure-Python 4-player rules simulator and public-information belief tracker, and surfaces both **solo strategy** and **4-player social dynamics** (trades, leader-feeding, missed deals, robber politics, and table chat).

> **Fair-Play Policy (Strictly Post-Game Only):**
> The Chrome extension renders **no overlays, hints, or live advice** on Colonist.io and never clicks, sends, or modifies WebSocket frames. It is designed strictly for reviewing completed games after play ends. Never use automated bots or hidden-information tools in live games.

---

## Architecture

```text
[Colonist.io Browser Tab]  (zero in-game UI)
   │  Read-only WebSocket observer (MAIN world) + DOM log/chat MutationObserver
   ▼
[Chrome Extension — MV3]  (extension/)
   │  Buffers raw match trace in chrome.storage.local
   │  Export JSON or push to local backend after the game
   ▼  HTTP POST /api/matches/import
[Local Python / FastAPI Backend]  (backend/)
   ├── colonist_adapter.py  Raw WS/DOM capture  ──► Canonical MatchTrace v1 JSON
   ├── board.py / engine.py Pure-Python 4P base Catan rules & exact Longest Road DFS
   ├── beliefs.py           Public-info hand tracker (no omniscient peeking)
   ├── evaluator.py         Calibrated 4P heuristic + CRN Monte Carlo rollouts
   ├── social.py            4P ΔP_win trade equity, missed trades, robber politics
   └── coach.py             Provider-agnostic LLM coach + local deterministic fallback
   ▼  HTTP JSON (ReviewReport)
[React + Vite Match Review Web App]  (web/)
   └── Interactive SVG 19-hex board, 4P win-% timeline, Turn Inspector,
       Social & Trades panel, Turn-anchored Coach Chat, Dice Luck & Stats
```

---

## Local Quickstart

### Prerequisites
- Python 3.11+ (3.12 recommended; `uv` optional for faster installs)
- Node.js 20+ and npm
- Google Chrome (only needed to load the passive recorder extension)

### 1. Install dependencies
```bash
make install
```

### 2. Run the backend (port 8000)
```bash
make dev-backend
```
On first startup, the backend automatically seeds the bundled 4-player sample match (`fixtures/sample_4p_match.json`) so you can explore every review feature immediately.

### 3. Run the review web app (port 5173)
In a second terminal:
```bash
make dev-web
```
Open `http://localhost:5173` in your browser.

### 4. Build & load the Chrome extension (optional, for capturing live matches)
```bash
make build-extension
```
1. Open `chrome://extensions` in Chrome.
2. Enable **Developer mode**.
3. Click **Load unpacked** and select `extension/dist/`.
4. Play a normal 4-player base game on Colonist.io — the extension records silently with a subtle `REC` toolbar badge and zero page overlay.
5. After the match ends, click the extension icon and choose **Review Locally** or **Export JSON**.

---

## Optional LLM Coaching

By default (`LLM_PROVIDER=none`), CatanReview uses its built-in **local deterministic coaching engine** so everything works offline with zero API keys. Every explanation and Q&A response is grounded in the simulator's exact 4-player `ΔP_win` numbers, public beliefs, trade threads, and chat transcript.

To connect an LLM for richer prose explanations, copy `.env.example` to `.env` and fill in:
```bash
LLM_PROVIDER=openai      # none | openai | anthropic | gemini | ollama
LLM_API_KEY=your_key_here
LLM_MODEL=gpt-4o-mini    # or claude-3-5-sonnet-latest, gemini-2.5-flash, llama3.1
LLM_BASE_URL=            # optional custom endpoint (e.g., http://localhost:11434/v1 for Ollama)
```

---

## Running Tests & Regenerating Fixtures

```bash
# Regenerate verified 4-player synthetic and raw-Colonist fixtures
make generate-fixture

# Run backend pytest suite, extension tests + build, web typecheck + build
make test
```

---

## Project Layout

```text
colonist-review/
├── backend/
│   ├── catan_review/        # Core schema, board, engine, beliefs, evaluator, social, adapter, coach, API
│   ├── scripts/             # Fixture generator
│   └── tests/               # Comprehensive pytest suite
├── extension/
│   ├── src/                 # MV3 passive WS hook, DOM observer, background worker, popup
│   ├── tests/               # Parser & dedupe unit tests
│   └── manifest.json
├── fixtures/
│   ├── sample_4p_match.json
│   └── sample_colonist_raw.json
├── web/
│   └── src/                 # React + TypeScript + Vanilla CSS review app
├── Makefile
├── .env.example
└── LICENSE                  # MIT
```

---

## Roadmap & Contributions

- Base 4-player Catan is supported today (19 hexes, 54 vertices, 72 edges, 9 ports, all dev cards, domestic & maritime trades, Longest Road / Largest Army).
- Future extensions: updated Colonist WS schema mapping versions as their client evolves, cross-match trend analytics, and optional voice-chat transcript import.

## License

MIT
