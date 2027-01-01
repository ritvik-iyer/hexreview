# Changelog

All notable changes to **HexReview** (formerly CatanReview; backend, web app, and passive Chrome MV3 extension) are documented here in reverse chronological order.

## [0.4.1] - 2027-01-01

### Removed
- **Legacy pure-Python fallback engine (~1,240 net lines removed):** Fully deprecated and deleted the old Weibull race-time evaluator, heuristic spot/road scorers, short Python rollout loops, `2.0-py` mode, and `HEXREVIEW_ENGINE=python` toggle across `evaluator.py`, `social.py`, `analyzer.py`, `cae_adapter.py`, `api.py`, `coach.py`, `build_engine.py`, tests, and `docs/engine.md`. The compiled C++20 `catan-analysis-engine` (`2.0-cae`) is now the sole engine, failing fast via `require_cae_engine()` (and failing `make build-engine` with compiler install instructions) if `_cae_engine.{so,dylib,dll}` is missing.

### Performance
- **~1.9× faster full-match Deep analysis (`42.2s → 22.3s` on 4 cores; 2.36× faster opening draft):**
  - **Host-native C++20 + LTO build (`backend/scripts/build_engine.py`):** Enabled `-O3 -DNDEBUG`, hardware bitboard instructions (`-march=native` on x86/Linux, `-mcpu=native` on Apple Silicon for `POPCNT`/`BMI`/`NEON`), and parallel LTO (`-flto=thin` with Clang, `-flto=auto` with GCC) with automatic flag probing and `HEXREVIEW_PORTABLE_BUILD=1` / `HEXREVIEW_DISABLE_LTO=1` opt-outs.
  - **Zero-extra-playout opening alternative road extraction (`cae_bridge.cpp`):** Captures each non-played finalist's setup road directly from step 1 of its 600 confirmation playouts instead of running 24 separate road-eval passes (~14,400 redundant Turn-0 games eliminated, bit-for-bit identical confirmation outcomes).
  - **Dynamic multi-core chunking & lock-free wakeup (`cae_bridge.cpp`):** Replaced the `min(num_threads, 4)` chunk cap with dynamic `calc_chunks()` scaling to saturate 10–16 core machines; calling thread now participates as a worker with zero 25ms polling stalls when no progress callback is active, and progress mode wakes immediately on `std::condition_variable`.
  - **LPT scheduling & flattened paired evaluation (`cae_bridge.cpp`):** Sorted decision-review jobs by descending `(candidates × remaining-game weight)` and flattened all base + alternative states in `cae_eval_paired_states` into one balanced parallel work queue.
  - **Opening screening & Python orchestration (`evaluator.py`, `analyzer.py`, `social.py`):** Aligned opening `first_playouts` to `32` (480 screening + 600 unbiased confirmation, identical top picks/grades), cached `TopologyMap` and `board_j` once per match, and removed ~350 redundant per-turn `GameState` / `PublicBeliefTracker` clones.

### Fixed
- **Setup confirmation dev-deck shuffling (`cae_bridge.cpp`):** Added Fisher-Yates `shuffle_undrawn()` to opening confirmation and setup-road playouts so the undrawn development deck is properly randomized on every playout (matching `winrate.cpp`).
- **Setup road-check playout count & CRN baseline alignment (`cae_bridge.cpp`):** Fixed `r_play` previously ignoring `road_playouts` (was pinned to `600` instead of `300`) and aligned the paired road delta to the exact matched `[0..r_play-1]` confirmation seed prefix.
- **Lockstep versioning:** Bumped all 7 version declarations (`pyproject.toml`, `__init__.py`, `api.py`, `web/package.json`, `extension/package.json`, `extension/manifest.json`, `HOOK_VERSION`) to `0.4.1`.

## [0.4.0] - 2027-01-01

