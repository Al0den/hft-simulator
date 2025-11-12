// Strict envelope-oriented codec helpers for the defined protocol.
#pragma once

#include <optional>
#include <string>
#include <vector>
#include <utility>

#include "msg.hpp"

namespace ipc::json {

// Request op kinds we support
enum class OpKind {
  Unknown,
  AuthLogin,
  AuthHeartbeat,
  SubsAdd,
  SymbolsList,
  BookGet,
  OrderPlace,
  OrderCancel,
  OrderList,
  OrderHistory,
  PortfolioGet,
  PortfolioAdd,
  UserInfo,
  AdminCashAdd,
  CandlesGet,
  AdminSymbolsAdd,
  AdminSymbolsRemove,
  AdminSymbolsUpdate,
};

struct PlaceReq {
  std::string sym;
  bool buy{true};
  std::string type; // limit|ATP (others ignored)
  std::string price; // string per spec; may be empty for market
  uint32_t qty{0};
  std::string tif; // GTC|IOC|FOK
  std::string client_order_id; // optional
};

struct CancelReq {
  std::string order_id;         // prefer order_id
  std::string client_order_id;  // optional alternative
};
struct HistoryReq {
  std::string order_id;         // prefer order_id
  std::string client_order_id;  // optional alternative
};

struct BookGetReq {
  std::string sym;
  int depth{10};
  std::string side; // both|bid|ask
};

struct CandlesGetReq {
  std::string sym;
  uint32_t interval_ms{1000};
  uint64_t since_ns{0}; // optional; 0 means unset
  uint64_t until_ns{0}; // optional; 0 means unset
  uint32_t limit{0};    // optional; 0 means unset
  uint64_t last_full_candle_seq{0}; // optional; 0 means unset
};

// Admin request payloads
struct AdminAddReq {
  std::string sym;
  std::string tick;
  std::string min_qty;
  std::string lot;
  std::string status; // open|halted
  bool force{false};
};

struct AdminRemoveReq {
  std::string sym;
  std::string reason; // optional
};

struct AdminUpdateReq {
  std::string sym;
  // set fields are optional; empty strings mean not provided
  std::string status;
  std::string tick;
  std::string min_qty;
  std::string lot;
};

struct PortfolioGetReq { };

struct PortfolioAddReq {
  std::string user;  // e.g., "u_1001" (optional alternative to tid)
  uint64_t tid{0};   // optional; if 0, try to resolve via user
  std::string sym;   // required
  uint32_t qty{0};   // required; units to add
};

struct UserInfoReq {
  std::string user;  // optional target user (admin contexts)
  uint64_t tid{0};   // optional target tid
};

struct AdminCashAddReq {
  std::string user;  // e.g., "u_1001" (optional)
  uint64_t tid{0};   // optional alternative
  std::string amount_subunits; // integer string, required (e.g., cents)
};

struct DecodedReq {
  std::string ver;
  std::string type;   // should be "request"
  std::string msg_id; // required
  std::string op;     // e.g. order.place
  OpKind kind{OpKind::Unknown};
  std::string as;     // optional: "admin"|"user"

  // op-specific
  PlaceReq place{};
  CancelReq cancel{};
  HistoryReq history{};
  BookGetReq book{};
  CandlesGetReq candles{};
  AdminAddReq ad_add{};
  AdminRemoveReq ad_remove{};
  AdminUpdateReq ad_update{};
  PortfolioGetReq portfolio{};
  PortfolioAddReq portfolio_add{};
  UserInfoReq user_info{};
  AdminCashAddReq ad_cash{};
};

// Parse a single JSON line with envelope; returns nullopt on failure.
std::optional<DecodedReq> decode_request(const std::string& line);

// RFC3339 UTC timestamp with milliseconds, e.g. 2025-09-16T13:37:42.123Z
std::string now_rfc3339_ms();

// Generate a simple unique message id string (uuid-like for sim)
std::string gen_msg_id();

// Envelope encoders. `payload_json` must be a valid JSON object string (without surrounding quotes).
std::string encode_response(const std::string& op,
                            const std::string& corr_id,
                            const std::string& user,
                            const std::string& payload_json);
// Same but echo "as"
std::string encode_response_as(const std::string& op,
                               const std::string& corr_id,
                               const std::string& user,
                               const std::string& as,
                               const std::string& payload_json);

std::string encode_event(const std::string& op,
                         const std::string& route, // "unicast" | "broadcast"
                         const std::string& user,
                         const std::string& corr_id,
                         const std::string& payload_json);
// Same but with explicit "as" (rarely needed; typically empty)
std::string encode_event_as(const std::string& op,
                            const std::string& route,
                            const std::string& user,
                            const std::string& corr_id,
                            const std::string& as,
                            const std::string& payload_json);

std::string encode_error(const std::string& op,
                         const std::string& corr_id,
                         int code,
                         const std::string& name,
                         const std::string& message,
                         int retry_after_ms = -1);

// Small helpers to build JSON payload fragments safely (very limited escaping for strings)
std::string jescape(const std::string& s);
inline std::string jstr(const std::string& s) { return std::string("\"") + jescape(s) + "\""; }

// Utility: encode book snapshot payload per spec
std::string encode_book_snapshot_payload(
    const std::string& sym_name,
    uint64_t seq,
    const std::string& snapshot_id,
    const std::vector<std::pair<hft::PriceTick,hft::Quantity>>& bids,
    const std::vector<std::pair<hft::PriceTick,hft::Quantity>>& asks);

// Utility: encode symbols.list payload
std::string encode_symbols_list_payload(const std::vector<std::string>& symbols,
                                        hft::PriceTick tick,
                                        uint32_t min_qty,
                                        uint32_t lot,
                                        const std::string& status,
                                        uint64_t dir_seq = 0);

// Utility: encode directory update payload
std::string encode_dir_update_payload(const std::string& change, // add|remove|update
                                      uint64_t dir_seq,
                                      const std::string& sym,
                                      const std::string& tick,
                                      const std::string& min_qty,
                                      const std::string& lot,
                                      const std::string& status,
                                      bool include_full=true);

} // namespace ipc::json
