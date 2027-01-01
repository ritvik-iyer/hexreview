<div align="center">

# HexReview

**Post-game match review, opening placement grader, 4-player trade equity analyzer, and AI coach for Colonist.io.**

Strictly passive · Zero in-game overlays · Local-first SQLite · Bring-your-own LLM or offline deterministic engine

[![CI](https://github.com/ritvik-iyer/colonist-review/actions/workflows/ci.yml/badge.svg)](https://github.com/ritvik-iyer/colonist-review/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/version-0.3.0-1c1917)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-d9a73e)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3d6b4f)](#prerequisites)
[![Node 22.6+](https://img.shields.io/badge/node-22.6%2B-2563eb)](#prerequisites)
[![Fair Play](https://img.shields.io/badge/fair--play-post--game%20only-15803d)](#fair-play-guarantee)

<img src="docs/screenshots/hero_board_review.png" alt="HexReview interactive 4-player board review showing opening draft Played vs Recommended comparison with win equity deltas" width="100%" />

</div>

---

## Why HexReview?

Most strategy game trackers stop at basic dice charts. **HexReview** is an unofficial, open-source, local-first toolkit built specifically for **4-player base hex strategy matches on Colonist.io**. It silently records finished games with zero in-game UI, reconstructs public-information hand beliefs without peeking at hidden cards, and lets you review every opening pick, build, trade, robber move, and table-chat message after the game ends.

- **Opening Draft Grader (Played vs Engine Pick):** Compare every starting settlement + road against simulated top candidates with exact resource combos, pip counts, road reachability, and `±%` win equity deltas — previewed directly on the board.
- **Interactive Cursor Board & Linked Chips:** Hover any hex, vertex, road edge, or port for exact payouts, hit rates, distance-rule status, and robber state. Every `V#`, `E#`, and `H#` reference inside Turn Review and Coach replies highlights and pins straight onto the board.
- **4-Player Social & Trade Equity:** Measures who actually gained and lost win probability on every accepted trade, flags *leader-feeding* deals and missed bank-avoiding trades, audits robber targeting against the true table leader, and tracks table-wide trade freezes.
- **Dice Luck vs Decisions:** Separates robber-aware expected card income from actual rolls so you know whether a tough loss came from cold dice or misplays.
- **Grounded AI Coach (Local Ollama or Cloud):** Stream coaching answers with collapsible reasoning traces and Markdown tables, anchored to any turn and grounded in the exact board geometry and simulator data. Works offline out of the box with a deterministic fallback engine.
- **Fast Replay & Multi-Account Library:** Local SQLite match library with account filtering, debounced search, per-match resume position (`?match=…&step=…`), hoverable win-probability chart, and full keyboard navigation.

---

## Feature Showcase

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/screenshots/coach_and_tooltip.png" alt="Ask Coach panel with interactive V17 chip spotlighting the settlement on the board and showing a floating inspection tooltip" />
      <p align="center"><strong>Ask Coach + Interactive Board Spotlight</strong><br />Click <em>Ask coach why →</em> from any turn, hover <code>V#</code>/<code>E#</code>/<code>H#</code> chips in replies to inspect spots live, copy answers, or jump the board to any referenced turn.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/screenshots/social_trades.png" alt="Social and Trades panel showing trade lifecycles, declined offers, smart underdog trades, and 4-player win probability shift bars" />
      <p align="center"><strong>4-Player Trade Equity &amp; Table Politics</strong><br />Tracks every offer lifecycle, scores executed deals across all four seats, highlights missed deals, and optionally analyzes table chat with your LLM.</p>
    </td>
  </tr>
</table>

---

## 3-Command Quickstart

Works on **macOS**, **Linux**, and **Windows (WSL2)**.

### Prerequisites
- **Python 3.11+** (`uv` optional — detected automatically for faster installs)
- **Node.js 22.6+** and `npm` *(required for running extension tests via `node --experimental-strip-types`)*
- **Google Chrome** *(only needed to record matches on Colonist.io)*

### 1. Clone, install & start
```bash
git clone https://github.com/ritvik-iyer/colonist-review.git
cd colonist-review
make install   # sets up backend/.venv, installs web & extension deps, builds extension/dist/
make start     # runs FastAPI (127.0.0.1:8000) and React UI (localhost:5173) together
```

Open **`http://localhost:5173`**. Your database starts strictly empty — click **Load Sample Match** on the welcome screen to explore the bundled synthetic 4-player game (`sample-4p-001`) right away.

Press `Ctrl+C` (or run `make stop` in another terminal) to stop both servers cleanly.

### 2. Load the passive Chrome recorder extension
`make install` already built `extension/dist/` for you:

1. Open `chrome://extensions` in Chrome.
2. Enable **Developer mode** (top-right toggle).
3. Click **Load unpacked** and select `extension/dist/`.
4. *(Optional)* Click the HexReview toolbar icon and enter your **Active Colonist Account** if you play across multiple accounts.
5. Play a normal 4-player base game on Colonist.io — finished matches **auto-sync** directly into your local HexReview sidebar once the game ends.

> See [extension/README.md](extension/README.md) for permissions (`activeTab`, zero browsing-history access) and the built-in post-game lock.

---

## Optional AI Coach (Local Ollama or Cloud)

HexReview runs with `LLM_PROVIDER=auto` by default:
- **Zero-config local Ollama:** If [Ollama](https://ollama.com) is running at `http://localhost:11434`, HexReview automatically detects it and uses the best installed model via Ollama's native `POST /api/chat` streaming API (no API key needed, data never leaves your machine).
- **Suggested local models:**
  - 24–36 GB+ RAM: `ollama pull gemma4:26b` *(or `qwen3.8:27b`)*
  - 16 GB RAM: `ollama pull gemma4:12b` *(or `qwen3.5:9b`)*
- **Cloud providers or offline mode:** Copy `.env.example` to `.env` and set `LLM_PROVIDER`:

```env
LLM_PROVIDER=auto      # auto | none | ollama | openai | anthropic | gemini
LLM_API_KEY=           # sent via HTTP headers only (never URL query strings)
LLM_MODEL=             # e.g. gpt-4o-mini, claude-3-5-sonnet-latest, gemini-2.5-flash
LLM_THINK=auto         # auto | true | false (controls Ollama reasoning traces)
```

If no LLM is running (`LLM_PROVIDER=none` or unreachable), HexReview falls back transparently to its built-in **deterministic coaching engine** and shows a clear banner whenever a fallback happens.

---

## How the Engine Works & Honest Caveats

- **Pure-Python 4-player simulator:** Replays standard 4-player base games (19 hexes, 54 vertices, 72 edges, 9 ports, all dev cards, maritime & domestic trades, exact Longest Road DFS, Largest Army).
- **Public-information beliefs (no cheating):** Tracks each opponent's hand distribution strictly from publicly observable rolls, builds, trades, discards, and steals — never omniscient peeking.
- **Unbiased evaluation:** Uses Common Random Numbers (CRN) rollouts, race-time win-probability calibration, and robber-aware dice luck (`actual − expected` cards).
- **Known simulator limitation:** CRN rollouts model maritime/port trades rather than human-to-human table negotiation, so strong specialist ore/wheat setups can occasionally look slightly underrated relative to high-diversity spots. The AI coach is explicitly instructed to explain that trade-off candidly.
- **Protocol maintenance:** Colonist.io periodically updates its internal MessagePack WebSocket IDs/enums. If a capture stops decoding, open an issue using the **Colonist.io Protocol Change** template with a redacted snippet.

---

## Keyboard Shortcuts

Press **`?`** anywhere in the review UI to open the live shortcut sheet.

| Key | Action |
| :--- | :--- |
| `←` / `→` | Previous / next turn |
| `Shift` + `←` / `→` | Jump between **your** turns |
| `P` / `N` | Previous / next key moment |
| `Home` / `End` | First / final turn |
| `Space` | Play / pause timeline replay |
| `1` – `4` | Switch tabs (Turn Review · Social · Coach · Luck) |
| `C` | Jump to Ask Coach composer |
| `/` | Search Match Library |
| `I` | Toggle `V#` / `E#` / `H#` board IDs |
| `Esc` | Clear pins/previews or close dialogs |

---

## Distribution & Packaging

HexReview runs locally from source via `git clone` + `make install` + `make start`, which keeps setup reproducible and puts full source transparency in front of players and moderators.

- **Pre-built extension archive (for GitHub Releases):** Run `make package-extension` to create `dist/hexreview-extension-v0.3.0.zip`, which users can unzip and load unpacked in Chrome without building TypeScript.
- **Why not hosted / Chrome Web Store yet?** Keeping the tool local-first avoids running servers that store players' match logs, keeps LLM keys strictly on the user's machine, and ensures reviewers can audit the passive recorder directly.

---

## Architecture & For Developers

```text
[Colonist.io Tab] (zero in-game UI)
   │  Read-only MAIN-world WS observer + DOM chat/log listener
   ▼
[Chrome Extension — MV3] (extension/)
   │  Post-game locked; auto-syncs completed matches to localhost
   ▼  POST /api/matches/import (20 MB cap)
[FastAPI Backend] (backend/catan_review/)
   ├── colonist_adapter.py  Raw WS/DOM capture -> MatchTrace v1
   ├── board.py / engine.py 4P rules simulator & Longest Road DFS
   ├── beliefs.py           Public-info hand belief tracker
   ├── evaluator.py         Unbiased CRN rollouts & placement grader
   ├── social.py            4P trade equity, missed deals, robber audit
   ├── coach.py             Streaming LLM coach + deterministic fallback
   └── storage.py           Local SQLite DB (data/catan_review.db)
   ▼
[React 19 + Vite 8 Web App] (web/)
```

### Common commands
```bash
make test               # version lockstep, pytest, extension tests/typecheck/build, web lint & build
make lint               # oxlint check on web/
make check-versions     # verify all 7 version declarations stay in lockstep
make build-extension    # rebuild extension/dist/
make package-extension  # zip extension/dist/ into dist/hexreview-extension-v<ver>.zip
make reset-db           # delete local SQLite database for a clean slate
make fresh-install      # wipe venv, node_modules, builds, and DB, then reinstall
```

Contributions are welcome — please read [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), and [CHANGELOG.md](CHANGELOG.md).

---

## Fair-Play Guarantee

- Renders **zero** overlays, counters, hints, or side panels on `colonist.io`.
- **Never** wraps or modifies `WebSocket.prototype.send`, delays/drops frames, clicks controls, or automates gameplay.
- Blocks syncing while a match is still marked `recording` in both the popup and background worker.
- Uses least-privilege `activeTab` permissions (no `"tabs"` browsing-history warning).

## Legal & Trademark Disclaimer

**HexReview** is an independent, unofficial open-source project released under the [MIT License](LICENSE). It is **not** affiliated with, endorsed by, sponsored by, or connected to **Colonist.io** or **Catan GmbH / Asmodee**. All third-party names and trademarks are the property of their respective owners and are used strictly for descriptive compatibility purposes.
