// Thin multi-threaded C-ABI bridge around MIT catan-analysis-engine for HexReview.
// Releases Python's GIL via ctypes and invokes progress callbacks strictly on the
// calling thread so Python/GIL safety is guaranteed across macOS and Linux.

#include "catan/belief.hpp"
#include "catan/bits.hpp"
#include "catan/elites.hpp"
#include "catan/game.hpp"
#include "catan/golden.hpp"
#include "catan/mcts.hpp"
#include "catan/record.hpp"
#include "catan/review.hpp"
#include "catan/rng.hpp"
#include "catan/setup_review.hpp"
#include "catan/topology.hpp"
#include "catan/winrate.hpp"
#include "catan/zoo.hpp"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <mutex>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace {

using json = nlohmann::json;
using ProgressCb = void (*)(const char* stage, int done, int total, void* user_data);

std::mutex g_pool_mu;
std::vector<cae::ZooBot> g_elites;

constexpr std::size_t at(int i) noexcept { return static_cast<std::size_t>(i); }

constexpr std::uint64_t mix64(std::uint64_t a, std::uint64_t b) noexcept {
  return a * 0x9e3779b97f4a7c15ULL + b + 0x632be59bd9b4e019ULL;
}

void shuffle_undrawn(cae::Game& game, cae::Rng& rng) noexcept {
  for (int i = game.dev_deck_size - 1; i > game.dev_deck_next; --i) {
    const int j = game.dev_deck_next + rng.below(i - game.dev_deck_next + 1);
    std::swap(game.dev_deck[at(i)], game.dev_deck[at(j)]);
  }
}

int calc_chunks(int n_items, int item_playouts, int num_threads, int min_chunk_playouts = 16) noexcept {
  if (n_items <= 0 || num_threads <= 1) return 1;
  const int target_jobs = num_threads * 3;
  if (n_items >= target_jobs) return 1;
  const int needed = (target_jobs + n_items - 1) / n_items;
  const int max_by_playouts = std::max(1, item_playouts / std::max(1, min_chunk_playouts));
  return std::max(1, std::min(needed, max_by_playouts));
}

char* dup_cstr(const std::string& s) {
  char* out = static_cast<char*>(std::malloc(s.size() + 1));
  if (out) std::memcpy(out, s.c_str(), s.size() + 1);
  return out;
}

int resolve_threads(int requested) {
  if (requested > 0) return requested;
  const unsigned hw = std::thread::hardware_concurrency();
  return hw > 0 ? static_cast<int>(hw) : 4;
}

std::vector<cae::ZooBot> get_elites_copy() {
  std::lock_guard<std::mutex> lock(g_pool_mu);
  return g_elites;
}

// Execute `count` independent jobs across `num_threads` workers while firing `cb`
// strictly on the calling thread (Python/GIL-safe). When `cb == nullptr`, the
// calling thread participates directly as a worker with zero polling/sleep latency.
template <typename Fn>
void run_parallel_jobs(int count, int num_threads, const char* stage, ProgressCb cb, void* ctx, Fn&& fn) {
  if (count <= 0) {
    if (cb) cb(stage, 0, 0, ctx);
    return;
  }
  const int workers = std::max(1, std::min(num_threads, count));
  std::atomic<int> next_job{0};

  if (workers == 1) {
    for (int i = 0; i < count; ++i) {
      fn(i);
      if (cb) cb(stage, i + 1, count, ctx);
    }
    return;
  }

  if (!cb) {
    std::vector<std::thread> pool;
    pool.reserve(static_cast<std::size_t>(workers - 1));
    auto worker_loop = [&]() {
      while (true) {
        const int idx = next_job.fetch_add(1, std::memory_order_relaxed);
        if (idx >= count) break;
        fn(idx);
      }
    };
    for (int t = 1; t < workers; ++t) {
      pool.emplace_back(worker_loop);
    }
    worker_loop();
    for (auto& th : pool) th.join();
    return;
  }

  std::atomic<int> completed{0};
  std::mutex done_mu;
  std::condition_variable done_cv;

  std::vector<std::thread> pool;
  pool.reserve(static_cast<std::size_t>(workers));
  for (int t = 0; t < workers; ++t) {
    pool.emplace_back([&]() {
      while (true) {
        const int idx = next_job.fetch_add(1, std::memory_order_relaxed);
        if (idx >= count) break;
        fn(idx);
        if (completed.fetch_add(1, std::memory_order_release) + 1 >= count) {
          std::lock_guard<std::mutex> lk(done_mu);
          done_cv.notify_one();
        }
      }
    });
  }

  int last_reported = -1;
  while (true) {
    const int done = completed.load(std::memory_order_acquire);
    if (done != last_reported) {
      cb(stage, done, count, ctx);
      last_reported = done;
    }
    if (done >= count) break;
    std::unique_lock<std::mutex> lk(done_mu);
    done_cv.wait_for(lk, std::chrono::milliseconds(25), [&]() {
      return completed.load(std::memory_order_acquire) >= count;
    });
  }
  for (auto& th : pool) th.join();
  if (last_reported < count) cb(stage, count, count, ctx);
}

std::array<cae::Cards, cae::kMaxPlayers> parse_known(const json& j) {
  std::array<cae::Cards, cae::kMaxPlayers> known{};
  if (!j.is_array()) return known;
  for (int s = 0; s < std::min<int>(cae::kMaxPlayers, static_cast<int>(j.size())); ++s) {
    const json& row = j[at(s)];
    if (!row.is_array()) continue;
    for (int r = 0; r < std::min<int>(cae::kResourceCount, static_cast<int>(row.size())); ++r) {
      known[at(s)][at(r)] = std::max(0, row[at(r)].get<int>());
    }
  }
  return known;
}

double paired_se(const std::vector<std::uint8_t>& x, const std::vector<std::uint8_t>& y) noexcept {
  const std::size_t n = std::min(x.size(), y.size());
  if (n < 2) return 0.0;
  double sum = 0.0;
  double sq = 0.0;
  for (std::size_t i = 0; i < n; ++i) {
    const double d = static_cast<double>(x[i]) - static_cast<double>(y[i]);
    sum += d;
    sq += d * d;
  }
  const double cnt = static_cast<double>(n);
  const double mean = sum / cnt;
  const double var = (sq - cnt * mean * mean) / (cnt - 1.0);
  return std::sqrt(std::max(0.0, var) / cnt);
}

json win_probs_json(const cae::WinCounts& wc, int n_players) {
  json arr = json::array();
  const int finished = wc.playouts - wc.unfinished;
  if (finished <= 0) {
    for (int s = 0; s < n_players; ++s) arr.push_back(1.0 / static_cast<double>(n_players));
    return arr;
  }
  for (int s = 0; s < n_players; ++s) {
    arr.push_back(static_cast<double>(wc.wins[at(s)]) / static_cast<double>(finished));
  }
  return arr;
}

