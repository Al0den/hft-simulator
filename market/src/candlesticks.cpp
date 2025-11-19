#include "candlesticks.hpp"

#include <algorithm>
#include <unordered_map>

// Implementations for CandlestickManager

void CandlestickManager::add_transaction_ms(uint64_t ts_ms, hft::PriceTick price, hft::Quantity qty) {
    if (qty == 0) return;
    transactions_.push_back(CandleTransaction{ts_ms, price, qty});
    last_ts_ms_ = ts_ms;
    if (!has_origin_) { origin_ms_ = ts_ms; has_origin_ = true; }
}
 
void CandlestickManager::add_transaction_ns(uint64_t ts_ns, hft::PriceTick price, hft::Quantity qty) {
    add_transaction_ms(ts_ns / 1'000'000ull, price, qty);
}

std::vector<CandleStick> CandlestickManager::build(uint32_t depth, uint64_t resolution_ms) {
    return build_at(depth, resolution_ms, last_ts_ms_);
}

std::vector<CandleStick> CandlestickManager::build_at(uint32_t depth, uint64_t resolution_ms, uint64_t current_ts_ms) {
    std::vector<CandleStick> out;
    if (!has_origin_ || depth == 0 || resolution_ms == 0) return out;

    // Determine window coverage we need among completed candles
    const uint64_t open_start = bucket_start(current_ts_ms, resolution_ms);
    const uint64_t open_seq = seq_of_start(resolution_ms, open_start);
    const uint64_t last_completed_seq = (open_seq > 0 ? open_seq - 1ull : 0ull);

    const uint32_t completed_needed = (depth > 0 ? (depth - 1) : 0);
    if (completed_needed > 0 && last_completed_seq > 0) {
        uint64_t first_needed_seq = (last_completed_seq >= (completed_needed - 1))
                                        ? (last_completed_seq - (completed_needed - 1))
                                        : 1ull;
        ensure_completed_covering(resolution_ms, current_ts_ms, first_needed_seq, last_completed_seq, 0);
    }

    // Build current partial candle
    CandleStick partial{};
    bool has_partial = build_partial(resolution_ms, current_ts_ms, partial);

    // Assemble response: take last `completed_needed` completed + partial
    const auto &done = states_[resolution_ms].completed;
    const uint32_t have_completed = static_cast<uint32_t>(done.size());
    const uint32_t take = std::min(completed_needed, have_completed);
    if (take > 0) {
        out.reserve(static_cast<size_t>(take + (has_partial ? 1u : 0u)));
        for (uint32_t i = have_completed - take; i < have_completed; ++i)
            out.push_back(done[i]);
    }
    if (has_partial && out.size() < depth) out.push_back(partial);
    return out;
}

std::vector<CandleStick> CandlestickManager::build_at(uint32_t depth, uint64_t resolution_ms, uint64_t current_ts_ms, uint64_t last_full_seq_hint) {
    std::vector<CandleStick> out;
    if (!has_origin_ || depth == 0 || resolution_ms == 0) return out;

    // Determine needed completed window bounds
    const uint64_t open_start = bucket_start(current_ts_ms, resolution_ms);
    const uint64_t open_seq = seq_of_start(resolution_ms, open_start);
    const uint64_t last_completed_seq = (open_seq > 0 ? open_seq - 1ull : 0ull);

    const uint32_t completed_needed = (depth > 0 ? (depth - 1) : 0);
    if (completed_needed > 0 && last_completed_seq > 0) {
        uint64_t first_needed_seq = (last_completed_seq >= (completed_needed - 1))
                                        ? (last_completed_seq - (completed_needed - 1))
                                        : 1ull;
        ensure_completed_covering(resolution_ms, current_ts_ms, first_needed_seq, last_completed_seq, last_full_seq_hint);
    }

    CandleStick partial{};
    bool has_partial = build_partial(resolution_ms, current_ts_ms, partial);

    const auto &done = states_[resolution_ms].completed;
    const uint32_t have_completed = static_cast<uint32_t>(done.size());
    const uint32_t take = std::min(completed_needed, have_completed);
    if (take > 0) {
        out.reserve(static_cast<size_t>(take + (has_partial ? 1u : 0u)));
        for (uint32_t i = have_completed - take; i < have_completed; ++i)
            out.push_back(done[i]);
    }
    if (has_partial && out.size() < depth) out.push_back(partial);
    return out;
}

uint64_t CandlestickManager::last_ts_ms() const { return last_ts_ms_; }
uint64_t CandlestickManager::origin_ms() const { return has_origin_ ? origin_ms_ : 0ull; }
const std::vector<CandleTransaction>& CandlestickManager::transactions() const { return transactions_; }

