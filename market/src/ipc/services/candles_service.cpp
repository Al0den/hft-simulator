#include "ipc/services/candles_service.hpp"

#include <algorithm>
#include <string>

namespace ipc::svc {

void CandleService::append_trade(hft::SymbolID sid, hft::Ns ts, hft::PriceTick px, hft::Quantity qty) {
  auto &mgr = mgrs_[sid];
  mgr.add_transaction_ns(ts, px, qty);
}

bool CandleService::empty(hft::SymbolID sid) const {
  auto it = mgrs_.find(sid);
  if (it == mgrs_.end()) return true;
  return it->second.last_ts_ms() == 0;
}

hft::Ns CandleService::last_trade_ts(hft::SymbolID sid) const {
  auto it = mgrs_.find(sid);
  if (it == mgrs_.end()) return 0;
  return static_cast<hft::Ns>(it->second.last_ts_ms() * 1'000'000ull);
}

hft::Ns CandleService::ref_ts(hft::SymbolID sid) const {
  auto it = mgrs_.find(sid);
  if (it == mgrs_.end()) return 0;
  return static_cast<hft::Ns>(it->second.origin_ms() * 1'000'000ull);
}

std::string CandleService::build_candles_payload(
    const std::string& sym,
    uint32_t interval_ms,
    hft::SymbolID sid,
    uint64_t since_ns,
    uint64_t until_ns,
    uint32_t limit,
    const std::function<std::string(hft::PriceTick)>& price_to_str,
    uint64_t last_full_candle_seq) {

  const uint64_t res_ms = static_cast<uint64_t>(interval_ms);
  auto it = mgrs_.find(sid);
  if (it == mgrs_.end() || it->second.origin_ms() == 0) {
    return std::string("{") + "\"sym\":\"" + sym + "\",\"interval_ms\":" +
           std::to_string(static_cast<unsigned long long>(interval_ms)) + ",\"candles\":[]}";
  }
  auto &mgr = it->second;

  uint64_t last_ns = until_ns ? until_ns : static_cast<uint64_t>(mgr.last_ts_ms()) * 1'000'000ull;
  if (last_ns == 0) {
    return std::string("{") + "\"sym\":\"" + sym + "\",\"interval_ms\":" +
           std::to_string(static_cast<unsigned long long>(interval_ms)) + ",\"candles\":[]}";
  }
  const uint64_t origin_ms = mgr.origin_ms();
  const uint64_t last_ms = last_ns / 1'000'000ull;

  // Determine depth from since/until/limit per alignment rules.
  // Preserve documented behavior (align since to first bucket start ≥ since),
  // but ensure we still include the current partial candle when `since` lies
  // inside the currently-open bucket.
  uint32_t depth = 0;
  const uint64_t last_bucket_start = origin_ms + ((last_ms - origin_ms) / res_ms) * res_ms;
  if (since_ns > 0) {
    // Clamp since to not exceed last_ms to avoid empty results when clients pass wall-clock epoch
    // while trades use monotonic timestamps.
    uint64_t since_ms = since_ns / 1'000'000ull;
    if (since_ms > last_ms) since_ms = last_ms;
    const uint64_t aligned_start_ms = origin_ms + ((since_ms <= origin_ms) ? 0ull : ((since_ms - origin_ms + res_ms - 1ull) / res_ms)) * res_ms; // first bucket start >= since_ms
    if (last_bucket_start >= aligned_start_ms) {
      const uint64_t buckets = (last_bucket_start - aligned_start_ms) / res_ms + 1ull;
      depth = static_cast<uint32_t>(buckets);
    } else {
      // Since is beyond the aligned window; include just the current partial.
      // (Due to clamping above, this branch is rare but kept for safety.)
      depth = 1u;
    }
    if (limit > 0 && depth > limit) depth = limit;
  } else {
    depth = (limit > 0) ? limit : 60u;
  }

  std::vector<CandleStick> out = mgr.build_at(depth, res_ms, last_ms, last_full_candle_seq);

  uint64_t origin_start_ns = mgr.origin_ms() ? mgr.origin_ms() * 1'000'000ull : 0ull;
  uint64_t last_full_seq = 0ull;
  uint64_t last_partial_end_ns = 0ull;
  if (!out.empty()) {
    if (origin_start_ns == 0ull) origin_start_ns = out.front().open_time * 1'000'000ull;
    for (auto it = out.rbegin(); it != out.rend(); ++it) {
      if (it->completed) { last_full_seq = it->seq; break; }
    }
    const auto &tail = out.back();
    if (!tail.completed) last_partial_end_ns = tail.close_time * 1'000'000ull;
  }

  // Build JSON payload
  std::string payload; payload.reserve(512);
  payload += '{';
  payload += '"'; payload += "sym"; payload += '"'; payload += ':'; payload += '"'; payload += sym; payload += '"'; payload += ',';
  payload += '"'; payload += "interval_ms"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<unsigned long long>(interval_ms)); payload += ',';
  payload += '"'; payload += "candles"; payload += '"'; payload += ':'; payload += '[';
  bool first = true;
  for (const auto &c : out) {
    if (!first) {
      payload += ',';
    }
    first = false;
    payload += '{';
    payload += '"'; payload += "start_ns"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<unsigned long long>(c.open_time * 1'000'000ull)); payload += ',';
    payload += '"'; payload += "end_ns"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<unsigned long long>(c.close_time * 1'000'000ull)); payload += ',';
    payload += '"'; payload += "seq"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<unsigned long long>(c.seq)); payload += ',';
    payload += '"'; payload += "completed"; payload += '"'; payload += ':'; payload += (c.completed ? "true" : "false"); payload += ',';
    payload += '"'; payload += "open"; payload += '"'; payload += ':'; payload += '"'; payload += price_to_str(c.open); payload += '"'; payload += ',';
    payload += '"'; payload += "high"; payload += '"'; payload += ':'; payload += '"'; payload += price_to_str(c.high); payload += '"'; payload += ',';
    payload += '"'; payload += "low"; payload += '"'; payload += ':'; payload += '"'; payload += price_to_str(c.low); payload += '"'; payload += ',';
    payload += '"'; payload += "close"; payload += '"'; payload += ':'; payload += '"'; payload += price_to_str(c.close); payload += '"'; payload += ',';
    payload += '"'; payload += "volume"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<unsigned long long>(c.volume));
    payload += '}';
  }
  payload += ']';
  payload += ',';
  payload += '"'; payload += "first_start_ns"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<unsigned long long>(origin_start_ns)); payload += ',';
  payload += '"'; payload += "last_full_candle_seq"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<unsigned long long>(last_full_seq)); payload += ',';
  payload += '"'; payload += "last_partial_end_ns"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<unsigned long long>(last_partial_end_ns));
  payload += '}';
  return payload;
}

void CandleService::prune_older_than_ns(uint64_t cutoff_ns) {
  const uint64_t cutoff_ms = cutoff_ns / 1'000'000ull;
  for (auto &kv : mgrs_) {
    kv.second.prune_older_than_ms(cutoff_ms);
  }
}

} // namespace ipc::svc
