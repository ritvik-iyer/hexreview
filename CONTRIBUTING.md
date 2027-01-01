# Contributing to HexReview

Thank you for helping improve **HexReview**! Every contribution is welcome — whether it is fixing a WebSocket mapping when Colonist.io updates its protocol, tightening the 4-player evaluation math, or polishing the review UI.

## Strict Fair-Play Policy

HexReview is **strictly a post-game review tool**. We will immediately close any pull request that:
- Adds live overlays, HUD hints, counters, or recommendations onto `colonist.io` during gameplay.
- Wraps or modifies `WebSocket.prototype.send`, delays/drops frames, clicks UI elements, or automates gameplay.
- Surfaces hidden opponent information (cards, dev cards, unrevealed state) during an active match.
- Bypasses the post-game lock in the extension popup or background service worker.

## Local Development Setup

Prerequisites: **Python 3.11+**, **Node.js 22.6+**, and **Google Chrome** (for testing the extension).

```bash
git clone https://github.com/ritvik-iyer/colonist-review.git
cd colonist-review
make install   # sets up backend/.venv, web/, extension/, and builds extension/dist/
make start     # runs FastAPI (:8000) and Vite (:5173) together
```

To explore the UI without playing a match, click **Load Sample Match** on the welcome screen (loads the synthetic `fixtures/sample_4p_match.json` game).

## Before Opening a Pull Request

Run the full check suite:

```bash
make test
```

That verifies:
1. **Lockstep versions** (`python3 scripts/check_versions.py`)
2. **Backend tests** (`pytest -v backend/tests/`)
3. **Extension tests, typecheck & build** (`npm --prefix extension test && run typecheck && run build`)
4. **Web lint & build** (`npm --prefix web run lint && run build`)

Please keep `web` lint at **0 errors and 0 warnings**, and if your PR bumps the release version, update all 7 files checked by `scripts/check_versions.py` together and add a matching section to `CHANGELOG.md`.

## Reporting Colonist.io Protocol Changes & Privacy

When reporting a bug or WebSocket schema change:
- **Never attach unredacted match logs** containing real opponent usernames, private chat messages, or personal account info.
- Replace player names with synthetic placeholders (e.g. `Alex`, `Maya`, `Sam`, `Jordan`) and trim captures to the minimal frames needed to reproduce the issue.
- Use the **Colonist.io Protocol Change** issue template when frame IDs or enum values shift.

## License

By contributing, you agree that your contributions will be licensed under the repository's [MIT License](LICENSE).
