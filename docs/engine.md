# How the HexReview engine works

HexReview grades 4-player Catan games by simulating them to completion with a native C++20 engine built on the MIT-licensed [`catan-analysis-engine`](https://github.com/Qasdfyk/catan-analysis-engine) (pinned at `fb916e42`).

Instead of estimating win probability with hand-tuned heuristics or a short lookahead, every opening pick, turn, alternative move, trade, and robber placement is evaluated by playing out hundreds to thousands of complete 4-player games to 10 VP across a diverse population of trading bots—strictly from the information you actually had at the time.

All engine integration code lives in [`backend/catan_review/`](../backend/catan_review/), and the vendored C++20 core lives in [`backend/third_party/catan_analysis_engine/`](../backend/third_party/catan_analysis_engine/).

## 1. Native C++20 simulator and MAP-Elites bot population

- **Compiled bridge ([`cae_bridge.cpp`](../backend/catan_review/cae_bridge.cpp), [`build_engine.py`](../backend/scripts/build_engine.py)):** `make install` compiles the C++20 simulator and a thin multi-threaded `extern "C"` bridge into `backend/catan_review/_cae_engine.{so,dylib,dll}` with `-O3 -DNDEBUG`, native CPU instructions (`-march=native` / `-mcpu=native` for hardware `POPCNT`/`BMI`/`NEON`), and Link-Time Optimization (`-flto`). No CMake is required—just a C++20 compiler like Apple Clang or GCC. Calls go through Python `ctypes`, which releases the GIL so all CPU cores run playouts in parallel while streaming live progress back to the UI.
- **Exact topology mapping ([`cae_adapter.py`](../backend/catan_review/cae_adapter.py)):** HexReview's pointy-top axial board (`19` hexes, `54` vertices, `72` edges, `9` ports) is mapped to the C++ topology by an exact verified graph isomorphism—hex axial `(q, r)` match, adjacent-hex sets, and iterative coastal neighborhood propagation—asserted on all 19/54/72 elements with zero floating-point ambiguity.
- **79 MAP-Elites trading bots (`data/elites.json`):** Rather than playing every opponent with one rigid script, each playout assigns seats randomly from 79 MAP-Elites bots trained across 7.4 million 4-player games. The pool covers distinct Catan styles (ore-wheat-sheep, road builders, port specialists, aggressive vs. conservative traders, robber embargoes against leaders) so opening picks and mid-game lines are tested against realistic 4-player table dynamics, including domestic player-to-player trades.

## 2. Public-information hand beliefs and determinization

During a real game you see every roll, build, bank trade, domestic trade, discard, and your own steals—you do *not* see which card moved when two opponents rob each other, or which unplayed development cards opponents hold. Grading your moves with omniscient knowledge would penalize you for information you couldn't have had.

- [`PublicBeliefTracker`](../backend/catan_review/beliefs.py) tracks up to **64 probability-weighted worlds** strictly from publicly observable events, branching on opponent-to-opponent steals and pruning impossible worlds via Bayes' rule whenever cards are spent, traded, discarded, or monopolized.
- [`build_cae_state_and_known`](../backend/catan_review/cae_adapter.py) passes the strict per-resource lower bound (`known[seat][r]`) and exact development-deck accounting (`25 - played - held`) into C++.
- Before every single playout, `cae::determinize()` deals each opponent's unknown resource cards and unplayed development cards randomly from the remaining unseen pool (enforcing the 19-card bank cap and never fabricating impossible VP totals). Your own hand is always exact.

## 3. Successive Halving, unbiased confirmation, and paired standard errors

Comparing 54 opening intersections or a dozen mid-game moves with fixed small rollout counts creates two classic errors: noisy false blunders and **Winner's Curse** (whichever candidate got lucky in the screening sample looks artificially better than the move you played).

HexReview uses two-stage **Successive Halving + fresh confirmation** with **Common Random Numbers (CRN)**:

1. **Screening (Successive Halving):** Every legal candidate starts with an initial batch of playouts on shared RNG streams (same dice, same opponent draws, same bot lineups). After each round, the bottom half is dropped and playouts per surviving candidate double, until the top finalists remain. The move you actually played is never dropped.
2. **Fresh confirmation round:** All surviving finalists and the move you played receive a fresh, independent batch of **600 paired playouts** (different seed stream from screening) so the winning candidate's win rate is unbiased.
3. **Paired standard error & noise gating:** Because candidate $A$ and played move $B$ are played on the exact same 600 seeds ($x_i, y_i \in \{0, 1\}$), the engine computes the exact paired standard error:

   ```text
   SE_paired = stddev(x_i - y_i) / sqrt(N)
   ```

   If the win-probability gap `best - played` is smaller than `1.96 * SE_paired`, the move is flagged **`within_noise`** (statistically tied) and is never penalized as a mistake or blunder.

## 4. How each review stage works

A full match runs roughly 150,000–250,000 complete 4-player playouts across four stages, reporting live progress (`0%` → `100%`) over SSE:

| Stage | How it runs |
| :--- | :--- |
| **Opening draft** ([`evaluator.py`](../backend/catan_review/evaluator.py), `cae_review_opening`) | Runs Successive Halving (`first=32`, `finalists=4`, `confirm=600`) across all legal intersections for all 8 snake-draft picks—no heuristic pre-filtering. For your played spot, confirmation uses your exact `(settlement, road)` pair so the Turn 0–7 win-probability chart and the Opening Placement card agree identically (anchored to 25% pre-draft). Separately runs `300` matched-seed paired playouts across the other legal setup road edges on your vertex to flag suboptimal road directions, and extracts the winning MAP-Elites road edge directly from the 600 confirmation playouts for each alternative spot. |
| **Win-probability timeline** ([`analyzer.py`](../backend/catan_review/analyzer.py), `cae_eval_timeline`) | Setup turns use the exact 4-player confirmation win shares from the opening draft (eliminating setup-phase spikes). Every main-phase turn runs **400 determinized full-game playouts** from end-of-turn state (`phase="roll_dice"`, next seat to act). |
| **Turn decisions & alternatives** ([`analyzer.py`](../backend/catan_review/analyzer.py), `cae_review_decisions`) | Reviews every non-forced POV decision (builds, dev cards, pre-roll knights, maritime trades, discards, and holding cards when legal actions existed) with Successive Halving (`first=32`, `finalists=3`, `confirm=600`). Runs CAE's **whole-turn settling** (`settle_turns`) so reordering builds within the same turn cancels out instead of flagging phantom errors, and attaches structured game-outcome explanations (`explain()`, e.g., VP source shifts and rival win-rate changes). |
| **Trades, robber & missed deals** ([`social.py`](../backend/catan_review/social.py), `cae_eval_paired_states`) | Evaluates every executed domestic trade (`400` paired playouts pre- vs. post-trade in `main_phase`, no double dice roll), every legal non-redundant `(hex, victim)` robber placement (`250` paired playouts applying exact random-card steals per determinized world), and missed 1:1 trades on 4:1 bank trades or high-card passes (`400` paired playouts against the factual baseline). Flags leader-feeding trades, smart underdog deals, revenge robs, and embargoes. |
| **Dice luck** ([`evaluator.py`](../backend/catan_review/evaluator.py)) | Tracks actual vs. expected 2d6 counts and `actual - expected` resource cards per player, skipping the hex currently blocked by the robber so expected luck has zero mean. |
| **Accuracy scores** ([`analyzer.py`](../backend/catan_review/analyzer.py), [`social.py`](../backend/catan_review/social.py)) | Solo and Social scores use `100 * exp(-7.5 * mean_loss)` over non-noise losses (ignoring statistically tied `within_noise` plays). Overall grade blends Solo and Social 50/50 when social events occurred. |

## 5. Where the LLM coach fits in

The LLM never simulates the board or invents probabilities. For any turn you ask about, [`coach.py`](../backend/catan_review/coach.py) assembles a structured summary from the engine—board layout, hex pips, resource scarcity, opening picks with paired SE and road checks, player hands/beliefs, turn alternatives with engine explanations, and trade/robber deltas—and passes it to Ollama or your configured cloud model. Without an LLM, the coach answers directly from the engine's notes and numbers.

## 6. Known limitations

- **Table talk and human psychology aren't in playouts:** While the 79 MAP-Elites bots simulate domestic trading and robber embargoes, they don't negotiate non-block promises, read chat, or model human grudges. Table-talk chat analysis is handled separately by the optional LLM coach.
- **4-player base Catan only:** 5–6 player games and expansions (Seafarers, Cities & Knights) aren't modeled.
- **C++20 compiler required:** Because all playouts run in the compiled native engine, `make install` requires a C++20 compiler (`xcode-select --install` on macOS or `g++`/`clang++` on Linux). Deep mode runs ~150k–250k full games per match in roughly 4–8 seconds on Apple Silicon (10–16 cores) or 15–25 seconds on a 4-core CPU, with a live progress bar throughout.

## References & credits

- **Core simulation & MAP-Elites bots:** [`Qasdfyk/catan-analysis-engine`](https://github.com/Qasdfyk/catan-analysis-engine) (MIT License; vendored at commit `fb916e42`, see [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)) — the C++20 Catan simulator, 79 MAP-Elites bots (`elites.json`), public-info determinization, Successive Halving (`golden.cpp`), whole-turn settling (`review.cpp`), and grounded move explanations.
- **JSON parsing in C++:** [`nlohmann/json`](https://github.com/nlohmann/json) v3.12.0 (MIT License).
- **Hex grid geometry:** Amit Patel, [*Hexagonal Grids*](https://www.redblobgames.com/grids/hexagons/) (Red Blob Games) — pointy-top axial `(q, r)` to 2D pixel formulas in `board.py`.
- **Game rules:** [*CATAN Base Game Rules (5th Edition)*](https://www.catan.com/sites/default/files/2021-06/catan_base_rules_2020_200707.pdf).
- **Successive Halving & variance reduction:** Zohar Karnin, Tomer Koren & Oren Somekh (2013), *Almost Optimal Exploration in Multi-Armed Bandits*; Art Owen, [*Monte Carlo Theory, Methods and Examples*, Chapter 8](https://artowen.su.domains/mc/Ch-var-basic.pdf) (Common Random Numbers).
- **Quality-Diversity / MAP-Elites:** Jean-Baptiste Mouret & Jeff Clune (2015), [*Illuminating search spaces by mapping elites*](https://arxiv.org/abs/1504.04909).
- **Imperfect-information sampling:** Peter I. Cowling, Edward J. Powley & Daniel Whitehouse (2012), [*Information Set Monte Carlo Tree Search*](https://eprints.whiterose.ac.uk/id/eprint/75048/1/CowlingPowleyWhitehouse2012.pdf).