### Added
- **Engine v2 built on MIT `catan-analysis-engine`:** Vendored [`Qasdfyk/catan-analysis-engine`](https://github.com/Qasdfyk/catan-analysis-engine) (pinned at `fb916e42`, MIT License, with [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)) and its 79 MAP-Elites 4-player trading bots trained across 7.4M games, wrapped via a multi-threaded C++20 `ctypes` bridge (`cae_bridge.cpp`), verified 19-hex / 54-vertex / 72-edge topology bijection (`cae_adapter.py`), and parallel compiler (`backend/scripts/build_engine.py`, `make build-engine`).
- **Pure-engine opening draft, setup road check, timeline, turn decisions, and social dynamics:** Replaced heuristic pre-filters and short Python rollouts with full-game Deep-mode Successive Halving + fresh 600-game confirmation playouts, paired standard errors (`±SE`), `within_noise` tie gating (`loss < 1.96 × SE`), whole-turn settling (`settle_turns`), structured move explanations (`explain()`), and paired-playout trade/robber/missed-deal evaluation with exact per-playout random steals.
- **Live analysis progress bar & SSE endpoints:** Added non-blocking worker-thread analysis execution, `GET /api/analysis/progress`, `POST /api/matches/demo/stream`, and `POST /api/matches/{match_id}/reanalyze/stream` (plus a **Re-analyze** button in the top bar and automatic progress banner when background Chrome extension imports run).
- **Engine quality regression suite (`backend/tests/test_engine_quality.py`):** Covers topology bijection, opening draft regression (verifying zero `99%` Pick #1 spike, chart/card parity, and OWS dominance), leader-feeding trade detection, noise gating, Python fallback correctness, and SSE progress streaming.

### Fixed
- **Pick #1 `99%` win-probability spike & chart/card contradiction:** Setup turns now pull their exact 4-player confirmation win shares from the opening review (anchored to 25% pre-draft), so Turn 0–7 chart curves and Opening Placement cards agree identically. Also fixed the Python fallback to complete the snake draft before evaluating setup states.
- **Infinite Longest Road / Largest Army printer bug (Python fallback):** Separated one-time 2-VP awards from recurring steady-state VP pace in `expected_turns_to_win()` so wood/brick spots no longer beat strong OWS/balanced positions.
- **Free-extra-turn & double-roll bias:** Fixed turn-alternative and trade/robber evaluators so post-roll states finish the active turn without rolling dice a second time, and whole-turn settling prevents same-turn build reordering from being flagged as mistakes.
- **Moved-folder `bad interpreter` error in `Makefile`:** Switched `PYTEST` and `UVICORN` to `$(PYTHON) -m pytest` and `$(PYTHON) -m uvicorn` so `make start` and `make test` work cleanly after renaming or moving the repository folder.

### Changed
- **UI uncertainty & Coach updates:** Updated `TurnInspector` to show `WITHIN NOISE` / `TIED` badges, paired `±SE`, setup road checks, and grounded engine explanations; updated `CoachService` prompts and context to describe Engine v2 MAP-Elites trading playouts accurately.
- **Docs & CI:** Updated `README.md`, `docs/engine.md`, `CONTRIBUTING.md`, and `.github/workflows/ci.yml` to compile and test the native C++20 engine automatically.
- **Lockstep versioning:** Bumped all 7 version declarations (`pyproject.toml`, `__init__.py`, `api.py`, `web/package.json`, `extension/package.json`, `extension/manifest.json`, `HOOK_VERSION`) to `0.4.0`.

## [0.3.0] - 2027-01-01

### Added
- **Brand & trademark cleanup (`HexReview`):** Renamed all user-facing branding (UI, API title, extension name, LICENSE, docs) to **HexReview** with clear unofficial / non-affiliation disclaimers. Internal module (`backend/catan_review/`), SQLite file (`data/catan_review.db`), and browser storage keys remain unchanged for seamless upgrades.
- **Branded extension icons:** Added supersampled 16×16, 48×48, and 128×128 hex PNG icons in `extension/icons/` wired into `manifest.json` and `extension/build.mjs`.
- **Opt-in demo match (`POST /api/matches/demo`):** Empty welcome screen now offers a one-click **Load Sample Match** button loading the bundled synthetic fixture (`fixtures/sample_4p_match.json`) while keeping fresh databases strictly empty.
- **Public-repo CI, scripts & community docs:** Added `.github/workflows/ci.yml` (version lockstep, Python 3.11/3.12 pytest, extension tests/typecheck/build, web `oxlint --deny-warnings` + build), `.github/dependabot.yml`, `scripts/check_versions.py`, `make lint`, `make check-versions`, `make package-extension`, `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, issue templates (including Colonist protocol changes), PR template, and Retina screenshots in `docs/screenshots/`.

### Security & Fair-Play
- **Fixed Gemini API key leakage in errors:** Moved Gemini auth from `?key=` query parameters to the `x-goog-api-key` HTTP header in both streaming and non-streaming calls, and added `_sanitize_error_text()` to scrub secrets and query keys from logs and `fallback_reason` banners.
- **Least-privilege extension permissions:** Replaced Chrome's broad `"tabs"` permission with `"activeTab"` so Chrome no longer displays a *"Read your browsing history"* warning.
- **Enforced post-game lock in code:** Disabled syncing while `status === "recording"` in both the popup (`Match in progress`) and background worker (with a **Mark Finished** escape hatch only after leaving `colonist.io` for abandoned/disconnected matches).
- **Prompt-injection boundary for table chat:** Wrapped player chat messages in `<table_chat>` tags and instructed the LLM coach and table-talk analyzer to treat them strictly as untrusted dialogue data.
- **API hardening:** Disabled unnecessary `allow_credentials` on CORS, added optional `HEXREVIEW_CORS_ORIGINS` env support, and enforced a 20 MB body cap (`HTTP 413`) on `POST /api/matches/import`.
- **Scrubbed personal test identifiers from git history:** Replaced real test account/game ID strings with synthetic placeholders across commit history before public release.

### Changed
- **Simplified recording-first workflow:** Removed manual JSON export (`downloadJson` / `JSON` button) from the extension popup and removed the **Import Match JSON** modal from the web app, focusing the UX on passive auto-sync and **Load Sample Match**.
- **Clean lint & portable installs:** Fixed all 4 `oxlint` warnings in `CoachChat.tsx` (now `0 errors, 0 warnings`), dropped the hardcoded `--python 3.12` pin in `make install`, auto-built `extension/dist/` during `make install`, declared `engines.node >= 22.6.0`, updated `.env.example` (`LLM_THINK=auto`, cloud examples, `HEXREVIEW_CORS_ORIGINS`), and hardened `.gitignore`.
- **Rewrote `README.md` & `extension/README.md`:** Fixed stale Node/auto-seed/Ollama claims, added screenshots, quickstart, honest caveats, keyboard shortcuts, and distribution instructions.
- **Lockstep versioning:** Bumped all 7 version declarations (`pyproject.toml`, `__init__.py`, `api.py`, `web/package.json`, `extension/package.json`, `extension/manifest.json`, `HOOK_VERSION`) to `0.3.0`.

## [0.2.7] - 2027-01-01

### Added
- **Always-reachable turn navigation:** Compact `‹ n/N ›` stepper in the board header (no more scrolling to the playback bar), a `n/N` counter beside the scrubber, and previous/next **Key moment** controls.
- **Keyboard shortcuts + reference dialog (`?`):** `←/→` turn, `Shift+←/→` jump between *your* turns, `P`/`N` previous/next key moment, `Home`/`End`, `Space` play, `1–4` switch tabs, `C` focus the coach composer, `/` search the library, `I` toggle board IDs, `Esc` clear pins/previews and close dialogs. Buttons and tabs show their shortcut in tooltips.
- **Resume where you left off:** The current position is saved per match and mirrored into the URL (`?match=…&step=…`), so reloads, deep links, and switching between matches return you to the same turn.
- **Win-probability chart hover:** Hover anywhere on the chart for a tooltip with the turn, its key-moment headline, and all four players' equities ranked; your own line is drawn heavier and on top, and the opening draft region is shaded.
- **Turn Review → Coach hand-off:** "Ask coach why →" on every Played-vs-Engine section sends a turn-specific question (naming the exact vertices/edges and the engine's preferred line) straight to Ask Coach. If the coach is mid-answer, the question is staged in the composer instead of interrupting.
- **Coach reply utilities:** Hover-revealed **Copy** button on answers, and clickable `Turn N` anchors that move the board to the turn an answer was about while staying in the chat.
- **Markdown tables and rules** in coach replies (GFM pipe tables with interactive `V#`/`E#`/`H#` chips inside cells; `---` renders as a divider).
- **Metric explanations:** Hover any scorecard metric (Overall, Placements, Solo, Social, Dice Luck) for a one-line definition.

### Changed
- **Performance:** Memoized `RichText`, `TurnInspector`, `WinProbChart`, `SocialPanel`, `LuckStatsPanel`, and `MatchSidebar` with stable callbacks in `App.tsx`; coach messages render through a memoized row so streamed tokens, the 1s elapsed timer, and board hovers no longer re-parse the whole chat history. Chat history is persisted once per completed answer instead of on every streamed token.
- **Library search** is debounced (180ms) with a sequence guard so out-of-order responses can't overwrite newer results.
- **Turn Review** scrolls back to the top when you move to a new turn.
- **Cleaner opening-draft notes:** Notes now name both spots as chips and drop duplicated pip text, e.g. "Played V36 (10 pips; 3-resource coverage) at 45.7% win rate. Engine preferred V39 (10 pips; brick, ore), +1.3% win equity." Existing matches pick this up when re-analyzed or re-imported.
- **Decluttered:** Removed the redundant sidebar-footer Import button (the top-bar button and collapsed-rail `+` remain), shortened board chips to `V12 ×` / `Preview ×`, and made the board's **IDs** toggle persistent.
- **Lockstep versioning:** Bumped backend (`pyproject.toml`, `api.py`), web (`web/package.json`), and extension (`manifest.json`, `package.json`, `HOOK_VERSION`) to `0.2.7`.

## [0.2.6] - 2027-01-01

### Added
- **Interactive cursor Catan board & floating tooltips:** Added transparent cursor hit layers across all 19 hexes, 9 ports, 72 edges, and 54 vertices (with strict vertex > edge > hex priority), rich floating hover tooltips (resource combos, pips, hit rates, ports, occupancy/distance-rule status, player payouts, robber state), distinct cobalt (`#2563EB`) inspection spotlights alongside green (`#15803D`) engine previews, click-to-pin highlights, dismissible status chips, and an **IDs** toggle showing `V#`/`H#` labels board-wide.
- **Interactive board-reference chips & safe Markdown (`RichText`):** Added zero-dependency XSS-safe Markdown rendering (headings, bold/italic, bullet/numbered lists, inline/fenced code, blockquotes) that automatically converts `V#`, `E#`, `H#`, `Vertex #`, `Edge #`, and `Hex #` mentions in Coach replies and Turn Review notes into hover/click chips linked to `HexBoard`.
- **Live streaming thinking deltas:** Emitted `{"type": "thinking", "delta": ...}` SSE events during Ollama, OpenAI, and Anthropic reasoning phases so long Gemma 4 thinking passes stay alive and stream into a collapsible **Thinking... / Thought for Xs** disclosure in the UI.
- **Chat persistence & New chat reset:** Kept `CoachChat` mounted across tab switches (with a live pulsing dot on the **Ask Coach** tab when responding in the background), persisted per-match conversations in `sessionStorage`, and added a **New chat** reset button.

### Changed
- **Played vs Engine Recommended comparison in `TurnInspector`:** Separated what was actually played (`PLAYED` card, with `ENGINE BEST` / `MATCHES ENGINE BEST` badges) from engine alternatives (`RECOMMENDED` / `ALTERNATIVE`) with readable hex combos, interactive ref chips, and side-by-side win probabilities plus `±X.X% vs played` deltas for both Opening Draft and main-phase turns.
- **Antigravity / ChatGPT-style Ask Coach interface:** Replaced the boxed chat chrome with a slim header (`Turn #`, model indicator dot, `New chat`), spacious empty welcome state with starters, compact dark user bubbles, borderless editorial assistant replies with Markdown, collapsible thinking trace with elapsed timer, smart scroll preservation, follow-up chips, and a rounded pill composer (`Enter` to send, `Shift+Enter` newline, circular `↑`/`■` action button).
- **Lockstep versioning:** Bumped backend (`pyproject.toml`, `api.py`), web (`web/package.json`), and extension (`manifest.json`, `package.json`, `HOOK_VERSION`) to `0.2.6`.

### Fixed
- **Long-stream reliability:** Extended Vite dev proxy `timeout` / `proxyTimeout` to `300000ms` and updated `askCoachStream` in `web/src/api.ts` to preserve accumulated streamed replies and LLM mode if an SSE stream closes before emitting a final `done` frame.

## [0.2.5] - 2027-01-01

### Fixed
- **Silent Ollama / Gemma 4 fallback in Ask Coach:** Switched `CoachService` from Ollama's OpenAI-compatible `/v1/chat/completions` endpoint (which ignores `think` control and can exhaust default token budgets on reasoning traces with empty `delta.content`) to Ollama's native `POST /api/chat` NDJSON streaming and non-streaming endpoints with explicit `options: {"num_ctx": 16384, "num_predict": 4096}`, a `180s` read timeout, automatic one-shot `think=False` retry when a chat stream produces empty visible content (omitted for `format: "json"` calls to avoid Ollama #15260), and `LLM_THINK` env override (`auto|true|false`).
- **Silent error swallowing & stale Coach mode:** Logged LLM errors with `logging.getLogger(__name__)`, added `fallback_reason` to `CoachResponse` and SSE `done` events, rendered an amber fallback warning banner in `CoachChat` whenever the deterministic engine answers instead of the configured LLM, increased `/api/tags` probe timeout from `0.4s` to `2.0s` (keeping cached models on transient timeout and shortening negative cache TTL to `5s`), and passed live `coachMode` / `llmModel` from `/api/health` in `App.tsx`.
- **Fallback keyword mis-routing on placement questions:** Removed bare `"block"` from robber keywords and expanded placement keywords (`settle`, `setup`, `pointing`, `spacing`, `road direction`) in `_local_answer()` so questions like `"Doesn't that block our settle spacing..."` no longer trigger unrelated robber summaries, and formatted setup vertices with hex numbers/terrains instead of opaque vertex IDs.
- **Setup road-direction dead-end bug (`_best_road_edge`):** Removed the invalid `+2.0` port bonus on the unbuildable 1-edge neighbor vertex and updated setup road scoring in `backend/catan_review/evaluator.py` to evaluate legal 1-hop and 2-hop open expansion spots and coastal ports while strongly penalizing blocked/cramped corridors and dead-ends.

### Changed
- **Richer Coach placement context & clean message alternation:** Folded verified match/turn context into a single `system` message (removing the synthetic `"Understood..."` assistant prefill) with strict `user`/`assistant` role normalization, added 1-road/2-road reachability and dead-end crowding notes to Opening Draft roads and alternatives, and added `combined R1+R2 pips` highlighting `[MISSING]` 0-pip resources for Round 2 placement alternatives.
- **Lockstep versioning:** Bumped backend (`pyproject.toml`, `api.py`), web (`web/package.json`), and extension (`manifest.json`, `package.json`, `HOOK_VERSION`) to `0.2.5`.

## [0.2.4] - 2027-01-01 (`2503e12`)

### Added
- **Streaming Coach LLM responses (SSE):** Added `POST /api/matches/{match_id}/coach/stream` with token-by-token streaming for Ollama, OpenAI, Anthropic, and Gemini, plus a **Stop** button (`AbortController`) in the Ask Coach tab.
- **Stateful thinking-tag stream stripper:** Added `_ThinkingTagStripper` in `backend/catan_review/coach.py` to strip `<think>...</think>` and `<|channel>thought...<channel|>` blocks cleanly across split streaming chunks and surface `"Thinking..."` status for `delta.reasoning` / `delta.reasoning_content` tokens without leaking reasoning traces.
- **Multi-turn Coach memory:** Extended `CoachRequest` with optional `history` (`CoachChatMessage[]`) so follow-up questions in the Ask Coach tab preserve conversation context.
- **Versioned Changelog & Lockstep Versioning:** Added this `CHANGELOG.md` and synchronized all component versions (`backend/pyproject.toml`, `backend/catan_review/api.py`, `web/package.json`, `extension/package.json`, `extension/manifest.json`, and `HOOK_VERSION`) to `0.2.4`. All future releases keep backend, web, and extension versions strictly in lockstep.

### Changed
- **Deeply grounded Coach context & prompt:** Rebuilt `CoachService._build_turn_context()` and the Coach system prompt to include full board resource scarcity pips, exact hex-intersection notation (e.g., `9-5-10 -> V14 [9-ore / 5-wheat / 10-wood = 11 pips]`), coastal port adjacency, all 8 Opening Draft picks plus top CRN alternatives, a notable high-pip intersection directory, per-player per-resource pip production, turn actions, match-wide key moments/dice luck, and an explicit simulator transparency note explaining that CRN rollouts omit human-to-human trade negotiation.

### Fixed
- **Ask Coach chat box overlay bug:** Refactored `CoachChat` layout into a dedicated flex shell (`.coach-chat-shell`) with an independently scrolling `.chat-feed` (`min-height: 0; overflow-y: auto`), auto-scroll to latest message, and a permanently docked opaque `.chat-form` footer so the input bar can never overlap message bubbles. Also fixed match switching to reset chat state and abort active streams cleanly.

## [0.2.3] - 2027-01-01 (`500f929`)

### Fixed
- **Premature match truncation after Turn 10:** Removed unverified `frameType === 43` from `isGameOver` in `extension/src/ws_protocol.ts`; restricted completion strictly to verified `endGameState`, `turnState === 3`, or `gameLogState` entries with `text.type === 45`.
- **Silent frame dropping on active games:** Filtered `socket_close` strictly to `activeGameSocketUrl` (`>= 8` gameplay events), resumed recording whenever real gameplay diffs arrive after a spurious or reconnect completion, allowed automatic re-sync when additional frames arrive, and restricted DOM `/won the game/i` completion strictly to `entry.kind === "log"` (never player chat).
- **`Extension context invalidated` errors:** Added `isContextValid()` guards, safe `chrome.storage.*`/`chrome.runtime.*` wrappers, and listener/`MutationObserver` teardown in `extension/src/content.ts` so reloading the extension while a `colonist.io` tab is open exits cleanly.
- **Hidden VP & exact winner parsing:** Added `45: "game_winner"` to `COLONIST_SCHEMA_MAP["game_log_types"]` and upgraded `_emit_game_over` (plus standalone non-diff `endGameState` frames) in `backend/catan_review/colonist_adapter.py` to resolve exact winners and revealed hidden VPs from `endGameState.players`.

## [0.2.2] - 2027-01-01 (`779cd73`)

### Fixed
- **Ghost `"Recording"` lobby card in extension popup:** Kept pre-snapshot lobby WebSocket frames strictly in memory (never persisting to `chrome.storage.local` until a real board snapshot arrives) and added `pruneStaleLobbyEntries()` to clean up leftover `no snapshot · Recording` cards.
- **Auto-sync storage race:** Waited for the `chrome.storage.local.set` callback before sending `AUTO_SYNC_MATCH`, mirrored `syncStatus`/`syncedMatchId`/`syncedAt` from `chrome.storage.onChanged`, and prevented trailing frames from clobbering synced status.
- **Opening Draft turns & final setup road:** Updated `_parse_colonist_live_ws` to assign sequential turns `0..7` to the 8 snake-draft picks (main phase starting at `turn = 8`), emit setup pieces *before* the `turnState >= 1` transition so the 8th free setup road is never mis-classified as paid, and sync `prev_turn_color` before rolls to eliminate phantom `end_turn` events.

### Changed
- **Opening Draft UI clarity:** Updated `HexBoard`, `TurnInspector`, and `WinProbChart` to label `Opening Draft · Pick #N (Player)`, render all matching placement cards per turn with player names, and toggle the **Draft** button between Pick #1 and the last setup pick.

## [0.2.1] - 2027-01-01 (`1d6826b`)

### Fixed
- **`document_start` WS hook handshake deadlock:** Extracted `extension/src/ws_hook_core.ts` so `ws_hook.js` posts decoded frames immediately without blocking on `CONTENT_READY_SOURCE`, while retaining an early replay buffer for late-attaching content scripts.
- **Fragile `Proxy(WebSocket)` & socket filtering:** Replaced `Proxy(WebSocket)` with a plain strictly read-only constructor wrapper (`ws.send` untouched) and observed any `ws:`/`wss:` socket opened on `colonist.io`.
- **Resilient MessagePack decoding:** Added `extension/src/ws_decode.ts` with `decodeMulti` fallback, `BigInt`/`Map`/`Uint8Array`/`ExtData` sanitization, and hex-prefix error reporting.
- **Adapter robustness:** Updated `backend/catan_review/colonist_adapter.py` to recognize structural `gameState.mapState.tileHexStates` snapshots and ignore sea tiles (`type == 8`).

### Added
- **Live capture diagnostics:** Added unique timestamped session IDs for bot matches, `<img alt="...">` DOM log extraction, popup live hook-status banner (`Refresh Tab` button when detached), and per-match diagnostic hints.

## [0.2.0] - 2027-01-01 (`a0cc8bd`, `67a2f49`, `6f17b10`)

### Added
- **Live Colonist.io MessagePack adapter (`a0cc8bd`):** Added `_parse_colonist_live_ws`, exact 19/54/72/9 coordinate bijection, dynamic 12-color mapping, dev card IDs (`13=monopoly, 14=road_building, 15=year_of_plenty`), zero-export auto-sync, and `capture_warning` banner.
- **LLM board-context table-talk analysis (`67a2f49`):** Replaced keyword regexes with `CoachService.analyze_table_talk()` and `POST /api/matches/{id}/analyze-social`.
- **Gemma 4 / Qwen 3.8 Ollama support (`6f17b10`):** Prioritized `gemma4:26b`, `qwen3.8:27b`, `gemma4:31b`, `gemma4:12b`, and `qwen3.5:9b`, added thinking-tag stripping, `json_mode=True`, and bumped timeouts/token budgets.

### Changed
- **Clean DB & unbiased math (`67a2f49`):** Removed dummy DB seeding (`make reset-db`), upgraded `beliefs.py` to probability-weighted Bayesian worlds, fixed hidden dev-card accounting in `engine.py`, replaced heuristic win probs with Weibull competing-risks `analytical_win_probs()` and CRN post-draft grading, implemented robber-aware `compute_dice_luck()`, and switched scores to Equity-Preserved Accuracy `100 * exp(-7.5 * mean_equity_loss)`.

## [0.1.0] - 2026-12-31 (`2cf6ea3`, `3c7fc10`)

### Added
- **Initial CatanReview platform (`2cf6ea3`):** FastAPI backend, deterministic 4-player base Catan engine, React/Vite interactive replay UI, passive Chrome MV3 extension, and test fixtures.
- **Developer workflow & Match Library (`3c7fc10`):** Added single-terminal `make start`/`make stop`/`make fresh-install`, SQLite match persistence, collapsible Match Library sidebar, and multi-account filtering.
