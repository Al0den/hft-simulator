#include "ipc/services/order_service.hpp"

namespace ipc::svc {

static inline void jescape(const std::string& in, std::string& out) {
  for (char c : in) {
    switch (c) {
      case '\\': out += "\\\\"; break;
      case '"':  out += "\\\""; break;
      case '\n': out += "\\n";  break;
      case '\r': out += "\\r";  break;
      case '\t': out += "\\t";  break;
      default:    out += c;        break;
    }
  }
}

static inline std::string jstr(const std::string& s) {
  std::string o; o.reserve(s.size()+2); o += '"'; jescape(s, o); o += '"'; return o;
}

std::string OrderService::build_trade_unicast_payload(
    const std::string& sym,
    const std::string& order_id,
    const std::string& trade_id,
    const std::string& price_str,
    unsigned qty,
    const std::string& liquidity) {
  std::string p; p.reserve(192);
  p += '{';
  p += '"'; p += "sym"; p += '"'; p += ':'; p += jstr(sym); p += ',';
  p += '"'; p += "order_id"; p += '"'; p += ':'; p += jstr(order_id); p += ',';
  p += '"'; p += "trade_id"; p += '"'; p += ':'; p += jstr(trade_id); p += ',';
  p += '"'; p += "price"; p += '"'; p += ':'; p += jstr(price_str); p += ',';
  p += '"'; p += "qty"; p += '"'; p += ':'; p += std::to_string(qty); p += ',';
  p += '"'; p += "liquidity"; p += '"'; p += ':'; p += jstr(liquidity);
  p += '}';
  return p;
}

std::string OrderService::build_order_update_payload(
    const std::string& order_id,
    const std::string& status,
    unsigned filled_qty,
    unsigned remain_qty) {
  std::string p; p.reserve(160);
  p += '{';
  p += '"'; p += "order_id"; p += '"'; p += ':'; p += jstr(order_id); p += ',';
  p += '"'; p += "status"; p += '"'; p += ':'; p += jstr(status); p += ',';
  p += '"'; p += "filled_qty"; p += '"'; p += ':'; p += std::to_string(filled_qty); p += ',';
  p += '"'; p += "remain_qty"; p += '"'; p += ':'; p += std::to_string(remain_qty);
  p += '}';
  return p;
}

std::string OrderService::build_order_cancel_unicast_payload(
    const std::string& order_id,
    const std::string& sym,
    const std::string& reason) {
  std::string p; p.reserve(160);
  p += '{';
  p += '"'; p += "order_id"; p += '"'; p += ':'; p += jstr(order_id); p += ',';
  p += '"'; p += "sym"; p += '"'; p += ':'; p += jstr(sym); p += ',';
  p += '"'; p += "status"; p += '"'; p += ':'; p += jstr("cancelled"); p += ',';
  p += '"'; p += "reason"; p += '"'; p += ':'; p += jstr(reason);
  p += '}';
  return p;
}

} // namespace ipc::svc

