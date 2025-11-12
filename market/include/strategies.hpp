#pragma once
#include <random>
#include <unordered_map>
#include "strategy_api.hpp"
#include "scheduler.hpp"

namespace hft {

struct MMParams {
  int half_spread{2};
  int levels{2};
  int depth_step{1};
  Quantity base_qty{50};
  Ns timer_ns{1000};
  int max_pos{500};
  int max_orders{256};
};

struct MarketMaker : public IStrategy {
  StrategyCtx ctx{};
  SymbolConfig cfg{};
  MMParams p{};
  std::mt19937_64 rng;
  double anchor_mid{10000.0};
  double ref_mid{10000.0};
  std::normal_distribution<double> step{0.0, 0.5};
  std::unordered_map<OrderID, bool> live; // side by oid
  OrderID next_oid{1};

  MarketMaker(StrategyCtx c, const SymbolConfig& sc, const MMParams& params, uint64_t seed)
    : ctx(c), cfg(sc), p(params), rng(seed), anchor_mid(sc.min_price + (sc.max_price - sc.min_price)/2) {
      ref_mid = anchor_mid;
    }

  void on_quote(const Quote& q, Ns) override {
    if (q.sym != cfg.id) return; // optional reactions
  }
  void on_exec(const ExecReport& e, Ns) override {
    (void)e; // could re-quote on fills
  }
  void on_timer(Ns now) override {
    // mean-reverting random walk of reference mid
    double err = anchor_mid - ref_mid;
    ref_mid += 0.05 * err + step(rng);
    // place/cancel to maintain 1-2 levels
    maintain(now);
  }

  void cancel_oldest_if_needed(Ns now) {
    if ((int)live.size() <= p.max_orders) return;
    // cancel arbitrary oldest found
    auto it = live.begin();
    if (it != live.end()) { ctx.gw->send(Cancel{it->first}, now); live.erase(it); }
  }

  PriceTick to_tick(double px) const {
    auto tp = static_cast<PriceTick>(px);
    // align to tick grid: nearest tick from min_price
    PriceTick d = (tp - cfg.min_price) % cfg.tick_size;
    return tp - d;
  }

  void quote_one(Ns now, bool buy, int dist_ticks, Quantity qty) {
    double mid = ref_mid;
    PriceTick px = buy ? to_tick(mid - dist_ticks) : to_tick(mid + dist_ticks);
    if (px < cfg.min_price) px = cfg.min_price; if (px > cfg.max_price) px = cfg.max_price;
    OrderID oid = (next_oid++ << 8) | (buy ? 1 : 2);
    live[oid] = buy;
    ctx.gw->send(NewOrder{oid, ctx.tid, cfg.id, buy, px, qty, false, true}, now); // post-only to avoid crossing
    cancel_oldest_if_needed(now);
  }

  void maintain(Ns now) {
    // basic: submit L1 and L2
    int hs = p.half_spread;
    int ds = p.depth_step;
    if (p.levels >= 1) {
      quote_one(now, true,  hs, p.base_qty);
      quote_one(now, false, hs, p.base_qty);
    }
    if (p.levels >= 2) {
      quote_one(now, true,  hs+ds, p.base_qty);
      quote_one(now, false, hs+ds, p.base_qty);
    }
  }
};

struct NTParams { double passive_rate_ms{3.0}; double aggressive_rate_ms{4.0}; Quantity min_qty{5}; Quantity max_qty{40}; };

struct NoiseTrader : public IStrategy {
  StrategyCtx ctx{}; SymbolConfig cfg{}; NTParams p{}; std::mt19937_64 rng; std::uniform_int_distribution<int> side{0,1}; std::uniform_int_distribution<int> tick_d{1,5};
  std::uniform_int_distribution<int> qtyd; std::exponential_distribution<double> passive_exp, aggressive_exp;
  OrderID next_oid{1};
  NoiseTrader(StrategyCtx c, const SymbolConfig& sc, const NTParams& np, uint64_t seed)
    : ctx(c), cfg(sc), p(np), rng(seed), qtyd(p.min_qty, p.max_qty), passive_exp(1.0 / std::max(1e-9, p.passive_rate_ms)), aggressive_exp(1.0 / std::max(1e-9, p.aggressive_rate_ms)) {}

  void on_quote(const Quote& q, Ns now) override {
    if (q.sym != cfg.id) return;
    // Occasionally cross the spread with small IOC
    if (side(rng)==1 && q.bid_sz>0 && q.ask_sz>0) {
      bool buy = side(rng)==1; Quantity qty = static_cast<Quantity>(qtyd(rng));
      PriceTick px = buy ? q.ask_px : q.bid_px;
      ctx.gw->send(NewOrder{ (next_oid++<<8)|3, ctx.tid, cfg.id, buy, px, qty, true, false}, now);
    }
  }
  void on_exec(const ExecReport&, Ns) override {}
  void on_timer(Ns now) override {
    // Passive limit away from touch by 1-5 ticks
    bool buy = side(rng)==1; Quantity qty = static_cast<Quantity>(qtyd(rng)); int off = tick_d(rng);
    PriceTick px = buy ? (PriceTick)(cfg.tick_size * off) : (PriceTick)(-cfg.tick_size * off);
    // reference around mid range
    PriceTick base = (cfg.min_price + cfg.max_price)/2;
    PriceTick pxx = base + (buy? -px : +px);
    ctx.gw->send(NewOrder{ (next_oid++<<8)|4, ctx.tid, cfg.id, buy, pxx, qty, false, true}, now);
  }
};

} // namespace hft