uint64_t CandlestickManager::bucket_start(uint64_t ts_ms, uint64_t resolution_ms) const {
    // Guard against underflow if ts_ms < origin_ms_
    if (!has_origin_)
        return 0ull;
    if (ts_ms <= origin_ms_) return origin_ms_;
    return origin_ms_ + ((ts_ms - origin_ms_) / resolution_ms) * resolution_ms;
}

uint64_t CandlestickManager::start_of_seq(uint64_t resolution_ms, uint64_t seq) const {
    return origin_ms_ + (seq - 1ull) * resolution_ms;
}

uint64_t CandlestickManager::seq_of_start(uint64_t resolution_ms, uint64_t start_ms) const {
    return ((start_ms - origin_ms_) / resolution_ms) + 1ull;
}

uint64_t CandlestickManager::seq_of_ts(uint64_t resolution_ms, uint64_t ts_ms) const {
    return seq_of_start(resolution_ms, bucket_start(ts_ms, resolution_ms));
}

void CandlestickManager::aggregate_range(uint64_t resolution_ms, uint64_t from_ms, uint64_t to_ms,
                                         std::unordered_map<uint64_t, Agg> &out) const {
    // to_ms is exclusive
    for (const auto &tr : transactions_) {
        if (tr.ts_ms < from_ms || tr.ts_ms >= to_ms) continue;
        uint64_t b = bucket_start(tr.ts_ms, resolution_ms);
        auto it = out.find(b);
        if (it == out.end()) {
            out.emplace(b, Agg{tr.price, tr.price, tr.price, tr.price, tr.qty, true});
        } else {
            auto &a = it->second;
            if (!a.init) { a.o = a.h = a.l = a.c = tr.price; a.vol = tr.qty; a.init = true; }
            else {
                if (tr.price > a.h) a.h = tr.price;
                if (tr.price < a.l) a.l = tr.price;
                a.c = tr.price;
                a.vol += tr.qty;
            }
        }
    }
}

void CandlestickManager::prune_older_than_ms(uint64_t cutoff_ms) {
    // Drop historical transactions
    if (!transactions_.empty()) {
        auto it = std::remove_if(transactions_.begin(), transactions_.end(), [&](const CandleTransaction &tr) {
            return tr.ts_ms < cutoff_ms;
        });
        if (it != transactions_.end()) transactions_.erase(it, transactions_.end());
        // Recompute last_ts_ms_
        if (transactions_.empty()) {
            last_ts_ms_ = 0ull;
            // keep origin_ms_ unchanged to preserve bucket alignment when new trades arrive
        } else {
            last_ts_ms_ = transactions_.back().ts_ms;
        }
    }

    // Prune completed candles and latest per resolution
    for (auto &kv : states_) {
        auto &st = kv.second;
        if (!st.completed.empty()) {
            auto itc = std::remove_if(st.completed.begin(), st.completed.end(), [&](const CandleStick &c) {
                return c.close_time < cutoff_ms;
            });
            if (itc != st.completed.end()) st.completed.erase(itc, st.completed.end());
        }
        if (st.has_latest && st.latest.close_time < cutoff_ms) {
            st.has_latest = false;
        }
    }
}

void CandlestickManager::build_missing_completed(uint64_t resolution_ms, uint64_t current_ts_ms) {
    build_missing_completed(resolution_ms, current_ts_ms, 0);
}

