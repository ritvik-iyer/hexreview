# How the HexReview engine works

HexReview does not use a neural network or a Chess-style tree search. Instead, it uses a custom pure-Python 4-player Catan simulator paired with a public-information hand tracker, short Monte Carlo rollouts, and an analytical race-time estimator.

The main design constraint is speed on a regular laptop: a full 60–100 turn match needs to be graded—opening placements, every turn, every trade, every robber move, and dice luck—in a couple of seconds, locally, without peeking at cards a player couldn't have seen during the game.

All engine code lives in [`backend/catan_review/`](../backend/catan_review/).

## 1. Board and rules simulator

- **Board geometry ([`board.py`](../backend/catan_review/board.py)):** Represents the standard 19-hex, 54-vertex, 72-edge, 9-port board using pointy-top axial coordinates `(q, r)`. Vertex and edge IDs are assigned deterministically so board references (`H#`, `V#`, `E#`) stay stable across replays. Longest Road is computed by an exact edge-simple backtracking DFS that splits a player's road network whenever an opponent's settlement or city sits on a vertex.
- **Rules engine ([`engine.py`](../backend/catan_review/engine.py)):** Implements 4-player base Catan rules in `GameState`—19-card resource banks, the 25-card development deck (14 knights, 5 VP, 2 Road Building, 2 Year of Plenty, 2 Monopoly), piece limits (15 roads, 5 settlements, 4 cities), maritime and port trade rates (4:1, 3:1, 2:1), Largest Army (3+ knights), and Longest Road (5+ roads, incumbent keeps ties). `GameState.clone()` shallow-copies state dicts and sets so rollouts can branch cheaply.

## 2. Public-information hand beliefs

During a real game you see every roll, build, bank trade, domestic trade, discard, and your own steals—you do *not* see which card moved when two opponents rob each other. Grading your moves with omniscient knowledge of hidden hands would penalize you for information you didn't have.

[`PublicBeliefTracker`](../backend/catan_review/beliefs.py) tracks opponent hands strictly from publicly observable events:

