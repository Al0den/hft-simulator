// OrderService helpers: build common order-related JSON payloads
#pragma once

#include <cstdint>
#include <string>

namespace ipc::svc {

class OrderService {
  public:
    static std::string build_trade_unicast_payload(const std::string &sym, const std::string &order_id, const std::string &trade_id,
                                                   const std::string &price_str, unsigned qty, const std::string &liquidity);

    static std::string build_order_update_payload(const std::string &order_id, const std::string &status, unsigned filled_qty, unsigned remain_qty);

    static std::string build_order_cancel_unicast_payload(const std::string &order_id, const std::string &sym, const std::string &reason);
};

} // namespace ipc::svc
