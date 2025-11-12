// CandleService: stores per-symbol transactions and builds candlestick payloads.
#pragma once

#include <cstdint>
#include <functional>
#include <string>
#include <unordered_map>
#include <vector>

#include "types.hpp"
#include "candlesticks.hpp"

namespace ipc::svc {

class CandleService {
  public:
    void append_trade(hft::SymbolID sid, hft::Ns ts, hft::PriceTick px, hft::Quantity qty);

    bool empty(hft::SymbolID sid) const;
    hft::Ns last_trade_ts(hft::SymbolID sid) const;
    hft::Ns ref_ts(hft::SymbolID sid) const;

    // Builds a JSON object string for candles.get payload using provided price formatter.
    // price_to_str(px) must return the human-formatted price string according to symbol tick.
    std::string build_candles_payload(const std::string &sym, uint32_t interval_ms, hft::SymbolID sid, uint64_t since_ns, uint64_t until_ns,
                                      uint32_t limit, const std::function<std::string(hft::PriceTick)> &price_to_str,
                                      uint64_t last_full_candle_seq = 0);

    // Prune all per-symbol stores to drop entries older than cutoff_ns.
    void prune_older_than_ns(uint64_t cutoff_ns);

  private:
    std::unordered_map<hft::SymbolID, CandlestickManager> mgrs_{};
};

} // namespace ipc::svc
