// Simple candles test: create an engine, execute a series of trades
// at known timestamps, and print resulting candles as JSON via CandleService.

#include <cstdint>
#include <iostream>
#include <string>
#include <vector>

#include "engine.hpp"
#include "md_publisher.hpp"
#include "ipc/services/candles_service.hpp"

namespace {

struct TradePlan {
    hft::Ns ts_ns;           // time of aggressive order (trade timestamp)
    hft::PriceTick px;       // maker price (trade price)
    hft::Quantity qty;       // quantity
    bool taker_buy;          // taker side
};

void do_trade(hft::Engine &eng,
              hft::OrderID &next_oid,
              hft::TraderID maker_tid,
              hft::TraderID taker_tid,
              const TradePlan &tp) {
    // Resting maker order on opposite side
    hft::NewOrder maker{};
    maker.order_id = next_oid++;
    maker.trader_id = maker_tid;
    maker.symbol = eng.book.config.id;
    maker.buy = !tp.taker_buy;
    maker.px = tp.px;
    maker.qty = tp.qty;
    // post resting 100ns before the taker arrives
    const hft::Ns maker_ts = (tp.ts_ns > 100 ? tp.ts_ns - 100 : tp.ts_ns);
    eng.on_new(maker, maker_ts);

    // Aggressive taker order that crosses at the same price
    hft::NewOrder taker{};
    taker.order_id = next_oid++;
    taker.trader_id = taker_tid;
    taker.symbol = eng.book.config.id;
    taker.buy = tp.taker_buy;
    taker.px = tp.px; // equal crosses per book rules
    taker.qty = tp.qty;
    eng.on_new(taker, tp.ts_ns);
}

} // namespace

int main() {
    using namespace hft;

    // Market setup
    SymbolConfig cfg{};
    cfg.id = 1;
    cfg.name = "AAPL";
    cfg.tick_size = 1;
    cfg.min_price = 0;
    cfg.max_price = 1'000'000;

    MdPublisher md; // we will hook on_exec to CandleService
    Engine eng(cfg, &md);

    // Collect trades into CandleService
    ipc::svc::CandleService candles;
    md.on_exec = [&](const ExecReport &e) {
        candles.append_trade(e.sym, e.ts, e.px, e.qty);
    };

    // Build a deterministic sequence of ~30 trades across ~15 seconds (500ms apart)
    const Ns base_ns = 100'000'000ull;       // 100ms
    const Ns step_ns = 500'000'000ull;       // 500ms per trade
    const PriceTick base_px = 100;
    std::vector<TradePlan> plan;
    plan.reserve(30);
    for (int i = 0; i < 30; ++i) {
        const Ns t = base_ns + static_cast<Ns>(i) * step_ns;
        // Small oscillation around 100
        const PriceTick px = base_px + static_cast<PriceTick>((i % 5) - 2);
        const Quantity qty = static_cast<Quantity>(10u + static_cast<unsigned>(i % 3) * 5u);
        const bool taker_buy = (i % 2 == 0);
        plan.push_back(TradePlan{t, px, qty, taker_buy});
    }

    // Execute the plan
    OrderID next_oid = 1;
    for (size_t i = 0; i < plan.size(); ++i) {
        // Use distinct maker/taker trader IDs to avoid SMP interactions
        TraderID maker_tid = 1001 + static_cast<TraderID>(i % 3);
        TraderID taker_tid = 2001 + static_cast<TraderID>(i % 3);
        do_trade(eng, next_oid, maker_tid, taker_tid, plan[i]);
    }

    // Build and print 1-second candles (JSON payload)
    auto price_to_str = [](PriceTick px) { return std::to_string(static_cast<long long>(px)); };
    const uint32_t interval_ms = 1000u; // 1s
    const uint32_t limit = 60u;         // up to 60 candles
    const std::string sym = cfg.name;
    const SymbolID sid = cfg.id;
    const uint64_t since_ns = 0;        // from origin
    const uint64_t until_ns = 0;        // up to last trade
    const uint64_t last_full_seq_hint = 0;

    std::string payload = candles.build_candles_payload(sym, interval_ms, sid, since_ns, until_ns, limit, price_to_str, last_full_seq_hint);

    std::cout << payload << std::endl;

    return 0;
}

