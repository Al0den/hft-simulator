#pragma once

#include <cstdint>
#include <string>

namespace hft {

    using Ns = uint64_t;
    using TraderID = uint64_t;
    using OrderID = uint64_t;
    using SymbolID = uint64_t;

    using PriceTick = int64_t;
    using Quantity = uint32_t;

    struct SymbolConfig {
        SymbolID id{};
        std::string name{};
        // Internal tick size (in engine ticks). Price alignment uses this.
        PriceTick tick_size{1};
        PriceTick min_price{-1'000'000};
        PriceTick max_price{1'000'000};
        // Monetary value of one engine tick, expressed as fixed-point USD subunits.
        // cash_subunits_per_tick = 10^tick_decimals * tick_value (e.g., for 0.01 USD ticks, tick_decimals=2, cash_subunits_per_tick=1)
        int tick_decimals{0};
        int64_t cash_subunits_per_tick{1};
    };

}
