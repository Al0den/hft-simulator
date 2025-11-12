// BookService: helpers to build book snapshot payloads with proper price formatting.
#pragma once

#include <functional>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

#include "types.hpp"

namespace ipc::svc {

class BookService {
  public:
    // price_to_str converts integer ticks to display price per symbol config.
    static std::string build_snapshot_payload(const std::string &sym, uint64_t seq, const std::string &snapshot_id,
                                              const std::vector<std::pair<hft::PriceTick, hft::Quantity>> &bids,
                                              const std::vector<std::pair<hft::PriceTick, hft::Quantity>> &asks,
                                              const std::function<std::string(hft::PriceTick)> &price_to_str);
};

} // namespace ipc::svc