std::array<cae::Cards, cae::kMaxPlayers> clamp_known(
    const cae::Game& truth, int observer, const std::array<cae::Cards, cae::kMaxPlayers>& raw) noexcept {
  std::array<cae::Cards, cae::kMaxPlayers> out{};
  for (int p = 0; p < truth.player_count; ++p) {
    if (p == observer) {
      out[at(p)] = truth.players[at(p)].resources;
      continue;
    }
    const auto& real = truth.players[at(p)].resources;
    for (int r = 0; r < cae::kResourceCount; ++r) {
      out[at(p)][at(r)] = std::max(0, std::min(raw[at(p)][at(r)], real[at(r)]));
    }
  }
  return out;
}

// Run `count` determinized playouts from `truth` (observer_seat public-info view) using MAP-Elites pool.
// If `first_action` is provided, applies it as `action_seat` right after determinize() using the playout rng
// (e.g. exact random-card steal from a specific victim on every determinized world).
cae::WinCounts play_determinized_chances(const cae::Game& truth, int observer_seat, int track_seat,
                                         const std::array<cae::Cards, cae::kMaxPlayers>& known, int first, int count,
                                         std::uint64_t seed, std::span<const cae::ZooBot> pool,
                                         std::vector<std::uint8_t>* track_won_out = nullptr,
                                         const std::optional<cae::Action>& first_action = std::nullopt,
                                         int action_seat = -1) {
  cae::WinCounts wc;
  if (track_won_out) track_won_out->reserve(static_cast<std::size_t>(count));
  if (truth.game_over) {
    wc.playouts = count;
    if (truth.winner >= 0) wc.wins[at(truth.winner)] = count;
    if (track_won_out) track_won_out->assign(static_cast<std::size_t>(count), truth.winner == track_seat ? 1 : 0);
    return wc;
  }
  const auto safe_known = clamp_known(truth, observer_seat, known);
  const cae::ZooBot fallback = cae::hard_bot();
  for (int i = first; i < first + count; ++i) {
    cae::Rng rng(mix64(seed, static_cast<std::uint64_t>(i)));
    cae::ZooTable t;
    t.game = cae::determinize(truth, observer_seat, safe_known, rng);
    if (first_action) {
      const int act_s = action_seat >= 0 ? action_seat : t.game.current;
      (void)cae::apply_action(t.game, act_s, *first_action, rng);
    }
    t.memory.sync(t.game);
    for (int s = 0; s < t.game.player_count; ++s) {
      t.bots[at(s)] = pool.empty() ? fallback : pool[at(rng.below(static_cast<int>(pool.size())))];
    }
    const int winner = t.game.game_over ? t.game.winner : cae::play_out_zoo(t, rng).winner;
    ++wc.playouts;
    if (winner >= 0) {
      ++wc.wins[at(winner)];
    } else {
      ++wc.unfinished;
    }
    if (track_won_out) track_won_out->push_back(winner == track_seat ? 1 : 0);
  }
  return wc;
}

// Evaluate all legal road edges leaving `node` after `seat` places a settlement on `node`,
// using pure paired engine playouts (zero heuristics).
struct RoadEvalResult {
  int best_edge = -1;
  int played_edge = -1;
  double best_win_prob = 0.0;
  double played_win_prob = 0.0;
  double paired_loss = 0.0;
  double paired_err = 0.0;
  cae::WinCounts played_counts;
  cae::WinCounts best_counts;
};

RoadEvalResult eval_setup_roads_paired(const cae::Game& before, int seat, int node, int played_edge, int road_playouts,
                                       std::uint64_t seed, std::span<const cae::ZooBot> pool, int num_threads) {
  RoadEvalResult res;
  res.played_edge = played_edge;
  cae::Game after_settle = before;
  if (after_settle.build_settlement(seat, node) != cae::Error::kNone) {
    return res;
  }
  std::vector<int> legal_edges;
  cae::for_each_edge(after_settle.legal_roads(seat), [&](int e) { legal_edges.push_back(e); });
  if (legal_edges.empty()) return res;

  const int n_edges = static_cast<int>(legal_edges.size());
  std::vector<cae::WinCounts> counts(static_cast<std::size_t>(n_edges));
  std::vector<std::vector<std::uint8_t>> won_vecs(static_cast<std::size_t>(n_edges));
  const cae::ZooBot fallback = cae::hard_bot();

  const int chunks = calc_chunks(n_edges, road_playouts, num_threads, 16);
  const int total_jobs = n_edges * chunks;
  std::vector<cae::WinCounts> chunk_counts(static_cast<std::size_t>(total_jobs));
  std::vector<std::vector<std::uint8_t>> chunk_won(static_cast<std::size_t>(total_jobs));

  run_parallel_jobs(total_jobs, num_threads, nullptr, nullptr, nullptr, [&](int job_id) {
    const int e_idx = job_id / chunks;
    const int c_idx = job_id % chunks;
    const int start_i = (road_playouts * c_idx) / chunks;
    const int end_i = (road_playouts * (c_idx + 1)) / chunks;
    const int edge = legal_edges[at(e_idx)];

    cae::Game after_road = after_settle;
    (void)after_road.build_road(seat, edge);

    cae::WinCounts local_wc;
    std::vector<std::uint8_t> local_won;
    local_won.reserve(static_cast<std::size_t>(end_i - start_i));
    for (int i = start_i; i < end_i; ++i) {
      cae::Rng rng(mix64(seed, static_cast<std::uint64_t>(i)));
      cae::ZooTable t;
      t.game = after_road;
      shuffle_undrawn(t.game, rng);
      t.memory.sync(t.game);
      for (int s = 0; s < t.game.player_count; ++s) {
        t.bots[at(s)] = pool.empty() ? fallback : pool[at(rng.below(static_cast<int>(pool.size())))];
      }
      const int winner = cae::play_out_zoo(t, rng).winner;
      ++local_wc.playouts;
      if (winner >= 0) {
        ++local_wc.wins[at(winner)];
      } else {
        ++local_wc.unfinished;
      }
      local_won.push_back(winner == seat ? 1 : 0);
    }
    chunk_counts[at(job_id)] = local_wc;
    chunk_won[at(job_id)] = std::move(local_won);
  });

  int best_idx = 0;
  int played_idx = -1;
  for (int e_idx = 0; e_idx < n_edges; ++e_idx) {
    for (int c_idx = 0; c_idx < chunks; ++c_idx) {
      const int job_id = e_idx * chunks + c_idx;
      counts[at(e_idx)] += chunk_counts[at(job_id)];
      won_vecs[at(e_idx)].insert(won_vecs[at(e_idx)].end(), chunk_won[at(job_id)].begin(), chunk_won[at(job_id)].end());
    }
    if (legal_edges[at(e_idx)] == played_edge) played_idx = e_idx;
    if (counts[at(e_idx)].share(seat) > counts[at(best_idx)].share(seat)) best_idx = e_idx;
  }

  res.best_edge = legal_edges[at(best_idx)];
  res.best_counts = counts[at(best_idx)];
  res.best_win_prob = counts[at(best_idx)].share(seat);
  if (played_idx >= 0) {
    res.played_counts = counts[at(played_idx)];
    res.played_win_prob = counts[at(played_idx)].share(seat);
    res.paired_loss = res.best_win_prob - res.played_win_prob;
    res.paired_err = paired_se(won_vecs[at(best_idx)], won_vecs[at(played_idx)]);
  } else {
    res.played_edge = res.best_edge;
    res.played_counts = res.best_counts;
    res.played_win_prob = res.best_win_prob;
    res.paired_loss = 0.0;
    res.paired_err = 0.0;
  }
  return res;
}