void CandlestickManager::build_missing_completed(uint64_t resolution_ms, uint64_t current_ts_ms, uint64_t last_full_seq_hint) {
    if (!has_origin_) return;
    auto &st = states_[resolution_ms];
    auto &done = st.completed;

    const uint64_t open_start = bucket_start(current_ts_ms, resolution_ms);
    const uint64_t open_seq = seq_of_start(resolution_ms, open_start);
    const uint64_t last_completable_seq = (open_seq > 0 ? (open_seq - 1ull) : 0ull);

    // Determine next sequence we are missing as completed
    uint64_t next_seq = 1ull;
    hft::PriceTick prev_close = 0;
    if (!done.empty()) {
        next_seq = done.back().seq + 1ull;
        prev_close = done.back().close;
    }

    // Apply hint if provided to skip ahead
    if (last_full_seq_hint > 0 && next_seq < last_full_seq_hint + 1ull) {
        // Set prev_close to last trade price before start of hinted next bucket
        hft::PriceTick pc = 0;
        if (prev_close_before_seq(resolution_ms, last_full_seq_hint + 1ull, pc)) {
            prev_close = pc;
        }
        next_seq = last_full_seq_hint + 1ull;
    }

    if (next_seq == 0 || next_seq > last_completable_seq) {
        if (st.has_latest && st.latest.seq <= last_completable_seq) st.has_latest = false;
        return;
    }

    // Aggregate trades for [start_of_seq(next_seq), start_of_seq(last_completable_seq) + res)
    const uint64_t range_start = start_of_seq(resolution_ms, next_seq);
    const uint64_t range_end = start_of_seq(resolution_ms, last_completable_seq) + resolution_ms;
    std::unordered_map<uint64_t, Agg> by_bucket;
    by_bucket.reserve(128);
    aggregate_range(resolution_ms, range_start, range_end, by_bucket);

    // Build in order, filling gaps using prev_close
    for (uint64_t seq = next_seq; seq <= last_completable_seq; ++seq) {
        const uint64_t start = start_of_seq(resolution_ms, seq);
        const uint64_t end = start + resolution_ms;
        CandleStick cs{};
        cs.open_time = start;
        cs.close_time = end;
        cs.seq = seq;
        cs.completed = true;
        auto it = by_bucket.find(start);
        if (it == by_bucket.end() || !it->second.init) {
            cs.open = cs.high = cs.low = cs.close = prev_close;
            cs.volume = 0;
        } else {
            const auto &a = it->second;
            cs.open = a.o;
            cs.high = a.h;
            cs.low = a.l;
            cs.close = a.c;
            cs.volume = static_cast<hft::Quantity>(a.vol);
        }
        prev_close = cs.close;
        done.push_back(cs);
    }

    if (st.has_latest && st.latest.seq <= last_completable_seq) st.has_latest = false;
}

bool CandlestickManager::prev_close_before_seq(uint64_t resolution_ms, uint64_t seq, hft::PriceTick &out) const {
    if (!has_origin_) return false;
    const uint64_t cutoff = start_of_seq(resolution_ms, seq); // first ms of the target seq
    bool found = false;
    hft::PriceTick last_px = 0;
    for (const auto &tr : transactions_) {
        if (tr.ts_ms >= cutoff) break; // assume mostly ordered; even if not, we still capture last before cutoff
        last_px = tr.price; found = true;
    }
    if (!found) {
        // fallback: full scan to ensure we didn't miss later out-of-order entries
        for (const auto &tr : transactions_) {
            if (tr.ts_ms < cutoff) { last_px = tr.price; found = true; }
        }
    }
    if (found) out = last_px;
    return found;
}

