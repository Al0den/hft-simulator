// Re-implemented using third-party/json (nlohmann/json)
#include "ipc/json_codec.hpp"

#include <chrono>
#include <ctime>
#include <random>
#include <string>
#include <utility>
#include <vector>

#include <nlohmann/json.hpp>

namespace ipc::json {

using nlohmann::json;

static inline uint32_t parse_uint_flexible(const json& jv) {
    if (jv.is_number_unsigned()) return jv.get<uint32_t>();
    if (jv.is_number_integer()) return static_cast<uint32_t>(jv.get<long long>());
    if (jv.is_string()) {
        const std::string& s = jv.get_ref<const std::string&>();
        uint64_t v = 0; for (char c : s) { if (c < '0' || c > '9') return 0; v = v*10 + static_cast<unsigned>(c - '0'); if (v > 0xFFFFFFFFull) return 0; }
        return static_cast<uint32_t>(v);
    }
    return 0;
}

std::optional<DecodedReq> decode_request(const std::string &line) {
    json j = json::parse(line, nullptr, false);
    if (j.is_discarded() || !j.is_object()) return std::nullopt;

    DecodedReq d{};
    d.type = j.value("type", std::string());
    d.op = j.value("op", std::string());
    d.msg_id = j.value("msg_id", std::string());
    d.ver = j.value("ver", std::string("1.0"));
    d.as = j.value("as", std::string());
    if (d.type.empty() || d.op.empty() || d.msg_id.empty()) return std::nullopt;

    const json* p = nullptr;
    auto it = j.find("payload");
    if (it != j.end() && it->is_object()) p = &(*it);

    if (d.op == "auth.login") {
        d.kind = OpKind::AuthLogin;
    } else if (d.op == "auth.heartbeat") {
        d.kind = OpKind::AuthHeartbeat;
    } else if (d.op == "subs.add") {
        d.kind = OpKind::SubsAdd;
    } else if (d.op == "symbols.list") {
        d.kind = OpKind::SymbolsList;
    } else if (d.op == "book.get") {
        d.kind = OpKind::BookGet;
        if (p) {
            d.book.sym = p->value("sym", std::string());
            if (p->contains("depth")) {
                const json& jv = (*p)["depth"]; if (jv.is_number_integer()) d.book.depth = static_cast<int>(jv.get<long long>());
            }
            d.book.side = p->value("side", std::string("both"));
        }
    } else if (d.op == "order.place") {
        d.kind = OpKind::OrderPlace;
        if (p) {
            d.place.sym = p->value("sym", std::string());
            {
                std::string side = p->value("side", std::string("buy"));
                d.place.buy = (side == "buy");
            }
            d.place.type = p->value("type", std::string());
            d.place.price = p->value("price", std::string());
            if (p->contains("qty")) d.place.qty = parse_uint_flexible((*p)["qty"]);
            d.place.tif = p->value("tif", std::string());
            d.place.client_order_id = p->value("client_order_id", std::string());
        }
    } else if (d.op == "order.cancel") {
        d.kind = OpKind::OrderCancel;
        if (p) {
            d.cancel.order_id = p->value("order_id", std::string());
            d.cancel.client_order_id = p->value("client_order_id", std::string());
        }
    } else if (d.op == "order.list") {
        d.kind = OpKind::OrderList;
    } else if (d.op == "order.history") {
        d.kind = OpKind::OrderHistory;
        if (p) {
            d.history.order_id = p->value("order_id", std::string());
            d.history.client_order_id = p->value("client_order_id", std::string());
        }
    } else if (d.op == "portfolio.get") {
        d.kind = OpKind::PortfolioGet;
    } else if (d.op == "portfolio.add") {
        d.kind = OpKind::PortfolioAdd;
        if (p) {
            d.portfolio_add.user = p->value("user", std::string());
            if (p->contains("tid") && (*p)["tid"].is_number_unsigned()) d.portfolio_add.tid = (*p)["tid"].get<uint64_t>();
            d.portfolio_add.sym = p->value("sym", std::string());
            if (p->contains("qty")) d.portfolio_add.qty = parse_uint_flexible((*p)["qty"]);
        }
    } else if (d.op == "user.info") {
        d.kind = OpKind::UserInfo;
        if (p) {
            d.user_info.user = p->value("user", std::string());
            if (p->contains("tid") && (*p)["tid"].is_number_unsigned()) d.user_info.tid = (*p)["tid"].get<uint64_t>();
        }
    } else if (d.op == "candles.get") {
        d.kind = OpKind::CandlesGet;
        if (p) {
            d.candles.sym = p->value("sym", std::string());
            if (p->contains("interval_ms")) {
                const json& jv = (*p)["interval_ms"]; if (jv.is_number_integer()) d.candles.interval_ms = static_cast<uint32_t>(jv.get<long long>());
            }
            if (p->contains("since_ns")) {
                const json& jv = (*p)["since_ns"]; if (jv.is_number_unsigned()) d.candles.since_ns = jv.get<uint64_t>();
            }
            if (p->contains("until_ns")) {
                const json& jv = (*p)["until_ns"]; if (jv.is_number_unsigned()) d.candles.until_ns = jv.get<uint64_t>();
            }
            if (p->contains("limit")) {
                const json& jv = (*p)["limit"]; if (jv.is_number_integer()) d.candles.limit = static_cast<uint32_t>(jv.get<long long>());
            }
            if (p->contains("last_full_candle_seq")) {
                const json& jv = (*p)["last_full_candle_seq"]; if (jv.is_number_unsigned()) d.candles.last_full_candle_seq = jv.get<uint64_t>();
            }
        }
    } else if (d.op == "admin.symbols.add") {
        d.kind = OpKind::AdminSymbolsAdd;
        if (p) {
            d.ad_add.sym = p->value("sym", std::string());
            d.ad_add.tick = p->value("tick", std::string());
            d.ad_add.min_qty = p->value("min_qty", std::string());
            d.ad_add.lot = p->value("lot", std::string());
            d.ad_add.status = p->value("status", std::string());
            if (p->contains("force")) {
                const json& jv = (*p)["force"]; d.ad_add.force = (jv.is_boolean() ? jv.get<bool>() : true);
            }
        }
    } else if (d.op == "admin.symbols.remove") {
        d.kind = OpKind::AdminSymbolsRemove;
        if (p) {
            d.ad_remove.sym = p->value("sym", std::string());
            d.ad_remove.reason = p->value("reason", std::string());
        }
    } else if (d.op == "admin.symbols.update") {
        d.kind = OpKind::AdminSymbolsUpdate;
        if (p) {
            d.ad_update.sym = p->value("sym", std::string());
            auto sit = p->find("set");
            if (sit != p->end() && sit->is_object()) {
                const json& set = *sit;
                d.ad_update.status = set.value("status", std::string());
                d.ad_update.tick = set.value("tick", std::string());
                d.ad_update.min_qty = set.value("min_qty", std::string());
                d.ad_update.lot = set.value("lot", std::string());
            }
        }
    } else if (d.op == "admin.cash.add") {
        d.kind = OpKind::AdminCashAdd;
        if (p) {
            d.ad_cash.user = p->value("user", std::string());
            if (p->contains("tid") && (*p)["tid"].is_number_unsigned()) d.ad_cash.tid = (*p)["tid"].get<uint64_t>();
            d.ad_cash.amount_subunits = p->value("amount_subunits", std::string());
        }
    } else {
        d.kind = OpKind::Unknown;
    }
    return d;
}

std::string now_rfc3339_ms() {
    using namespace std::chrono;
    auto now = system_clock::now();
    auto ms = duration_cast<milliseconds>(now.time_since_epoch()) % 1000;
    std::time_t tt = system_clock::to_time_t(now);
    std::tm tm{};
#if defined(_WIN32)
    gmtime_s(&tm, &tt);
#else
    gmtime_r(&tt, &tm);
#endif
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ",
                  tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
                  tm.tm_hour, tm.tm_min, tm.tm_sec,
                  static_cast<int>(ms.count()));
    return std::string(buf);
}