// Parallelized Successive Halving opening settlement review (exact same semantics as
// cae::SetupReview, parallelized across live candidates and dynamically chunked so
// all CPU cores stay busy on both 4-core and 16-core machines).
json run_parallel_setup_pick(const cae::Game& before, int played_node, int played_edge, int first_playouts,
                             int finalists, int confirm_playouts, int road_playouts, std::uint64_t seed,
                             std::span<const cae::ZooBot> pool, int num_threads,
                             const std::function<void()>& on_round_done) {
  const int seat = before.current;
  std::vector<cae::SetupCandidate> candidates;
  int played_idx = -1;
  cae::for_each_node(before.legal_settlements(seat), [&](int node) {
    if (node == played_node) played_idx = static_cast<int>(candidates.size());
    cae::SetupCandidate c;
    c.node = node;
    candidates.push_back(c);
  });

  if (candidates.empty()) {
    return {{"error", "no_legal_settlements"}};
  }

  auto alive_indices = [&]() {
    std::vector<int> out;
    for (int i = 0; i < static_cast<int>(candidates.size()); ++i) {
      if (!candidates[at(i)].dropped) out.push_back(i);
    }
    return out;
  };
  auto better = [&](int a, int b) {
    const double va = candidates[at(a)].halving.share(seat);
    const double vb = candidates[at(b)].halving.share(seat);
    if (va != vb) return va > vb;
    return candidates[at(a)].node < candidates[at(b)].node;
  };

  int round = 0;
  int next_first = 0;
  long long total_playouts = 0;

  // Halving rounds
  while (true) {
    std::vector<int> live = alive_indices();
    const int count = first_playouts << round;
    const int n_live = static_cast<int>(live.size());

    const int chunks = calc_chunks(n_live, count, num_threads, 16);
    const int total_jobs = n_live * chunks;
    std::vector<cae::WinCounts> job_wc(static_cast<std::size_t>(total_jobs));

    run_parallel_jobs(total_jobs, num_threads, nullptr, nullptr, nullptr, [&](int job_id) {
      const int k = job_id / chunks;
      const int c = job_id % chunks;
      const int start_off = (count * c) / chunks;
      const int end_off = (count * (c + 1)) / chunks;
      cae::Game g = before;
      (void)g.build_settlement(seat, candidates[at(live[at(k)])].node);
      job_wc[at(job_id)] = cae::play_out_chances(g, next_first + start_off, end_off - start_off, seed, {}, pool);
    });

    for (int k = 0; k < n_live; ++k) {
      auto& cand = candidates[at(live[at(k)])];
      for (int c = 0; c < chunks; ++c) {
        cand.halving += job_wc[at(k * chunks + c)];
      }
      ++cand.rounds;
      total_playouts += count;
    }
    next_first += count;
    ++round;
    if (on_round_done) on_round_done();

    std::sort(live.begin(), live.end(), better);
    const int target = std::max(finalists, static_cast<int>(live.size() + 1) / 2);
    const std::size_t keep = static_cast<std::size_t>(std::min<int>(target, static_cast<int>(live.size())));
    for (std::size_t k = keep; k < live.size(); ++k) {
      if (live[k] != played_idx) candidates[at(live[k])].dropped = true;
    }
    if (static_cast<int>(keep) <= finalists) {
      for (const int i : alive_indices()) candidates[at(i)].finalist = true;
      break;
    }
  }

  // Confirmation round on finalists + played (unbiased against Winner's Curse).
  // For `played_idx`, also apply the player's actual `played_edge` (when legal) so
  // `played_win_prob` and `timeline_win_probs` reflect their exact (settlement, road)
  // decision and match 100% identically.
  // For non-played finalists, observe the exact setup road chosen on step 1 of each
  // MAP-Elites playout (bit-for-bit identical simulation, zero extra playouts!).
  std::vector<int> live = alive_indices();
  const int n_live = static_cast<int>(live.size());
  const int conf_chunks = calc_chunks(n_live, confirm_playouts, num_threads, 24);
  const int total_jobs = n_live * conf_chunks;
  std::vector<cae::WinCounts> conf_wc(static_cast<std::size_t>(total_jobs));
  std::vector<std::vector<std::uint8_t>> conf_won(static_cast<std::size_t>(total_jobs));
  std::vector<std::array<int, cae::kEdgeCount>> conf_road_picks(static_cast<std::size_t>(total_jobs));
  std::vector<std::array<int, cae::kEdgeCount>> conf_road_wins(static_cast<std::size_t>(total_jobs));
  constexpr int kConfirmFirst = 1 << 24;
  const cae::ZooBot fallback = cae::hard_bot();

  // Check if played_edge is legal on played_node
  bool played_edge_valid = false;
  if (played_idx >= 0 && played_edge >= 0) {
    cae::Game tmp = before;
    if (tmp.build_settlement(seat, candidates[at(played_idx)].node) == cae::Error::kNone &&
        tmp.build_road(seat, played_edge) == cae::Error::kNone) {
      played_edge_valid = true;
    }
  }

  run_parallel_jobs(total_jobs, num_threads, nullptr, nullptr, nullptr, [&](int job_id) {
    const int k = job_id / conf_chunks;
    const int c = job_id % conf_chunks;
    const int start_off = (confirm_playouts * c) / conf_chunks;
    const int end_off = (confirm_playouts * (c + 1)) / conf_chunks;
    const int cand_idx = live[at(k)];
    const bool apply_played_road = (cand_idx == played_idx && played_edge_valid);
    cae::Game g = before;
    (void)g.build_settlement(seat, candidates[at(cand_idx)].node);
    if (apply_played_road) {
      (void)g.build_road(seat, played_edge);
    }

    cae::WinCounts local_wc;
    std::vector<std::uint8_t> local_won;
    local_won.reserve(static_cast<std::size_t>(end_off - start_off));
    std::array<int, cae::kEdgeCount> local_rpicks{};
    std::array<int, cae::kEdgeCount> local_rwins{};

    for (int i = start_off; i < end_off; ++i) {
      cae::Rng rng(mix64(seed, static_cast<std::uint64_t>(kConfirmFirst + i)));
      cae::ZooTable t;
      t.game = g;
      shuffle_undrawn(t.game, rng);
      t.memory.sync(t.game);
      for (int s = 0; s < t.game.player_count; ++s) {
        t.bots[at(s)] = pool.empty() ? fallback : pool[at(rng.below(static_cast<int>(pool.size())))];
      }
      int first_road = -1;
      int winner = -1;
      if (!apply_played_road && !t.game.game_over) {
        const cae::EdgeMask before_roads = t.game.players[at(seat)].roads;
        (void)cae::play_zoo_step(t, rng);
        const cae::EdgeMask added{
            t.game.players[at(seat)].roads.lo & ~before_roads.lo,
            t.game.players[at(seat)].roads.hi & ~before_roads.hi,
        };
        cae::for_each_edge(added, [&](int e) {
          if (first_road < 0) first_road = e;
        });
        winner = t.game.game_over ? t.game.winner : cae::play_out_zoo(t, rng, 39'999).winner;
      } else {
        winner = t.game.game_over ? t.game.winner : cae::play_out_zoo(t, rng).winner;
      }

      ++local_wc.playouts;
      if (winner >= 0) {
        ++local_wc.wins[at(winner)];
      } else {
        ++local_wc.unfinished;
      }
      const bool won = (winner == seat);
      local_won.push_back(won ? 1 : 0);
      if (first_road >= 0 && first_road < cae::kEdgeCount) {
        ++local_rpicks[at(first_road)];
        if (won) ++local_rwins[at(first_road)];
      }
    }
    conf_wc[at(job_id)] = local_wc;
    conf_won[at(job_id)] = std::move(local_won);
    conf_road_picks[at(job_id)] = local_rpicks;
    conf_road_wins[at(job_id)] = local_rwins;
  });

  std::vector<std::vector<std::uint8_t>> cand_confirm_won(candidates.size());
  std::vector<int> cand_best_road(candidates.size(), -1);
  for (int k = 0; k < n_live; ++k) {
    const int cand_idx = live[at(k)];
    auto& cand = candidates[at(cand_idx)];
    std::array<int, cae::kEdgeCount> rpicks{};
    std::array<int, cae::kEdgeCount> rwins{};
    for (int c = 0; c < conf_chunks; ++c) {
      const int job_id = k * conf_chunks + c;
      cand.confirm += conf_wc[at(job_id)];
      cand_confirm_won[at(cand_idx)].insert(cand_confirm_won[at(cand_idx)].end(), conf_won[at(job_id)].begin(),
                                            conf_won[at(job_id)].end());
      for (int e = 0; e < cae::kEdgeCount; ++e) {
        rpicks[at(e)] += conf_road_picks[at(job_id)][at(e)];
        rwins[at(e)] += conf_road_wins[at(job_id)][at(e)];
      }
    }
    // Extract highest-win engine road edge directly from confirmation playouts
    int best_e = -1;
    int best_w = -1;
    int best_p = -1;
    for (int e = 0; e < cae::kEdgeCount; ++e) {
      if (rpicks[at(e)] <= 0) continue;
      if (rwins[at(e)] > best_w || (rwins[at(e)] == best_w && rpicks[at(e)] > best_p)) {
        best_e = e;
        best_w = rwins[at(e)];
        best_p = rpicks[at(e)];
      }
    }
    cand_best_road[at(cand_idx)] = best_e;
    total_playouts += confirm_playouts;
  }
  if (on_round_done) on_round_done();

  // Sort finalists by confirmation win share so best_node, PLAYED vs-best delta,
  // and the #1 RECOMMENDED card always agree 100% (among only 4 finalists at 600 CRN playouts).
  std::vector<int> display_order = live;
  std::sort(display_order.begin(), display_order.end(), [&](int a, int b) {
    const double va = candidates[at(a)].confirm.share(seat);
    const double vb = candidates[at(b)].confirm.share(seat);
    if (va != vb) return va > vb;
    return better(a, b);
  });
  const int best_idx = display_order.front();

  // Pure engine paired road-direction check on played_node using the exact same
  // confirmation stream over `r_play` paired seeds (only simulates the other 1-2 legal edges!).
  RoadEvalResult played_road_eval;
  if (played_idx >= 0) {
    const int pnode = candidates[at(played_idx)].node;
    if (played_edge_valid) {
      cae::Game after_settle = before;
      (void)after_settle.build_settlement(seat, pnode);
      std::vector<int> other_edges;
      cae::for_each_edge(after_settle.legal_roads(seat), [&](int e) {
        if (e != played_edge) other_edges.push_back(e);
      });
      played_road_eval.played_edge = played_edge;
      played_road_eval.played_counts = candidates[at(played_idx)].confirm;
      played_road_eval.played_win_prob = played_road_eval.played_counts.share(seat);
      played_road_eval.best_edge = played_edge;
      played_road_eval.best_counts = played_road_eval.played_counts;
      played_road_eval.best_win_prob = played_road_eval.played_win_prob;
      played_road_eval.paired_loss = 0.0;
      played_road_eval.paired_err = 0.0;

      if (!other_edges.empty()) {
        const int n_other = static_cast<int>(other_edges.size());
        const int r_play = std::min(confirm_playouts, std::max(1, road_playouts));
        const int r_chunks = calc_chunks(n_other, r_play, num_threads, 16);
        const int r_jobs = n_other * r_chunks;
        std::vector<cae::WinCounts> r_wc(static_cast<std::size_t>(r_jobs));
        std::vector<std::vector<std::uint8_t>> r_won(static_cast<std::size_t>(r_jobs));

        run_parallel_jobs(r_jobs, num_threads, nullptr, nullptr, nullptr, [&](int job_id) {
          const int e_i = job_id / r_chunks;
          const int c_i = job_id % r_chunks;
          const int start_off = (r_play * c_i) / r_chunks;
          const int end_off = (r_play * (c_i + 1)) / r_chunks;
          cae::Game g = after_settle;
          (void)g.build_road(seat, other_edges[at(e_i)]);
          cae::WinCounts local_wc;
          std::vector<std::uint8_t> local_won;
          local_won.reserve(static_cast<std::size_t>(end_off - start_off));
          for (int i = start_off; i < end_off; ++i) {
            cae::Rng rng(mix64(seed, static_cast<std::uint64_t>(kConfirmFirst + i)));
            cae::ZooTable t;
            t.game = g;
            shuffle_undrawn(t.game, rng);
            t.memory.sync(t.game);
            for (int s = 0; s < t.game.player_count; ++s) {
              t.bots[at(s)] = pool.empty() ? fallback : pool[at(rng.below(static_cast<int>(pool.size())))];
            }
            const int winner = cae::play_out_zoo(t, rng).winner;
            ++local_wc.playouts;
            if (winner >= 0) {
              ++local_wc.wins[at(winner)];
            } else {
              ++local_wc.unfinished;
            }
            local_won.push_back(winner == seat ? 1 : 0);
          }
          r_wc[at(job_id)] = local_wc;
          r_won[at(job_id)] = std::move(local_won);
        });

        // Compute matched-seed baseline win rate on [0..r_play-1] for exact CRN pairing
        const auto& played_won = cand_confirm_won[at(played_idx)];
        const std::size_t n_match = std::min(static_cast<std::size_t>(r_play), played_won.size());
        int played_sub_wins = 0;
        for (std::size_t i = 0; i < n_match; ++i) played_sub_wins += played_won[i];
        const double played_sub_wp = n_match > 0 ? static_cast<double>(played_sub_wins) / static_cast<double>(n_match)
                                                 : played_road_eval.played_win_prob;

        for (int e_i = 0; e_i < n_other; ++e_i) {
          cae::WinCounts tot;
          std::vector<std::uint8_t> tot_won;
          tot_won.reserve(static_cast<std::size_t>(r_play));
          for (int c_i = 0; c_i < r_chunks; ++c_i) {
            const int jid = e_i * r_chunks + c_i;
            tot += r_wc[at(jid)];
            tot_won.insert(tot_won.end(), r_won[at(jid)].begin(), r_won[at(jid)].end());
          }
          total_playouts += r_play;
          const double paired_delta = tot.share(seat) - played_sub_wp;
          if (paired_delta > played_road_eval.paired_loss) {
            played_road_eval.best_edge = other_edges[at(e_i)];
            played_road_eval.best_counts = tot;
            played_road_eval.paired_loss = paired_delta;
            played_road_eval.best_win_prob =
                std::clamp(played_road_eval.played_win_prob + paired_delta, 0.0, 1.0);
            played_road_eval.paired_err = paired_se(tot_won, played_won);
          }
        }
      }
    } else {
      played_road_eval = eval_setup_roads_paired(before, seat, pnode, played_edge, road_playouts,
                                                 mix64(seed, 0x524f4144ULL), pool, num_threads);
      total_playouts += road_playouts * 3;
    }
  }

  // Assemble top displayed alternatives (up to 4) using the pure-engine road observed in confirmation
  json top_alts = json::array();
  for (const int idx : display_order) {
    if (top_alts.size() >= 4) break;
    const auto& cand = candidates[at(idx)];
    int rec_road = -1;
    if (idx == played_idx) {
      rec_road = played_road_eval.played_edge >= 0 ? played_road_eval.played_edge : played_road_eval.best_edge;
    } else {
      rec_road = cand_best_road[at(idx)];
      if (rec_road < 0) {
        cae::Game tmp = before;
        if (tmp.build_settlement(seat, cand.node) == cae::Error::kNone) {
          cae::for_each_edge(tmp.legal_roads(seat), [&](int e) {
            if (rec_road < 0) rec_road = e;
          });
        }
      }
    }
    top_alts.push_back({
        {"node", cand.node},
        {"road_edge", rec_road},
        {"win_prob", cand.confirm.share(seat)},
        {"win_probs", win_probs_json(cand.confirm, before.player_count)},
        {"confirm_playouts", cand.confirm.playouts},
        {"is_best", idx == best_idx},
        {"is_played", idx == played_idx},
    });
  }

  double best_wp = candidates[at(best_idx)].confirm.share(seat);
  double played_wp = played_idx >= 0 ? candidates[at(played_idx)].confirm.share(seat) : best_wp;
  double loss = best_wp - played_wp;
  double err = (played_idx >= 0 && played_idx != best_idx)
                   ? paired_se(cand_confirm_won[at(best_idx)], cand_confirm_won[at(played_idx)])
                   : 0.0;
  bool played_is_best = (played_idx == best_idx);
  bool within_noise = (!played_is_best) && (loss < 1.96 * err);

  // Timeline win_probs right after this player's actual settlement + road:
  // identical to candidates[played_idx].confirm so chart and placement card agree 100%.
  json timeline_probs = win_probs_json(
      candidates[at(played_idx >= 0 ? played_idx : best_idx)].confirm, before.player_count);

  return {
      {"seat", seat},
      {"played_node", played_node},
      {"best_node", candidates[at(best_idx)].node},
      {"played_win_prob", played_wp},
      {"best_win_prob", best_wp},
      {"loss", loss},
      {"error", err},
      {"played_is_best", played_is_best},
      {"within_noise", within_noise},
      {"timeline_win_probs", timeline_probs},
      {"top_alternatives", top_alts},
      {"road_check",
       {
           {"played_edge", played_road_eval.played_edge},
           {"best_edge", played_road_eval.best_edge},
           {"played_win_prob", played_road_eval.played_win_prob},
           {"best_win_prob", played_road_eval.best_win_prob},
           {"loss", played_road_eval.paired_loss},
           {"error", played_road_eval.paired_err},
           {"within_noise", (played_road_eval.best_edge == played_road_eval.played_edge) ||
                                (played_road_eval.paired_loss < 1.96 * played_road_eval.paired_err)},
       }},
      {"playouts", total_playouts},
  };
}

}  // namespace