void CandlestickManager::ensure_completed_covering(uint64_t resolution_ms, uint64_t current_ts_ms,
                                                   uint64_t first_seq_needed, uint64_t last_seq_needed,
                                                   uint64_t /*last_full_seq_hint*/) {
    if (!has_origin_ || last_seq_needed < first_seq_needed) return;
    auto &st = states_[resolution_ms];
    auto &done = st.completed;

    uint64_t have_first = done.empty() ? 0ull : done.front().seq;
    uint64_t have_last = done.empty() ? 0ull : done.back().seq;

    // Backfill earlier range if needed
    if (have_first == 0ull || first_seq_needed < have_first) {
        uint64_t bf_start_seq = first_seq_needed;
        uint64_t bf_end_seq = (have_first == 0ull ? std::min(last_seq_needed, first_seq_needed) : (have_first - 1ull));
        if (bf_start_seq <= bf_end_seq) {
            const uint64_t range_start = start_of_seq(resolution_ms, bf_start_seq);
            const uint64_t range_end = start_of_seq(resolution_ms, bf_end_seq) + resolution_ms;
            std::unordered_map<uint64_t, Agg> by_bucket;
            by_bucket.reserve(128);
            aggregate_range(resolution_ms, range_start, range_end, by_bucket);
            // prev close before bf_start_seq
            hft::PriceTick prev_close = 0;
            (void)prev_close_before_seq(resolution_ms, bf_start_seq, prev_close);
            std::vector<CandleStick> prefix;
            prefix.reserve(static_cast<size_t>(bf_end_seq - bf_start_seq + 1));
            for (uint64_t seq = bf_start_seq; seq <= bf_end_seq; ++seq) {
                const uint64_t start = start_of_seq(resolution_ms, seq);
                const uint64_t end = start + resolution_ms;
                CandleStick cs{}; cs.open_time = start; cs.close_time = end; cs.seq = seq; cs.completed = true;
                auto it = by_bucket.find(start);
                if (it == by_bucket.end() || !it->second.init) {
                    cs.open = cs.high = cs.low = cs.close = prev_close; cs.volume = 0;
                } else { const auto &a = it->second; cs.open = a.o; cs.high = a.h; cs.low = a.l; cs.close = a.c; cs.volume = static_cast<hft::Quantity>(a.vol); }
                prev_close = cs.close;
                prefix.push_back(cs);
            }
            // Prepend
            if (!prefix.empty()) {
                std::vector<CandleStick> merged; merged.reserve(prefix.size() + done.size());
                merged.insert(merged.end(), prefix.begin(), prefix.end());
                merged.insert(merged.end(), done.begin(), done.end());
                done.swap(merged);
                have_first = done.front().seq;
                have_last = done.back().seq;
            }
        }
    }

    // Forward fill newer range if needed
    if (have_last < last_seq_needed) {
        // Ensure matching types for std::max on some platforms (uint64_t vs unsigned long long)
        uint64_t ff_start_seq = std::max<uint64_t>(static_cast<uint64_t>(have_last + 1ull), first_seq_needed);
        uint64_t ff_end_seq = last_seq_needed;
        const uint64_t range_start = start_of_seq(resolution_ms, ff_start_seq);
        const uint64_t range_end = start_of_seq(resolution_ms, ff_end_seq) + resolution_ms;
        std::unordered_map<uint64_t, Agg> by_bucket;
        by_bucket.reserve(128);
        aggregate_range(resolution_ms, range_start, range_end, by_bucket);
        hft::PriceTick prev_close = 0;
        if (!done.empty() && done.back().seq + 1ull == ff_start_seq) prev_close = done.back().close;
        else (void)prev_close_before_seq(resolution_ms, ff_start_seq, prev_close);
        for (uint64_t seq = ff_start_seq; seq <= ff_end_seq; ++seq) {
            const uint64_t start = start_of_seq(resolution_ms, seq);
            const uint64_t end = start + resolution_ms;
            CandleStick cs{}; cs.open_time = start; cs.close_time = end; cs.seq = seq; cs.completed = true;
            auto it = by_bucket.find(start);
            if (it == by_bucket.end() || !it->second.init) { cs.open = cs.high = cs.low = cs.close = prev_close; cs.volume = 0; }
            else { const auto &a = it->second; cs.open = a.o; cs.high = a.h; cs.low = a.l; cs.close = a.c; cs.volume = static_cast<hft::Quantity>(a.vol); }
            prev_close = cs.close;
            done.push_back(cs);
        }
    }

    // Clear stale latest if it belongs to a now-closed bucket
    if (st.has_latest) {
        const uint64_t open_start = bucket_start(current_ts_ms, resolution_ms);
        const uint64_t open_seq = seq_of_start(resolution_ms, open_start);
        const uint64_t last_completable_seq = (open_seq > 0 ? (open_seq - 1ull) : 0ull);
        if (st.latest.seq <= last_completable_seq) st.has_latest = false;
    }
}

bool CandlestickManager::build_partial(uint64_t resolution_ms, uint64_t current_ts_ms, CandleStick &out_partial) {
    if (!has_origin_) return false;
    auto &st = states_[resolution_ms];
    const uint64_t start = bucket_start(current_ts_ms, resolution_ms);
    const uint64_t seq = seq_of_start(resolution_ms, start);
    const uint64_t end = start + resolution_ms;

    // Gather trades in [start, current_ts_ms]
    Agg a{0,0,0,0,0ull,false};
    for (const auto &tr : transactions_) {
        if (tr.ts_ms < start || tr.ts_ms > current_ts_ms) continue;
        if (!a.init) { a.o = a.h = a.l = a.c = tr.price; a.vol = tr.qty; a.init = true; }
        else {
            if (tr.price > a.h) a.h = tr.price;
            if (tr.price < a.l) a.l = tr.price;
            a.c = tr.price;
            a.vol += tr.qty;
        }
    }
    CandleStick cs{};
    cs.open_time = start;
    cs.close_time = end;
    cs.seq = seq;
    cs.completed = false;
    if (!a.init) {
        // No trades in this (unlikely for first bucket), use previous close if available from completed list
        if (!st.completed.empty()) {
            hft::PriceTick pc = st.completed.back().close;
            cs.open = cs.high = cs.low = cs.close = pc;
            cs.volume = 0;
        } else {
            // Nothing to show
            return false;
        }
    } else {
        cs.open = a.o;
        cs.high = a.h;
        cs.low = a.l;
        cs.close = a.c;
        cs.volume = static_cast<hft::Quantity>(a.vol);
    }
    // Store latest partial in state
    st.latest = cs;
    st.has_latest = true;
    out_partial = cs;
    return true;
}