std::string gen_msg_id() {
    static std::mt19937_64 rng{std::random_device{}()};
    static std::uniform_int_distribution<uint64_t> dist;
    uint64_t a = dist(rng), b = dist(rng);
    char buf[40];
    std::snprintf(buf, sizeof(buf), "%08x-%04x-%04x-%04x-%012llx",
                  (unsigned)(a & 0xffffffffu), (unsigned)((a >> 32) & 0xffffu),
                  (unsigned)((a >> 48) & 0xffffu), (unsigned)(b & 0xffffu),
                  (unsigned long long)((b >> 16) & 0xFFFFFFFFFFFFull));
    return std::string(buf);
}

std::string jescape(const std::string &in) {
    std::string out;
    out.reserve(in.size() + 8);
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
    return out;
}

static std::string envelope(const std::string &type,
                            const std::string &op,
                            const std::string &corr_id,
                            const std::string &user,
                            const std::string &route,
                            const std::string &payload_json,
                            const std::string &as = std::string()) {
    json e;
    e["ver"] = "1.0";
    e["type"] = type;
    e["msg_id"] = gen_msg_id();
    e["corr_id"] = corr_id;
    e["ts"] = now_rfc3339_ms();
    if (!route.empty()) e["route"] = route;
    e["op"] = op;
    if (!as.empty()) e["as"] = as;
    if (!user.empty()) e["user"] = user;

    json p = json::parse(payload_json, nullptr, false);
    if (p.is_discarded()) p = json::object();
    e["payload"] = std::move(p);
    return e.dump();
}