extern "C" {

int cae_init(const char* elites_json_path) {
  try {
    auto elites = cae::load_elites(elites_json_path);
    std::lock_guard<std::mutex> lock(g_pool_mu);
    g_elites = std::move(elites);
    return static_cast<int>(g_elites.size());
  } catch (...) {
    return -1;
  }
}

char* cae_topology_info() {
  try {
    json hex_cube = json::array();
    for (int h = 0; h < cae::kHexCount; ++h) {
      hex_cube.push_back({cae::kTopology.hex_cube[at(h)].q, cae::kTopology.hex_cube[at(h)].r});
    }
    json node_hexes = json::array();
    json node_neighbors = json::array();
    for (int n = 0; n < cae::kNodeCount; ++n) {
      json hs = json::array();
      for (int h : cae::kTopology.node_hexes[at(n)]) {
        if (h >= 0) hs.push_back(h);
      }
      node_hexes.push_back(std::move(hs));

      json nbs = json::array();
      for (int nb : cae::kTopology.node_neighbors[at(n)]) {
        if (nb >= 0) nbs.push_back(nb);
      }
      node_neighbors.push_back(std::move(nbs));
    }
    json edge_nodes = json::array();
    for (int e = 0; e < cae::kEdgeCount; ++e) {
      edge_nodes.push_back({cae::kTopology.edge_nodes[at(e)][0], cae::kTopology.edge_nodes[at(e)][1]});
    }
    json out = {
        {"hex_cube", std::move(hex_cube)},
        {"node_hexes", std::move(node_hexes)},
        {"node_neighbors", std::move(node_neighbors)},
        {"edge_nodes", std::move(edge_nodes)},
    };
    return dup_cstr(out.dump());
  } catch (const std::exception& e) {
    return dup_cstr(json({{"error", e.what()}}).dump());
  }
}

char* cae_review_opening(const char* req_json, ProgressCb cb, void* ctx) {
  try {
    const json req = json::parse(req_json);
    const json& board = req.at("board");
    const json& picks = req.at("picks");
    const int first_playouts = req.value("first_playouts", 64);
    const int finalists = req.value("finalists", 4);
    const int confirm_playouts = req.value("confirm_playouts", 600);
    const int road_playouts = req.value("road_playouts", 300);
    const std::uint64_t base_seed = req.value("seed", std::uint64_t{101});
    const int num_threads = resolve_threads(req.value("threads", 0));
    const auto pool = get_elites_copy();

    const int n_picks = static_cast<int>(picks.size());
    // ~6 rounds per pick (5 halving + 1 confirm) for smooth progress updates
    const int est_steps_per_pick = 6;
    const int total_steps = std::max(1, n_picks * est_steps_per_pick);
    int steps_done = 0;
    if (cb) cb("opening", 0, total_steps, ctx);

    json results = json::array();
    for (int i = 0; i < n_picks; ++i) {
      const json& p = picks[at(i)];
      const cae::Game before = cae::game_from_snapshot(board, p.at("before_state"));
      const int played_node = p.at("played_node").get<int>();
      const int played_edge = p.value("played_edge", -1);
      const std::uint64_t seed = mix64(base_seed, static_cast<std::uint64_t>(i + 1));

      json pick_res = run_parallel_setup_pick(
          before, played_node, played_edge, first_playouts, finalists, confirm_playouts, road_playouts, seed, pool,
          num_threads, [&]() {
            steps_done = std::min(total_steps, steps_done + 1);
            if (cb) cb("opening", steps_done, total_steps, ctx);
          });
      pick_res["pick_index"] = p.value("pick_index", i);
      results.push_back(std::move(pick_res));
      // Snap progress after each pick
      steps_done = std::min(total_steps, (i + 1) * est_steps_per_pick);
      if (cb) cb("opening", steps_done, total_steps, ctx);
    }
    return dup_cstr(json({{"results", std::move(results)}}).dump());
  } catch (const std::exception& e) {
    return dup_cstr(json({{"error", e.what()}}).dump());
  }
}

char* cae_eval_timeline(const char* req_json, ProgressCb cb, void* ctx) {
  try {
    const json req = json::parse(req_json);
    const json& board = req.at("board");
    const json& points = req.at("points");
    const int playouts = req.value("playouts", 400);
    const std::uint64_t base_seed = req.value("seed", std::uint64_t{202});
    const int num_threads = resolve_threads(req.value("threads", 0));
    const auto pool = get_elites_copy();

    const int n_points = static_cast<int>(points.size());
    const int chunks = calc_chunks(n_points, playouts, num_threads, 32);
    const int total_jobs = n_points * chunks;

    std::vector<cae::Game> games(static_cast<std::size_t>(n_points));
    std::vector<int> pov_seats(static_cast<std::size_t>(n_points));
    std::vector<int> turn_nums(static_cast<std::size_t>(n_points));
    std::vector<std::array<cae::Cards, cae::kMaxPlayers>> knowns(static_cast<std::size_t>(n_points));
    std::vector<std::uint64_t> seeds(static_cast<std::size_t>(n_points));
    for (int i = 0; i < n_points; ++i) {
      const json& pt = points[at(i)];
      games[at(i)] = cae::game_from_snapshot(board, pt.at("state"));
      pov_seats[at(i)] = pt.value("pov_seat", 0);
      turn_nums[at(i)] = pt.value("turn", i);
      knowns[at(i)] = parse_known(pt.at("known"));
      seeds[at(i)] = mix64(base_seed, static_cast<std::uint64_t>(turn_nums[at(i)] + 1));
    }

    std::vector<cae::WinCounts> chunk_wc(static_cast<std::size_t>(total_jobs));
    run_parallel_jobs(total_jobs, num_threads, "timeline", cb, ctx, [&](int job_id) {
      const int idx = job_id / chunks;
      const int c = job_id % chunks;
      const int start_i = (playouts * c) / chunks;
      const int end_i = (playouts * (c + 1)) / chunks;
      chunk_wc[at(job_id)] = play_determinized_chances(games[at(idx)], pov_seats[at(idx)], pov_seats[at(idx)],
                                                       knowns[at(idx)], start_i, end_i - start_i, seeds[at(idx)], pool);
    });

    json arr = json::array();
    for (int i = 0; i < n_points; ++i) {
      cae::WinCounts wc;
      for (int c = 0; c < chunks; ++c) wc += chunk_wc[at(i * chunks + c)];
      arr.push_back({
          {"turn", turn_nums[at(i)]},
          {"win_probs", win_probs_json(wc, games[at(i)].player_count)},
          {"playouts", wc.playouts},
          {"unfinished", wc.unfinished},
      });
    }
    return dup_cstr(json({{"results", std::move(arr)}}).dump());
  } catch (const std::exception& e) {
    return dup_cstr(json({{"error", e.what()}}).dump());
  }
}

char* cae_review_decisions(const char* req_json, ProgressCb cb, void* ctx) {
  try {
    const json req = json::parse(req_json);
    const json& board = req.at("board");
    const json& decs = req.at("decisions");
    const int first_playouts = req.value("first_playouts", 32);
    const int finalists = req.value("finalists", 3);
    const int confirm_playouts = req.value("confirm_playouts", 600);
    const std::uint64_t base_seed = req.value("seed", std::uint64_t{303});
    const int num_threads = resolve_threads(req.value("threads", 0));
    const auto pool = get_elites_copy();

    const int n_decs = static_cast<int>(decs.size());
    std::vector<cae::ReviewDecision> r_decs(static_cast<std::size_t>(n_decs));
    std::vector<cae::MoveReview> r_revs(static_cast<std::size_t>(n_decs));
    std::vector<json> alts_per_dec(static_cast<std::size_t>(n_decs));
    std::vector<int> turn_ids(static_cast<std::size_t>(n_decs));
    std::vector<int> cand_counts(static_cast<std::size_t>(n_decs), 0);
    std::vector<bool> valid_dec(static_cast<std::size_t>(n_decs), false);
    const cae::ZooBot hard = cae::hard_bot();

    for (int i = 0; i < n_decs; ++i) {
      const json& dj = decs[at(i)];
      turn_ids[at(i)] = dj.value("turn", 0);
      auto act = cae::action_from_json(dj.at("played_action"));
      if (!act) continue;
      cae::ReviewDecision d;
      d.state = dj.value("state_idx", i);
      d.seat = dj.at("seat").get<int>();
      d.game = cae::game_from_snapshot(board, dj.at("state"));
      if (d.game.game_over) continue;
      d.known = clamp_known(d.game, d.seat, parse_known(dj.at("known")));
      d.memory.sync(d.game);
      d.played = *act;
      d.leads_on = dj.value("leads_on", false);

      // Verify played action is legal in this snapshot (guards against minor replay discrepancies)
      cae::Game check_g = d.game;
      cae::Rng check_rng(1);
      if (cae::apply_action(check_g, d.seat, d.played, check_rng) != cae::Error::kNone) {
        continue;
      }

      // Skip forced single-move positions (e.g. end_turn when no builds/trades/devs are legal)
      const auto zoo_mv = cae::zoo_decide(d.game, d.seat, hard, d.memory);
      auto cands = cae::search_candidates(d.game, d.seat, zoo_mv);
      if (cands.empty()) cands = cae::answer_candidates(d.game, d.seat);
      const bool played_in = std::any_of(cands.begin(), cands.end(), [&](const cae::Action& a) { return a == d.played; });
      const std::size_t distinct_count = cands.size() + (played_in ? 0 : 1);
      if (distinct_count <= 1) continue;

      r_decs[at(i)] = std::move(d);
      cand_counts[at(i)] = static_cast<int>(distinct_count);
      valid_dec[at(i)] = true;
    }

    // LPT scheduling: run heaviest multi-candidate / early-turn decisions first to prevent tail stragglers
    std::vector<int> valid_indices;
    valid_indices.reserve(static_cast<std::size_t>(n_decs));
    for (int i = 0; i < n_decs; ++i) {
      if (valid_dec[at(i)]) valid_indices.push_back(i);
    }
    std::sort(valid_indices.begin(), valid_indices.end(), [&](int a, int b) {
      const int wa = cand_counts[at(a)] * std::max(20, 120 - turn_ids[at(a)]);
      const int wb = cand_counts[at(b)] * std::max(20, 120 - turn_ids[at(b)]);
      if (wa != wb) return wa > wb;
      return a < b;
    });

    run_parallel_jobs(static_cast<int>(valid_indices.size()), num_threads, "decisions", cb, ctx, [&](int work_i) {
      const int idx = valid_indices[at(work_i)];
      const auto& d = r_decs[at(idx)];
      cae::ReviewConfig cfg;
      cfg.label.first_playouts = first_playouts;
      cfg.label.finalists = finalists;
      cfg.label.confirm_playouts = confirm_playouts;
      cfg.label.seed = mix64(base_seed, static_cast<std::uint64_t>(idx + 1));

      // Call label_position directly so we also keep top alternative finalists
      cae::GoldenLabel label = cae::label_position(d.game, d.seat, d.known, d.memory, d.played, cfg.label, pool);
      cae::MoveReview r;
      r.state = d.state;
      r.seat = d.seat;
      r.turn = d.game.turn_number;
      r.played = d.played;
      r.leads_on = d.leads_on;
      r.candidates = static_cast<int>(label.moves.size());
      r.playouts = label.playouts;

      json alts = json::array();
      if (label.best >= 0 && label.played >= 0) {
        const auto& bm = label.moves[at(label.best)];
        const auto& pm = label.moves[at(label.played)];
        r.best = bm.action;
        r.best_value = cae::golden_value(bm, d.seat);
        r.played_value = cae::golden_value(pm, d.seat);
        r.loss = r.best_value - r.played_value;
        r.confirmed = bm.confirm.playouts;
        r.error = paired_se(bm.confirm_won, pm.confirm_won);
        const auto bvar = [&](const cae::WinCounts& w) {
          if (w.playouts == 0) return 0.0;
          const double p = w.share(d.seat);
          return p * (1.0 - p) / w.playouts;
        };
        r.error_unpaired = std::sqrt(bvar(bm.confirm) + bvar(pm.confirm));
        const bool played_is_best = (label.best == label.played);
        r.grade = cae::grade_of(r.loss, r.error, played_is_best, cfg.thresholds);
        r.within_noise = (!played_is_best) && (r.loss < cfg.thresholds.z * r.error);
        if (bm.confirm.playouts > 0) {
          r.best_now = static_cast<double>(bm.confirm_now) / bm.confirm.playouts;
          for (int k = 0; k < cae::kPointSourceCount; ++k) {
            r.best_ends[at(k)] = static_cast<double>(bm.confirm_points[at(k)]) / bm.confirm.playouts;
          }
          for (int s = 0; s < d.game.player_count; ++s) r.best_wins[at(s)] = bm.confirm.share(s);
        }
        if (pm.confirm.playouts > 0) {
          r.played_now = static_cast<double>(pm.confirm_now) / pm.confirm.playouts;
          for (int k = 0; k < cae::kPointSourceCount; ++k) {
            r.played_ends[at(k)] = static_cast<double>(pm.confirm_points[at(k)]) / pm.confirm.playouts;
          }
          for (int s = 0; s < d.game.player_count; ++s) r.played_wins[at(s)] = pm.confirm.share(s);
        }

        // Collect all confirmed finalists (excluding played) sorted by confirmed value
        std::vector<int> fin_indices;
        for (int mi = 0; mi < static_cast<int>(label.moves.size()); ++mi) {
          if (mi == label.played) continue;
          if (label.moves[at(mi)].confirm.playouts > 0) fin_indices.push_back(mi);
        }
        std::sort(fin_indices.begin(), fin_indices.end(), [&](int a, int b) {
          return cae::golden_value(label.moves[at(a)], d.seat) > cae::golden_value(label.moves[at(b)], d.seat);
        });
        for (const int mi : fin_indices) {
          const auto& fm = label.moves[at(mi)];
          const double f_val = cae::golden_value(fm, d.seat);
          const double f_delta = f_val - r.played_value;
          const double f_se = paired_se(fm.confirm_won, pm.confirm_won);
          alts.push_back({
              {"action", cae::action_json(fm.action)},
              {"win_prob", f_val},
              {"delta", f_delta},
              {"error", f_se},
              {"within_noise", f_delta < cfg.thresholds.z * f_se},
              {"is_best", mi == label.best},
              {"confirm_playouts", fm.confirm.playouts},
          });
          if (alts.size() >= 3) break;
        }
      }
      r_revs[at(idx)] = std::move(r);
      alts_per_dec[at(idx)] = std::move(alts);
    });

    // Whole-turn settling across valid reviews in chronological order
    std::vector<cae::MoveReview> compact_revs;
    std::vector<int> orig_idx;
    for (int i = 0; i < n_decs; ++i) {
      if (valid_dec[at(i)]) {
        compact_revs.push_back(r_revs[at(i)]);
        orig_idx.push_back(i);
      }
    }
    cae::settle_turns(compact_revs);
    for (std::size_t k = 0; k < compact_revs.size(); ++k) {
      r_revs[at(orig_idx[k])] = compact_revs[k];
    }

    json out = json::array();
    for (int i = 0; i < n_decs; ++i) {
      if (!valid_dec[at(i)]) {
        out.push_back({{"match_turn", turn_ids[at(i)]}, {"skipped", true}});
        continue;
      }
      json rj = cae::review_json(r_revs[at(i)]);
      rj["match_turn"] = turn_ids[at(i)];
      rj["alternatives"] = std::move(alts_per_dec[at(i)]);
      rj["explain"] = cae::explain(r_decs[at(i)], r_revs[at(i)]);
      out.push_back(std::move(rj));
    }
    return dup_cstr(json({{"results", std::move(out)}}).dump());
  } catch (const std::exception& e) {
    return dup_cstr(json({{"error", e.what()}}).dump());
  }
}

char* cae_eval_paired_states(const char* req_json, ProgressCb cb, void* ctx) {
  try {
    const json req = json::parse(req_json);
    const json& board = req.at("board");
    const json& pairs = req.at("pairs");
    const int playouts = req.value("playouts", 400);
    const std::uint64_t base_seed = req.value("seed", std::uint64_t{404});
    const int num_threads = resolve_threads(req.value("threads", 0));
    const auto pool = get_elites_copy();

    const int n_pairs = static_cast<int>(pairs.size());

    struct StateSpec {
      cae::Game game;
      std::array<cae::Cards, cae::kMaxPlayers> known{};
      std::optional<cae::Action> first_action;
      int seat = 0;
      int observer = 0;
      int action_seat = -1;
      int playouts = 0;
      std::uint64_t seed = 0;
    };

    struct PairLayout {
      std::string id;
      int base_spec_idx = -1;
      int alt_start = 0;
      int alt_count = 0;
      int player_count = 4;
    };

    std::vector<StateSpec> specs;
    std::vector<PairLayout> layouts(static_cast<std::size_t>(n_pairs));
    int max_state_playouts = 1;

    for (int idx = 0; idx < n_pairs; ++idx) {
      const json& pr = pairs[at(idx)];
      const int seat = pr.value("seat", 0);
      const int observer = pr.value("observer_seat", seat);
      const int pair_playouts = std::max(1, pr.value("playouts", playouts));
      max_state_playouts = std::max(max_state_playouts, pair_playouts);
      const auto base_known = parse_known(pr.at("known"));
      const std::uint64_t seed = mix64(base_seed, static_cast<std::uint64_t>(pr.value("seed_offset", idx) + 1));
      const int action_seat = pr.value("action_seat", -1);

      std::optional<cae::Action> base_act = std::nullopt;
      if (pr.contains("base_action") && !pr.at("base_action").is_null()) {
        base_act = cae::action_from_json(pr.at("base_action"));
      }

      PairLayout lay;
      lay.id = pr.value("id", std::to_string(idx));
      lay.base_spec_idx = static_cast<int>(specs.size());

      StateSpec base_sp;
      base_sp.game = cae::game_from_snapshot(board, pr.at("base_state"));
      base_sp.known = base_known;
      base_sp.first_action = base_act;
      base_sp.seat = seat;
      base_sp.observer = observer;
      base_sp.action_seat = action_seat;
      base_sp.playouts = pair_playouts;
      base_sp.seed = seed;
      lay.player_count = base_sp.game.player_count;
      specs.push_back(std::move(base_sp));

      lay.alt_start = static_cast<int>(specs.size());
      for (const json& alt_entry : pr.at("alt_states")) {
        const bool wrapped = alt_entry.is_object() && alt_entry.contains("state");
        const json& alt_st = wrapped ? alt_entry.at("state") : alt_entry;
        StateSpec alt_sp;
        alt_sp.game = cae::game_from_snapshot(board, alt_st);
        alt_sp.known = (wrapped && alt_entry.contains("known")) ? parse_known(alt_entry.at("known")) : base_known;
        if (wrapped && alt_entry.contains("action") && !alt_entry.at("action").is_null()) {
          alt_sp.first_action = cae::action_from_json(alt_entry.at("action"));
        }
        alt_sp.seat = seat;
        alt_sp.observer = observer;
        alt_sp.action_seat = action_seat;
        alt_sp.playouts = pair_playouts;
        alt_sp.seed = seed;
        specs.push_back(std::move(alt_sp));
        ++lay.alt_count;
      }
      layouts[at(idx)] = std::move(lay);
    }

    const int n_specs = static_cast<int>(specs.size());
    const int chunks = calc_chunks(n_specs, max_state_playouts, num_threads, 32);

    // Flatten every (spec, chunk) into one parallel work queue sorted by descending playout cost
    struct ChunkJob {
      int spec_idx;
      int chunk_idx;
    };
    std::vector<ChunkJob> jobs;
    jobs.reserve(static_cast<std::size_t>(n_specs * chunks));
    for (int s = 0; s < n_specs; ++s) {
      for (int c = 0; c < chunks; ++c) jobs.push_back({s, c});
    }
    std::sort(jobs.begin(), jobs.end(), [&](const ChunkJob& a, const ChunkJob& b) {
      const int pa = specs[at(a.spec_idx)].playouts;
      const int pb = specs[at(b.spec_idx)].playouts;
      if (pa != pb) return pa > pb;
      if (a.spec_idx != b.spec_idx) return a.spec_idx < b.spec_idx;
      return a.chunk_idx < b.chunk_idx;
    });

    const int total_jobs = static_cast<int>(jobs.size());
    std::vector<cae::WinCounts> job_wc(static_cast<std::size_t>(n_specs * chunks));
    std::vector<std::vector<std::uint8_t>> job_won(static_cast<std::size_t>(n_specs * chunks));

    run_parallel_jobs(total_jobs, num_threads, "social", cb, ctx, [&](int work_i) {
      const auto& jb = jobs[at(work_i)];
      const auto& sp = specs[at(jb.spec_idx)];
      const int start_i = (sp.playouts * jb.chunk_idx) / chunks;
      const int end_i = (sp.playouts * (jb.chunk_idx + 1)) / chunks;
      const int slot = jb.spec_idx * chunks + jb.chunk_idx;
      std::vector<std::uint8_t> won_out;
      job_wc[at(slot)] = play_determinized_chances(sp.game, sp.observer, sp.seat, sp.known, start_i, end_i - start_i,
                                                   sp.seed, pool, &won_out, sp.first_action, sp.action_seat);
      job_won[at(slot)] = std::move(won_out);
    });

    // Reduce chunks per spec and compute exact paired deltas + SEs
    std::vector<cae::WinCounts> spec_wc(static_cast<std::size_t>(n_specs));
    std::vector<std::vector<std::uint8_t>> spec_won(static_cast<std::size_t>(n_specs));
    for (int s = 0; s < n_specs; ++s) {
      spec_won[at(s)].reserve(static_cast<std::size_t>(specs[at(s)].playouts));
      for (int c = 0; c < chunks; ++c) {
        const int slot = s * chunks + c;
        spec_wc[at(s)] += job_wc[at(slot)];
        spec_won[at(s)].insert(spec_won[at(s)].end(), job_won[at(slot)].begin(), job_won[at(slot)].end());
      }
    }

    json arr = json::array();
    for (int idx = 0; idx < n_pairs; ++idx) {
      const auto& lay = layouts[at(idx)];
      const auto& base_wc = spec_wc[at(lay.base_spec_idx)];
      const auto& base_won = spec_won[at(lay.base_spec_idx)];
      const json base_probs = win_probs_json(base_wc, lay.player_count);

      json alt_results = json::array();
      for (int a = 0; a < lay.alt_count; ++a) {
        const int s_idx = lay.alt_start + a;
        const auto& alt_wc = spec_wc[at(s_idx)];
        const auto& alt_won = spec_won[at(s_idx)];
        const json alt_probs = win_probs_json(alt_wc, lay.player_count);
        json deltas = json::array();
        for (int p = 0; p < lay.player_count; ++p) {
          deltas.push_back(alt_probs[at(p)].get<double>() - base_probs[at(p)].get<double>());
        }
        const double se = paired_se(alt_won, base_won);
        alt_results.push_back({
            {"win_probs", alt_probs},
            {"deltas", deltas},
            {"paired_se", se},
            {"playouts", alt_wc.playouts},
        });
      }
      arr.push_back({
          {"id", lay.id},
          {"base_win_probs", base_probs},
          {"base_playouts", base_wc.playouts},
          {"alternatives", std::move(alt_results)},
      });
    }
    return dup_cstr(json({{"results", std::move(arr)}}).dump());
  } catch (const std::exception& e) {
    return dup_cstr(json({{"error", e.what()}}).dump());
  }
}

void cae_free_string(char* ptr) { std::free(ptr); }

}  // extern "C"
