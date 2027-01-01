# HexReview

**Review your Catan games from Colonist.io after they end: see where you won or lost it, turn by turn.**

After a loss it's hard to tell whether it was the dice or your decisions. HexReview records your 4-player games with a small Chrome extension, then lets you step back through them once the game is over: how strong your opening placements and setup roads were, where your win probability moved, which trades helped someone else more than you, and how lucky your rolls actually were. You can also ask a coach about any turn ("should I have built the city instead of the road here?").

Everything runs locally, and the LLM coach is optional.

![Turn review with the board, engine alternatives, and win probability chart](docs/screenshots/hero_board_review.png)

## Getting started

You'll need Python 3.11+, Node 22.6+, a C++20 compiler (Xcode Command Line Tools on macOS, or `g++` on Linux), and Chrome.

```bash
git clone https://github.com/ritvik-iyer/hexreview.git
cd hexreview
make install
make start
```

Open http://localhost:5173. The library starts empty, so click **Load Sample Match** to look around before recording anything.

To record your own games:

1. Go to `chrome://extensions`, turn on Developer mode, click **Load unpacked**, and pick `extension/dist/`.
2. Play a 4-player game on Colonist.io as normal.
3. When it ends, the game syncs to HexReview automatically.

## The coach (optional)

No LLM is required. Without one, the coach answers from the engine's own analysis, which is accurate but a bit dry. With [Ollama](https://ollama.com) running, HexReview picks it up automatically. `gemma4:26b` works well if you have around 24 GB of RAM or more; `gemma4:12b` is fine with 16 GB.

```bash
ollama pull gemma4:26b
```

To use OpenAI, Anthropic, or Gemini instead, copy `.env.example` to `.env` and set `LLM_PROVIDER`, `LLM_API_KEY`, and `LLM_MODEL`. Your key stays on your machine and is only sent to the provider you choose.

![Coach answering a question about a turn, with board references highlighted](docs/screenshots/coach_and_tooltip.png)

## How the engine works

HexReview uses a native multi-threaded C++20 simulator built on the MIT-licensed [`catan-analysis-engine`](https://github.com/Qasdfyk/catan-analysis-engine) and its population of 79 MAP-Elites 4-player trading bots (trained over 7.4 million games). For each match, it tracks opponent hands strictly from public information, runs full-game playouts with Successive Halving and fresh 600-game confirmation rounds, and reports paired standard errors so statistically tied moves aren't flagged as mistakes.

See [docs/engine.md](docs/engine.md) for the full breakdown, methods, limitations, and references.

## Things to know

- **Only 4-player base Catan** is supported for now.
- **Table talk is separate from playouts.** The bots simulate player-to-player trading and robber embargoes, not chat negotiations or human grudges; the optional LLM coach reviews chat context separately.
- **Colonist.io changes its internals from time to time.** If recordings stop working after an update, open an issue with the protocol change template.
- Press `?` in the app to see keyboard shortcuts.

## Fair play

The extension only reads the game. It doesn't add anything to the Colonist.io page, never sends anything to the game, and won't sync a game until it's over. Live hints and overlays are out of scope, and PRs that add them won't be merged.

## Contributing

Bug reports and PRs are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers how the pieces fit together and how to run the tests, and [CHANGELOG.md](CHANGELOG.md) lists what changed in each version.

---

HexReview is an unofficial fan project. It isn't affiliated with or endorsed by Colonist.io, Catan GmbH, or Asmodee. MIT licensed (see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