std::string encode_response(const std::string &op, const std::string &corr_id, const std::string &user, const std::string &payload_json) {
    return envelope("response", op, corr_id, user, "", payload_json);
}

std::string encode_response_as(const std::string &op, const std::string &corr_id, const std::string &user, const std::string &as,
                               const std::string &payload_json) {
    return envelope("response", op, corr_id, user, "", payload_json, as);
}

std::string encode_event(const std::string &op, const std::string &route, const std::string &user, const std::string &corr_id,
                         const std::string &payload_json) {
    return envelope("event", op, corr_id, user, route, payload_json);
}

std::string encode_event_as(const std::string &op, const std::string &route, const std::string &user, const std::string &corr_id,
                            const std::string &as, const std::string &payload_json) {
    return envelope("event", op, corr_id, user, route, payload_json, as);
}

std::string encode_error(const std::string &op, const std::string &corr_id, int code, const std::string &name, const std::string &message,
                         int retry_after_ms) {
    json p;
    p["status"] = "error";
    json er;
    er["code"] = code;
    er["name"] = name;
    if (!message.empty()) er["message"] = message;
    if (retry_after_ms >= 0) er["retry_after_ms"] = retry_after_ms;
    p["error"] = std::move(er);
    return envelope("response", op, corr_id, "", "", p.dump());
}

std::string encode_book_snapshot_payload(const std::string &sym_name, uint64_t seq, const std::string &snapshot_id,
                                         const std::vector<std::pair<hft::PriceTick, hft::Quantity>> &bids,
                                         const std::vector<std::pair<hft::PriceTick, hft::Quantity>> &asks) {
    json s;
    s["sym"] = sym_name;
    s["seq"] = seq;
    s["snapshot_id"] = snapshot_id;
    json jb = json::array();
    for (const auto& [px, qty] : bids) {
        json row = json::array();
        row.push_back(std::to_string(static_cast<long long>(px))); // price as string per spec
        row.push_back(static_cast<unsigned long long>(qty));
        jb.push_back(std::move(row));
    }
    json ja = json::array();
    for (const auto& [px, qty] : asks) {
        json row = json::array();
        row.push_back(std::to_string(static_cast<long long>(px))); // price as string per spec
        row.push_back(static_cast<unsigned long long>(qty));
        ja.push_back(std::move(row));
    }
    s["bids"] = std::move(jb);
    s["asks"] = std::move(ja);
    return s.dump();
}

std::string encode_symbols_list_payload(const std::vector<std::string> &symbols, hft::PriceTick tick, uint32_t min_qty, uint32_t lot,
                                        const std::string &status, uint64_t dir_seq) {
    json s;
    if (dir_seq) s["dir_seq"] = dir_seq;
    json arr = json::array();
    for (const auto& sym : symbols) {
        json o;
        o["sym"] = sym;
        o["tick"] = static_cast<long long>(tick);
        o["min_qty"] = static_cast<unsigned long long>(min_qty);
        o["lot"] = static_cast<unsigned long long>(lot);
        o["status"] = status;
        arr.push_back(std::move(o));
    }
    s["symbols"] = std::move(arr);
    return s.dump();
}

std::string encode_dir_update_payload(const std::string &change, uint64_t dir_seq, const std::string &sym, const std::string &tick,
                                      const std::string &min_qty, const std::string &lot, const std::string &status, bool include_full) {
    json s;
    s["dir_seq"] = dir_seq;
    s["change"] = change;
    json symo;
    symo["sym"] = sym;
    if (include_full) {
        symo["tick"] = tick;
        symo["min_qty"] = min_qty;
        symo["lot"] = lot;
        symo["status"] = status;
    }
    s["symbol"] = std::move(symo);
    return s.dump();
}

} // namespace ipc::json
