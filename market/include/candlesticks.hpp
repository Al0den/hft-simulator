// Lightweight candlestick manager: collect transactions and build OHLCV candles.
#pragma once

#include <cstdint>
#include <unordered_map>
#include <vector>
#include "types.hpp"

// One candlestick entry (OHLCV) over a fixed time bucket.
struct CandleStick {
    uint64_t open_time{0};  // bucket start (ms)
    uint64_t close_time{0}; // bucket end   (ms)
    uint64_t seq{0};        // per-symbol sequential id (first candle = 1)
    hft::PriceTick open{0};
    hft::PriceTick high{0};
    hft::PriceTick low{0};
    hft::PriceTick close{0};
    hft::Quantity volume{0};
    bool completed{false}; // true if candle is fully closed (immutable)
};

// Transaction record used to build candlesticks.
struct CandleTransaction {
    uint64_t ts_ms{0}; // timestamp in milliseconds
    hft::PriceTick price{0};
    hft::Quantity qty{0};
};

// Manages transactions and produces candlesticks on demand.
class CandlestickManager {
  public:
    // Append a transaction with timestamp in milliseconds.
    void add_transaction_ms(uint64_t ts_ms, hft::PriceTick price, hft::Quantity qty);
    // Append a transaction with timestamp in nanoseconds (converts to ms).
    void add_transaction_ns(uint64_t ts_ns, hft::PriceTick price, hft::Quantity qty);

    // Build candles using the windowing rule (see docs above).
    std::vector<CandleStick> build(uint32_t depth, uint64_t resolution_ms);
    std::vector<CandleStick> build_at(uint32_t depth, uint64_t resolution_ms, uint64_t current_ts_ms);
    std::vector<CandleStick> build_at(uint32_t depth, uint64_t resolution_ms, uint64_t current_ts_ms, uint64_t last_full_seq_hint);

    // Accessors
    uint64_t last_ts_ms() const;
    uint64_t origin_ms() const;
    const std::vector<CandleTransaction>& transactions() const;

    // Prune in-memory data older than cutoff_ms to cap memory usage.
    // Drops historical transactions and completed candles whose close_time < cutoff_ms.
    // Safe for long-running processes; does not change bucket alignment (origin_ms_ unchanged).
    void prune_older_than_ms(uint64_t cutoff_ms);

  private:
    struct Agg { hft::PriceTick o, h, l, c; uint64_t vol; bool init; };

    // Helpers
    uint64_t bucket_start(uint64_t ts_ms, uint64_t resolution_ms) const;
    uint64_t start_of_seq(uint64_t resolution_ms, uint64_t seq) const;
    uint64_t seq_of_start(uint64_t resolution_ms, uint64_t start_ms) const;
    uint64_t seq_of_ts(uint64_t resolution_ms, uint64_t ts_ms) const;
    void aggregate_range(uint64_t resolution_ms, uint64_t from_ms, uint64_t to_ms,
                         std::unordered_map<uint64_t, Agg> &out) const;
    void build_missing_completed(uint64_t resolution_ms, uint64_t current_ts_ms);
    void build_missing_completed(uint64_t resolution_ms, uint64_t current_ts_ms, uint64_t last_full_seq_hint);
    bool build_partial(uint64_t resolution_ms, uint64_t current_ts_ms, CandleStick &out_partial);
    bool prev_close_before_seq(uint64_t resolution_ms, uint64_t seq, hft::PriceTick &out) const;
    void ensure_completed_covering(uint64_t resolution_ms, uint64_t current_ts_ms,
                                   uint64_t first_seq_needed, uint64_t last_seq_needed,
                                   uint64_t last_full_seq_hint);

    // State
    std::vector<CandleTransaction> transactions_{};
    uint64_t last_ts_ms_{0};
    uint64_t origin_ms_{0};
    bool has_origin_{false};
    struct ResolutionState {
        std::vector<CandleStick> completed;
        CandleStick latest{}; // latest built candle, may be incomplete
        bool has_latest{false};
    };
    // Per-resolution state (key = resolution_ms)
    std::unordered_map<uint64_t, ResolutionState> states_{};
};
