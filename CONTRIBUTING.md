# Contributing

Thanks for taking a look. The most useful contributions right now are fixes for when Colonist.io changes its protocol, better evaluation math, and UI polish, but anything that makes post-game review more useful is welcome.

## One hard rule

HexReview is a post-game tool. Anything that helps someone while a game is in progress won't be merged. That means no overlays or hints on colonist.io, nothing that sends messages or clicks things in the game, nothing that shows hidden information (like opponents' cards) mid-game, and no workarounds for the extension's "game still in progress" lock.

## Setup

You'll need Python 3.11+, Node 22.6+, a C++20 compiler (Xcode Command Line Tools on macOS or `g++` on Linux), and Chrome.

```bash
git clone https://github.com/ritvik-iyer/hexreview.git
cd hexreview
make install   # backend venv, compiles native C++20 engine, web + extension deps & build
make start     # backend on :8000, web app on :5173
```

**Load Sample Match** on the welcome screen gives you a fake game (`fixtures/sample_4p_match.json`) to work with.

## How it fits together

```text
Colonist.io tab
  → extension/         records the game (read-only), syncs it when the game ends
  → backend/catan_review/
       colonist_adapter.py   raw capture → MatchTrace
       board.py, engine.py   4-player rules simulator
       beliefs.py            what each player could know about the others' hands
       cae_bridge.cpp        multi-threaded C++20 bridge to vendored catan-analysis-engine
       cae_adapter.py        verified 19/54/72 topology map & ctypes bindings
       evaluator.py          opening draft, win probability, dice luck
       social.py             paired-playout trades, robber targeting, missed deals
       coach.py              LLM coach, with an engine-only fallback
       storage.py            SQLite (data/catan_review.db)
  → web/               React + Vite review app
```

The Python package and database are still named `catan_review` from before the rename. That's on purpose, so existing installs keep working. For details on how the simulator, belief tracking, and playouts work, see [docs/engine.md](docs/engine.md).

## Before you open a PR

Run `make test`. It checks that the version numbers agree, runs the backend tests, runs the extension tests, typecheck and build, and lints and builds the web app. Web lint should stay at zero warnings.

Other handy targets: `make build-engine` (recompile the C++20 engine), `make lint`, `make reset-db` (deletes your local database), `make fresh-install`, and `make package-extension` (zips the extension for a release).

If you're cutting a release, bump the version in all 7 places `scripts/check_versions.py` looks at and add an entry to `CHANGELOG.md`.

## Sharing game logs

Please don't post raw recordings in issues. They include other players' usernames and chat. Swap names for placeholders (Alex, Maya, Sam, Jordan works) and cut it down to the frames that show the problem.

## License

Contributions are released under the [MIT License](LICENSE), same as the rest of the project.
