#include "engine.hpp"

namespace hft {

Engine::Engine(const SymbolConfig& symbol_config)
    : book(symbol_config), pnls(), md(nullptr), sym(symbol_config.id) {}

Engine::Engine(const SymbolConfig& symbol_config, MdPublisher* publisher)
    : book(symbol_config), pnls(), md(publisher), sym(symbol_config.id) {}

void Engine::on_new(const NewOrder& in, Ns now) {
    std::vector<ExecReport> fills;
    book.add(in, now, fills);
    apply_fills(fills, now);
    publish_top(now);
}

void Engine::on_cancel(const Cancel& cx, Ns now) {
    (void)book.cancel(cx);
    publish_top(now);
}

void Engine::on_replace(const Replace& rx, Ns now) {
    std::vector<ExecReport> fills;
    (void)book.replace(rx, now, fills);
    apply_fills(fills, now);
    publish_top(now);
}

void Engine::publish_top(Ns now) {
    if (!md) return;
    md->publish(book.top(now));
}

void Engine::apply_fills(const std::vector<ExecReport>& fills, Ns /*now*/) {
    for (const auto& e : fills) {
        auto& maker_pos = pnls.by_trader[e.maker_tid];
        auto& taker_pos = pnls.by_trader[e.taker_tid];
        // Cash delta in USD subunits, using symbol's configured tick value.
        // cash_subunits_per_tick = 10^tick_decimals * tick_value
        const int64_t px_in_subunits = static_cast<int64_t>(e.px) * static_cast<int64_t>(book.config.cash_subunits_per_tick);
        const int64_t cash_delta = static_cast<int64_t>(e.qty) * px_in_subunits;

        if (e.maker_is_buy) { maker_pos.pos += e.qty; maker_pos.cash -= cash_delta; }
        else                { maker_pos.pos -= e.qty; maker_pos.cash += cash_delta; }

        if (e.taker_is_buy) { taker_pos.pos += e.qty; taker_pos.cash -= cash_delta; }
        else                { taker_pos.pos -= e.qty; taker_pos.cash += cash_delta; }

        if (md) md->publish(e);
    }
}

} // namespace hft