- It maintains up to **64 probability-weighted worlds** (`MAX_VARIANTS = 64`), where each world is a full assignment of all four players' hands.
- When two opponents have an unobserved steal, every world branches over each resource type the victim holds, weighted by `count / total_cards` (the exact uniform draw probability). Identical resulting hand configurations are merged by summing their weights, and the tracker keeps the top 64 worlds renormalized to sum to 1.
- Whenever a player spends cards (builds, buys a dev card, trades, discards) or plays Monopoly, any world inconsistent with that action is dropped and the remaining weights are renormalized (Bayes' rule). If a noisy capture produces an inconsistency, the tracker clamps counts instead of crashing.
- Your own hand (the POV seat) is always pinned to your exact hand.

## 3. Win probability: short rollouts + analytical finish

Running thousands of full-game rollouts at every turn would be far too slow in Python. HexReview combines a fast analytical finish with short fixed-horizon rollouts ([`evaluator.py`](../backend/catan_review/evaluator.py)):

### Analytical turns-to-win (`expected_turns_to_win` and `analytical_win_probs`)

Given any board state, the engine estimates how many player-turns `T_i` each player needs to reach 10 VP:

1. **Effective VP:** Public VP plus known VP dev cards plus `unknown_dev_cards * remaining_vp_probability`, where `remaining_vp_probability` is the number of VP cards left divided by all unrevealed dev cards (in the deck and in players' hands).
2. **7-out discard risk:** If a player holds more than 7 cards and is `k` seats away from their next turn, their effective hand is discounted using the exact 2d6 chance of rolling at least one 7 in `k` rolls: `1 - (30/36)^k`.
3. **Production rates:** Exact 2d6 expected cards per roll (`pips / 36`, doubled for cities), blending 85% robber-blocked production with 15% unblocked production so being robbed hurts a player's pace without making it look infinite.
4. **Fastest path per VP:** Estimates expected rolls needed per VP across every legal path—upgrading a city, building a settlement (or road + settlement if no road-connected spot is open), buying dev cards, claiming Longest Road (if within 4 roads), and claiming Largest Army (if within 3 knights)—converting surplus production through the player's actual maritime/port rates and respecting single-resource bottlenecks.
5. **Weibull competing risks:** Turns the four expected finish times `T_i` into win probabilities that sum to 1:

   ```text
   P(player i wins) = T_i^(-beta) / sum_j(T_j^(-beta)),   with beta = 3.0
   ```

   This is the exact first-to-finish probability for independent Weibull race times sharing shape parameter `beta` (where `beta = 3.0` corresponds to a coefficient of variation around `0.36`).

### Short rollouts with Common Random Numbers (`evaluate_win_probs`)

For main-phase positions, the engine runs short fixed-horizon simulations (6–16 rollouts of 24–28 turns, depending on the analysis step):

- Each rollout draws one consistent opponent-hand world from `PublicBeliefTracker`.
- Turns play forward with a deterministic heuristic policy: opportunistic dev cards (knights when robbed or contesting army, Road Building, Year of Plenty, Monopoly), 2d6 rolls, smart discards protecting the nearest build, greedy robber targeting on the biggest threat's highest-pip hex, and up to 3 build or bank-trade actions per turn (cities → settlements → dev cards → roads → exact bank trades that immediately unlock a build).
- If someone hits 10 VP within the horizon, they score `1.0`; otherwise the rollout terminates into `analytical_win_probs`.

**Why so few rollouts still give useful comparisons (CRN):** Whenever the engine compares candidate choices at the same turn—opening spots, alternative builds, before vs. after a trade, or robber targets—every candidate is simulated with the **same RNG seed** (Common Random Numbers). Because each candidate faces the same sampled hands and future dice rolls, most of the Monte Carlo variance cancels out when taking the difference `P(alternative) - P(actual)`.

## 4. How each review metric is computed

| Feature | How it uses the engine |
| :--- | :--- |
| **Opening placements** ([`evaluator.py`](../backend/catan_review/evaluator.py)) | Pre-ranks all legal vertices using roll yield, unique-number hit rate, share of board-wide resource scarcity, round-2 missing-resource coverage, resource diversity, and port liquidity. Takes the top 4 plus your actual pick, pairs each with its best expansion road edge (1- and 2-hop open spot scoring), completes the remaining snake draft deterministically, and runs **8 CRN rollouts of 28 turns**. Maps `actual - best` win-probability delta to `A+` through `F`. |
| **Turn alternatives** ([`evaluator.py`](../backend/catan_review/evaluator.py)) | Snapshots your state right after the dice roll (before builds), enumerates up to 2 top legal settlements, 2 cities, buying a dev card, 2 roads, and holding cards, and compares each to what you played via **6 CRN rollouts of 24 turns**. |
| **Trade equity** ([`social.py`](../backend/catan_review/social.py)) | Snapshots state and beliefs immediately before an executed trade and runs **16 CRN rollouts of 28 turns** with and without the trade to measure all four players' win-probability deltas, then tags deals (`leader_feeding`, `smart_underdog`, `brilliant_leverage`, `good`, `fair`, `overpay`). |
| **Missed trades** ([`social.py`](../backend/catan_review/social.py)) | Checks turns where you banked 4:1 or ended with 6+ cards without building. Looks for non-leader opponents with at least 70% posterior probability of holding a card you needed for a build, and flags a 1:1 trade if **10 CRN rollouts of 28 turns** show at least `+1.5%` for you and `+0.5%` for them. |
| **Robber audit** ([`social.py`](../backend/catan_review/social.py)) | Scores the top 6 legal robber targets plus your actual choice via **8 CRN rollouts of 24 turns** (averaging random steals over the sampled victim hand). Flags a "revenge rob" if the victim robbed you within the last 12 turns while another legally robbable opponent had at least 8 percentage points higher win probability. |
| **Dice luck** ([`evaluator.py`](../backend/catan_review/evaluator.py)) | Tracks actual vs. expected 2d6 counts and `actual - expected` resource cards per player, skipping the hex currently blocked by the robber so expected luck has zero mean. |
| **Accuracy scores** ([`analyzer.py`](../backend/catan_review/analyzer.py), [`social.py`](../backend/catan_review/social.py)) | Solo and Social scores use `100 * exp(-7.5 * mean_loss)` where `mean_loss` is average win-probability equity lost per decision (with up to a `+5` social bonus for positive-equity trades). Overall grade blends Solo and Social 50/50 when social events occurred. |

## 5. Where the LLM coach fits in

The LLM never simulates the board or calculates probabilities on its own. For any turn you ask about, [`coach.py`](../backend/catan_review/coach.py) assembles a structured text summary from the engine—board layout, hex pips, open spots, player hands/beliefs, turn events, engine alternatives, and trade/robber deltas—and passes that context to Ollama or your configured cloud model. Without an LLM, the coach responds directly from the engine's notes and numbers.

## 6. Known limitations

- **No player-to-player trading in rollouts:** Simulated players only trade with the bank and ports. Setups that depend heavily on table negotiation (for example, strong ore/wheat/sheep without a port) can look slightly worse in rollouts than self-sufficient 4- or 5-resource setups.
- **Small rollout budget:** 6–16 rollouts keep full-game analysis fast on a laptop, and CRN cancels much of the noise, but differences smaller than roughly 1–2% win probability should be treated as ties.
- **Greedy rollout policy, no tree search:** Rollout players follow a fixed heuristic rather than MCTS or a learned policy, and they don't model multi-turn table politics (such as coordinated embargoes against a leader).
- **Approximations in beliefs and race times:** Capping beliefs at 64 worlds trims rare steal combinations in long games, and the Weibull shape (`beta = 3.0`) is a single fixed constant across early and late game states.
- **4-player base Catan only:** 5–6 player games and expansions (Seafarers, Cities & Knights) aren't modeled.

## References & background reading

These are the main references and ideas behind the implementation (and useful starting points if you want to improve the evaluator):

- **Hex grid geometry:** Amit Patel, [*Hexagonal Grids*](https://www.redblobgames.com/grids/hexagons/) (Red Blob Games) — the pointy-top axial `(q, r)` to 2D pixel coordinate formulas used in `board.py`.
- **Game rules:** [*CATAN Base Game Rules (5th Edition)*](https://www.catan.com/sites/default/files/2021-06/catan_base_rules_2020_200707.pdf) — the 4-player base ruleset modeled in `engine.py`.
- **Common Random Numbers (CRN):** Art Owen, [*Monte Carlo Theory, Methods and Examples*, Chapter 8: Variance Reduction](https://artowen.su.domains/mc/Ch-var-basic.pdf) (and [Wikipedia: Variance reduction](https://en.wikipedia.org/wiki/Variance_reduction)) — the shared-seed variance-reduction method used for move, placement, trade, and robber comparisons.
- **Competing-risks race-time model:** [Survival analysis / competing risks](https://en.wikipedia.org/wiki/Survival_analysis) — the Weibull first-to-finish probability form used in `analytical_win_probs`.
- **Imperfect-information sampling:** Peter I. Cowling, Edward J. Powley & Daniel Whitehouse (2012), [*Information Set Monte Carlo Tree Search*](https://eprints.whiterose.ac.uk/id/eprint/75048/1/CowlingPowleyWhitehouse2012.pdf) — background on determinization (sampling consistent hidden-information worlds instead of peeking at hidden state).
- **Related Catan AI work:** István Szita, Guillaume Chaslot & Pieter Spronck (2009), [*Monte-Carlo Tree Search in Settlers of Catan*](https://spronck.net/pubs/ACG12Szita.pdf), and [Catanatron](https://github.com/bcollazo/catanatron) (an open-source Catan simulator and bot benchmark) — good references if you want to compare approaches or experiment with a stronger search/policy backend.
