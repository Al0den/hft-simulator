#include "ipc/services/book_service.hpp"

namespace ipc::svc {

std::string BookService::build_snapshot_payload(
    const std::string& sym,
    uint64_t seq,
    const std::string& snapshot_id,
    const std::vector<std::pair<hft::PriceTick, hft::Quantity>>& bids,
    const std::vector<std::pair<hft::PriceTick, hft::Quantity>>& asks,
    const std::function<std::string(hft::PriceTick)>& price_to_str) {

  std::string payload; payload.reserve(512);
  payload += '{';
  payload += '"'; payload += "sym"; payload += '"'; payload += ':'; payload += '"'; payload += sym; payload += '"'; payload += ',';
  payload += '"'; payload += "seq"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<unsigned long long>(seq)); payload += ',';
  payload += '"'; payload += "snapshot_id"; payload += '"'; payload += ':'; payload += '"'; payload += snapshot_id; payload += '"'; payload += ',';
  payload += '"'; payload += "bids"; payload += '"'; payload += ':'; payload += '[';
  for (size_t i = 0; i < bids.size(); ++i) {
    if (i) payload += ',';
    payload += '['; payload += '"'; payload += price_to_str(bids[i].first); payload += '"'; payload += ','; payload += std::to_string(static_cast<unsigned>(bids[i].second)); payload += ']';
  }
  payload += ']'; payload += ',';
  payload += '"'; payload += "asks"; payload += '"'; payload += ':'; payload += '[';
  for (size_t i = 0; i < asks.size(); ++i) {
    if (i) payload += ',';
    payload += '['; payload += '"'; payload += price_to_str(asks[i].first); payload += '"'; payload += ','; payload += std::to_string(static_cast<unsigned>(asks[i].second)); payload += ']';
  }
  payload += ']'; payload += '}';
  return payload;
}

} // namespace ipc::svc

