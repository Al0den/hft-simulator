#include "ipc/communications_manager.hpp"

#include "ipc/services/book_service.hpp"
#include "ipc/services/directory_service.hpp"
#include "ipc/services/order_service.hpp"
#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>

namespace ipc {

using namespace hft;

// Provide a wide integer type for cash/quantity products without triggering pedantic
// warnings about GNU extensions. The __extension__ keyword suppresses the warning at the
// declaration site while keeping the resulting alias usable in portable code paths.
#if defined(__SIZEOF_INT128__)
__extension__ typedef __int128 wide_int;
#else
typedef long double wide_int;
#endif

static inline std::string jstr(const std::string &s) { return ipc::json::jstr(s); }

CommunicationsManager::CommunicationsManager(Scheduler &sched, MdPublisher &md, NetModel &net, Engine &default_engine,
                                             const std::string &default_symbol_name)
    : sched_(sched), md_(md), net_(net), default_engine_(&default_engine) {
    // Initialize directory with default symbol.
    // Prefer engine config if it provides tick precision/monetary mapping; otherwise default to tick "1".
    DirSymbol ds{default_symbol_name, "1", "1", "1", "open"};
    if (default_engine.book.config.tick_decimals >= 0 && default_engine.book.config.cash_subunits_per_tick > 0) {
        // Build tick string from engine config: cash_subunits_per_tick / 10^tick_decimals
        int td = default_engine.book.config.tick_decimals;
        int64_t step = default_engine.book.config.cash_subunits_per_tick;
        // Format step as decimal with td places
        int64_t scale = 1;
        for (int i = 0; i < td; ++i) scale *= 10;
        int64_t intpart = step / scale;
        int64_t frac = step % scale;
        std::string frac_str;
        if (td > 0) {
            frac_str.reserve(static_cast<size_t>(td));
            for (int i = 0; i < td; ++i) { frac_str.insert(frac_str.begin(), char('0' + (frac % 10))); frac /= 10; }
        }
        ds.tick = (td == 0) ? std::to_string(static_cast<long long>(intpart))
                             : (std::to_string(static_cast<long long>(intpart)) + "." + frac_str);
    }
    (void)parse_tick(ds.tick, ds.tick_decimals, ds.step_subunits);
    (void)parse_uint32_str(ds.min_qty, ds.min_qty_u32);
    (void)parse_uint32_str(ds.lot, ds.lot_u32);
    dir_[ds.sym] = ds;
    id_to_sym_[default_engine.book.config.id] = ds.sym;
    id_to_engine_[default_engine.book.config.id] = &default_engine;
    // Mirror directory tick into engine config so subsystems (e.g., PnL) know USD subunits per tick.
    default_engine.book.config.tick_decimals = ds.tick_decimals;
    default_engine.book.config.cash_subunits_per_tick = ds.step_subunits;
    // Initialize default SMP policy mirror
    smp_policy_ = default_engine.book.smp_policy;
}

bool CommunicationsManager::start(const std::string &cmd_path, const std::string &md_path, bool enable_logging) {
    if (!cmd_.listen(cmd_path) || !mdc_.listen(md_path))
        return false;
    // Initialize logging to ./logs directory if enabled
    logging_enabled_ = enable_logging;
    if (logging_enabled_) {
        const char* env_dir = std::getenv("HFT_LOG_DIR");
        std::string log_dir = (env_dir && *env_dir) ? std::string(env_dir) : std::string("logs");
        if (logs_.init(log_dir)) {
            logs_.log_market(std::string("LOG_START dir=") + log_dir);
        }
    }

    // Wire MD publisher - we manage deltas after engine drain; nothing needed here.
    md_.on_quote = [&](const Quote & /*q*/) { /* no-op */ };
    md_.on_exec = [&](const ExecReport &e) {
        on_trade_broadcast(e);
        // Unicast to both maker and taker if tracked
        std::string trade_id = std::string("t-") + std::to_string(++trade_seq_);
        on_trade_unicast(e.maker_order_id, trade_id, e, true);
        on_trade_unicast(e.taker_order_id, trade_id, e, false);
    };
    return true;
}

void CommunicationsManager::stop() {
    cmd_.close();
    mdc_.close();
}

Ns CommunicationsManager::now_ns() {
    using clock = std::chrono::steady_clock;
    static const auto t0 = clock::now();
    auto d = clock::now() - t0;
    return static_cast<Ns>(std::chrono::duration_cast<std::chrono::nanoseconds>(d).count());
}

OrderID CommunicationsManager::gen_oid() {
    while (true) {
        OrderID oid = oid_dist_(oid_rng_);
        if (oid == 0)
            continue;
        if (used_oids_.insert(oid).second)
            return oid;
    }
}

Engine *CommunicationsManager::engine_for_symbol_name(const std::string &sym) {
    if (sym == id_to_sym_[default_engine_->book.config.id])
        return default_engine_;
    auto it = engines_.find(sym);
    return it == engines_.end() ? nullptr : it->second.get();
}

Engine *CommunicationsManager::engine_for_symbol_id(SymbolID sid) {
    auto it = id_to_engine_.find(sid);
    if (it != id_to_engine_.end())
        return it->second;
    return default_engine_;
}

void CommunicationsManager::ensure_engine_for(const DirSymbol &ds) {
    if (engines_.count(ds.sym))
        return;
    // New Engine with unique id
    SymbolID sid = 0;
    // Pick next id not used
    sid = static_cast<SymbolID>(id_to_sym_.size() + 1);
    SymbolConfig cfg{};
    cfg.id = sid;
    cfg.name = ds.sym;
    cfg.tick_size = 1;
    cfg.min_price = 0;
    cfg.max_price = 1'000'000'000;
    cfg.tick_decimals = ds.tick_decimals;
    cfg.cash_subunits_per_tick = ds.step_subunits;
    auto e = std::make_unique<Engine>(cfg, &md_);
    // Apply configured SMP policy to new engine
    e->book.smp_policy = smp_policy_;
    id_to_sym_[sid] = ds.sym;
    id_to_engine_[sid] = e.get();
    engines_.emplace(ds.sym, std::move(e));
}

bool CommunicationsManager::parse_tick(const std::string &tick, int &decimals_out, int64_t &step_subunits_out) {
    // Accept forms like "1", "0.1", "0.01", "0.005" etc. Must be > 0
    if (tick.empty())
        return false;
    int decimals = 0;
    int64_t intpart = 0;
    int64_t frac = 0;
    bool seen_dot = false;
    for (char c : tick) {
        if (c == '.') {
            if (seen_dot)
                return false;
            seen_dot = true;
            continue;
        }
        if (c < '0' || c > '9')
            return false;
        int d = c - '0';
        if (!seen_dot) {
            intpart = intpart * 10 + d;
        } else {
            frac = frac * 10 + d;
            decimals++;
        }
    }
    // Remove trailing zeros in frac, but keep decimals to define scale
    // We define scale as 10^decimals; step_subunits = intpart*scale + frac
    int64_t scale = 1;
    for (int i = 0; i < decimals; i++)
        scale *= 10;
    int64_t step = intpart * scale + frac;
    if (step <= 0)
        return false;
    decimals_out = decimals;
    step_subunits_out = step;
    return true;
}

bool CommunicationsManager::parse_uint32_str(const std::string &s, uint32_t &out) {
    if (s.empty())
        return false;
    uint64_t v = 0;
    for (char c : s) {
        if (c < '0' || c > '9')
            return false;
        unsigned digit = static_cast<unsigned>(c - '0');
        v = v * 10ull + static_cast<uint64_t>(digit);
        if (v > 0xFFFFFFFFull)
            return false;
    }
    if (v == 0)
        return false; // must be > 0 per spec
    out = static_cast<uint32_t>(v);
    return true;
}

bool CommunicationsManager::price_string_to_ticks(const std::string &price_str, const DirSymbol &ds, PriceTick &out_ticks) {
    // Convert a decimal price string to integer ticks based on ds.tick_decimals and ds.step_subunits
    if (price_str.empty())
        return false;
    int decimals = 0;
    int64_t intpart = 0;
    int64_t frac = 0;
    bool seen_dot = false;
    for (char c : price_str) {
        if (c == '.') {
            if (seen_dot)
                return false;
            seen_dot = true;
            continue;
        }
        if (c < '0' || c > '9')
            return false;
        int d = c - '0';
        if (!seen_dot)
            intpart = intpart * 10 + d;
        else {
            frac = frac * 10 + d;
            decimals++;
        }
        if (decimals > ds.tick_decimals)
            return false; // too precise
    }
    int64_t scale = 1;
    for (int i = 0; i < ds.tick_decimals; i++)
        scale *= 10;
    // align frac to ds.tick_decimals by padding
    for (int i = decimals; i < ds.tick_decimals; ++i)
        frac *= 10;
    int64_t price_units = intpart * scale + frac;
    if (price_units < 0)
        return false;
    if (price_units % ds.step_subunits != 0)
        return false;
    out_ticks = static_cast<PriceTick>(price_units / ds.step_subunits);
    return true;
}

std::string CommunicationsManager::ticks_to_price_string(PriceTick ticks, const DirSymbol &ds) {
    int64_t scale = 1;
    for (int i = 0; i < ds.tick_decimals; i++)
        scale *= 10;
    int64_t units = static_cast<int64_t>(ticks) * ds.step_subunits;
    int64_t intpart = units / scale;
    int64_t frac = units % scale;
    if (ds.tick_decimals == 0)
        return std::to_string(intpart);
    // Format with leading zeros in fractional part
    std::string frac_str;
    frac_str.reserve(static_cast<size_t>(ds.tick_decimals));
    for (int i = 0; i < ds.tick_decimals; i++) {
        frac_str.insert(frac_str.begin(), char('0' + (frac % 10)));
        frac /= 10;
    }
    // Remove trailing zeros that exceed actual tick resolution? Keep full decimals for stability
    return std::to_string(intpart) + "." + frac_str;
}

void CommunicationsManager::on_trade_broadcast(const ExecReport &e) {
    // Append to per-symbol transaction history for candlesticks
    candles_.append_trade(e.sym, e.ts, e.px, e.qty);

    std::string sym_name = id_to_sym_.count(e.sym) ? id_to_sym_[e.sym] : std::string("?");
    // Format price using directory tick if known; fallback to raw ticks
    std::string px_str;
    auto dit = dir_.find(sym_name);
    if (dit != dir_.end())
        px_str = ticks_to_price_string(e.px, dit->second);
    else
        px_str = std::to_string(static_cast<long long>(e.px));

    std::string payload;
    payload.reserve(160);
    payload += '{';
    payload += '"';
    payload += "sym";
    payload += '"';
    payload += ':';
    payload += jstr(sym_name);
    payload += ',';
    payload += '"';
    payload += "trade_id";
    payload += '"';
    payload += ':';
    payload += jstr(std::string("t-") + std::to_string(trade_seq_ + 1));
    payload += ',';
    payload += '"';
    payload += "price";
    payload += '"';
    payload += ':';
    payload += '"';
    payload += px_str;
    payload += '"';
    payload += ',';
    payload += '"';
    payload += "ts_ns";
    payload += '"';
    payload += ':';
    payload += std::to_string(static_cast<unsigned long long>(e.ts));
    payload += ',';
    payload += '"';
    payload += "qty";
    payload += '"';
    payload += ':';
    payload += std::to_string(static_cast<unsigned>(e.qty));
    payload += ',';
    payload += '"';
    payload += "side";
    payload += '"';
    payload += ':';
    payload += jstr(e.taker_is_buy ? std::string("buyerAggressor") : std::string("sellerAggressor"));
    payload += '}';
    auto out = ipc::json::encode_event("trade.print", "broadcast", "", "", payload);
    send_broadcast(out);

    // Also publish a rich TRANSACTION event with full details for downstream consumers
    std::string ptxn;
    ptxn.reserve(240);
    ptxn += '{';
    ptxn += '"'; ptxn += "sym"; ptxn += '"'; ptxn += ':'; ptxn += jstr(sym_name); ptxn += ',';
    ptxn += '"'; ptxn += "ts_ns"; ptxn += '"'; ptxn += ':'; ptxn += std::to_string(static_cast<unsigned long long>(e.ts)); ptxn += ',';
    ptxn += '"'; ptxn += "trade_id"; ptxn += '"'; ptxn += ':'; ptxn += jstr(std::string("t-") + std::to_string(trade_seq_ + 1)); ptxn += ',';
    ptxn += '"'; ptxn += "price"; ptxn += '"'; ptxn += ':'; ptxn += '"'; ptxn += px_str; ptxn += '"'; ptxn += ',';
    ptxn += '"'; ptxn += "qty"; ptxn += '"'; ptxn += ':'; ptxn += std::to_string(static_cast<unsigned>(e.qty)); ptxn += ',';
    ptxn += '"'; ptxn += "maker_is_buy"; ptxn += '"'; ptxn += ':'; ptxn += (e.maker_is_buy ? "true" : "false"); ptxn += ',';
    ptxn += '"'; ptxn += "taker_is_buy"; ptxn += '"'; ptxn += ':'; ptxn += (e.taker_is_buy ? "true" : "false"); ptxn += ',';
    ptxn += '"'; ptxn += "maker_order_id"; ptxn += '"'; ptxn += ':'; ptxn += jstr(std::to_string(static_cast<unsigned long long>(e.maker_order_id))); ptxn += ',';
    ptxn += '"'; ptxn += "taker_order_id"; ptxn += '"'; ptxn += ':'; ptxn += jstr(std::to_string(static_cast<unsigned long long>(e.taker_order_id)));
    ptxn += '}';
    auto txnev = ipc::json::encode_event("TRANSACTION", "broadcast", "", "", ptxn);
    send_broadcast(txnev);
    logs_.log_market(std::string("TRADE_PRINT sym=") + sym_name + " px=" + px_str + " qty=" + std::to_string(static_cast<unsigned>(e.qty)));

    // Persist trade to CSV for long-running processes (ts_ns,sym,price,qty,maker_is_buy,taker_is_buy,maker_oid,taker_oid)
    if (logging_enabled_) {
        std::string line;
        line.reserve(128);
        line += std::to_string(static_cast<unsigned long long>(e.ts));
        line += ','; line += sym_name;
        line += ','; line += '"'; line += px_str; line += '"';
        line += ','; line += std::to_string(static_cast<unsigned>(e.qty));
        line += ','; line += (e.maker_is_buy ? "true" : "false");
        line += ','; line += (e.taker_is_buy ? "true" : "false");
        line += ','; line += std::to_string(static_cast<unsigned long long>(e.maker_order_id));
        line += ','; line += std::to_string(static_cast<unsigned long long>(e.taker_order_id));
        logs_.log_trade_csv(line);
    }
}

void CommunicationsManager::on_trade_unicast(OrderID oid, const std::string &trade_id, const ExecReport &e, bool is_maker) {
    auto it = orders_.find(oid);
    if (it == orders_.end())
        return;
    auto &st = it->second;
    const hft::TraderID trader_id = st.tid;
    st.filled += e.qty;
    st.last_fill_px = e.px; // record last actual fill price
    const uint32_t remain = (st.qty > st.filled ? st.qty - st.filled : 0);

    // Adjust account cash and release reservations proportional to fill
    auto &acct = accounts_[st.tid];
    // Determine cash delta in subunits
    std::string sym_name = st.sym;
    auto dit = dir_.find(sym_name);
    int64_t sub_per_tick = 1;
    if (dit != dir_.end()) sub_per_tick = dit->second.step_subunits;
    const int64_t fill_cash = static_cast<int64_t>(e.qty) * static_cast<int64_t>(e.px) * sub_per_tick;
    if (st.buy) {
        acct.cash_subunits -= fill_cash;
        // Release reserved cash for filled portion
        if (st.reserved_cash_per_unit > 0 && st.reserved_qty > 0) {
            int64_t rel = static_cast<int64_t>(std::min<uint32_t>(st.reserved_qty, e.qty)) * st.reserved_cash_per_unit;
            acct.reserved_cash_subunits = (acct.reserved_cash_subunits >= rel) ? (acct.reserved_cash_subunits - rel) : 0;
            st.reserved_qty -= std::min<uint32_t>(st.reserved_qty, e.qty);
        }
    } else {
        acct.cash_subunits += fill_cash;
        // Release reserved position for filled portion
        if (st.reserved_qty > 0) {
            hft::Quantity r = std::min<uint32_t>(st.reserved_qty, e.qty);
            auto &rp = reserved_pos_[st.tid][e.sym];
            rp = (rp >= r) ? (rp - r) : 0;
            st.reserved_qty -= r;
        }
    }

    // Format price using directory tick if known; fallback to raw ticks
    std::string px_str;
    auto dit2 = dir_.find(st.sym);
    if (dit2 != dir_.end())
        px_str = ticks_to_price_string(e.px, dit2->second);
    else
        px_str = std::to_string(static_cast<long long>(e.px));

    std::string p2 =
        ipc::svc::OrderService::build_trade_unicast_payload(st.sym, std::to_string(static_cast<unsigned long long>(oid)), trade_id, px_str,
                                                            static_cast<unsigned>(e.qty), is_maker ? std::string("maker") : std::string("taker"));
    if (st.fd >= 0) {
        auto out1 = ipc::json::encode_event("trade", "unicast", sessions_[st.fd].user, "", p2);
        send_event_unicast(st.fd, out1);
        logs_.log_market(std::string("TRADE order_id=") + std::to_string(static_cast<unsigned long long>(oid)) +
                         " side=" + (is_maker ? "maker" : "taker") + " px=" + px_str + " qty=" + std::to_string(static_cast<unsigned>(e.qty)));
    }

    std::string status = remain == 0 ? std::string("filled") : (st.filled > 0 ? std::string("partially_filled") : std::string("working"));
    std::string p3 = ipc::svc::OrderService::build_order_update_payload(std::to_string(static_cast<unsigned long long>(oid)), status,
                                                                        static_cast<unsigned>(st.filled), static_cast<unsigned>(remain));
    if (st.fd >= 0) {
        auto out2 = ipc::json::encode_event("order.update", "unicast", sessions_[st.fd].user, st.corr_id, p3);
        send_event_unicast(st.fd, out2);
        logs_.log_market(std::string("ORDER_UPDATE order_id=") + std::to_string(static_cast<unsigned long long>(oid)) + " status=" + status +
                         " filled=" + std::to_string(static_cast<unsigned>(st.filled)) + " remain=" + std::to_string(static_cast<unsigned>(remain)));
    }
    // If fully filled, stop tracking this order so it no longer appears in order.list
    if (remain == 0) {
        if (!st.client_order_id.empty()) {
            auto itcid = by_client_id_.find(st.client_order_id);
            if (itcid != by_client_id_.end() && itcid->second == oid)
                by_client_id_.erase(itcid);
        }
        // Persist into history as filled
        st.status = "filled";
        // For ATP orders, store the actual filled price in history
        if (st.type == "ATP" && st.last_fill_px != 0) {
            st.px = st.last_fill_px;
        }
        // Release any residual reservations
        if (st.buy && st.reserved_qty > 0 && st.reserved_cash_per_unit > 0) {
            int64_t left = static_cast<int64_t>(st.reserved_qty) * st.reserved_cash_per_unit;
            accounts_[st.tid].reserved_cash_subunits = (accounts_[st.tid].reserved_cash_subunits >= left) ? (accounts_[st.tid].reserved_cash_subunits - left) : 0;
            st.reserved_qty = 0;
        }
        if (!st.buy && st.reserved_qty > 0) {
            auto &rp = reserved_pos_[st.tid][e.sym];
            rp = (rp >= st.reserved_qty) ? (rp - st.reserved_qty) : 0;
            st.reserved_qty = 0;
        }
        orders_history_[oid] = st;
        if (!st.client_order_id.empty()) hist_by_client_id_[st.client_order_id] = oid;
        orders_.erase(it);
    }
    emit_portfolio_snapshot(trader_id);
}

void CommunicationsManager::cancel_all_for_symbol(const std::string &sym, const std::string &reason) {
    for (auto it = orders_.begin(); it != orders_.end();) {
        if (it->second.sym == sym) {
            auto &st = it->second;
            std::string pu =
                ipc::svc::OrderService::build_order_cancel_unicast_payload(std::to_string(static_cast<unsigned long long>(st.oid)), st.sym, reason);
            if (st.fd >= 0) {
                auto out3 = ipc::json::encode_event("order.update", "unicast", sessions_[st.fd].user, st.corr_id, pu);
                send_event_unicast(st.fd, out3);
                logs_.log_market(std::string("ORDER_UPDATE order_id=") + std::to_string(static_cast<unsigned long long>(st.oid)) +
                                 " status=cancelled reason=" + reason);
            }
            // Persist cancellation into history
            st.status = "cancelled";
            if (st.type == "ATP" && st.last_fill_px != 0) {
                st.px = st.last_fill_px;
            }
            orders_history_[st.oid] = st;
            if (!st.client_order_id.empty()) hist_by_client_id_[st.client_order_id] = st.oid;
            it = orders_.erase(it);
        } else
            ++it;
    }
}

std::string CommunicationsManager::build_portfolio_payload(hft::TraderID tid) {
    auto acct_it = accounts_.find(tid);
    int64_t cash = (acct_it != accounts_.end()) ? acct_it->second.cash_subunits : 0;
    int64_t reserved_cash = (acct_it != accounts_.end()) ? acct_it->second.reserved_cash_subunits : 0;
    std::string arr;
    arr.reserve(128);
    arr += '[';
    bool first = true;
    auto emit_pos = [&](hft::Engine *eng) {
        if (!eng)
            return;
        const auto sid = eng->book.config.id;
        const std::string &sym = id_to_sym_.count(sid) ? id_to_sym_[sid] : std::string("?");
        hft::Quantity pos = 0;
        if (auto it = eng->pnls.by_trader.find(tid); it != eng->pnls.by_trader.end())
            pos = it->second.pos;
        hft::Quantity resv = 0;
        if (auto itrp = reserved_pos_.find(tid); itrp != reserved_pos_.end()) {
            auto it2 = itrp->second.find(sid);
            if (it2 != itrp->second.end())
                resv = it2->second;
        }
        if (pos == 0 && resv == 0)
            return;
        if (!first)
            arr += ',';
        first = false;
        arr += '{';
        arr += '"'; arr += "sym"; arr += '"'; arr += ':'; arr += jstr(sym); arr += ',';
        arr += '"'; arr += "qty"; arr += '"'; arr += ':'; arr += std::to_string(static_cast<unsigned>(pos)); arr += ',';
        arr += '"'; arr += "reserved_qty"; arr += '"'; arr += ':'; arr += std::to_string(static_cast<unsigned>(resv));
        arr += '}';
    };
    emit_pos(default_engine_);
    for (auto &kv : engines_)
        emit_pos(kv.second.get());
    arr += ']';

    std::string payload;
    payload.reserve(arr.size() + 80);
    payload += '{';
    payload += '"'; payload += "cash_subunits"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<long long>(cash)); payload += ',';
    payload += '"'; payload += "reserved_cash_subunits"; payload += '"'; payload += ':'; payload += std::to_string(static_cast<long long>(reserved_cash)); payload += ',';
    payload += '"'; payload += "positions"; payload += '"'; payload += ':'; payload += arr;
    payload += '}';
    return payload;
}

void CommunicationsManager::emit_portfolio_snapshot(hft::TraderID tid) {
    if (tid == 0)
        return;
    const std::string payload = build_portfolio_payload(tid);
    const std::string user = std::string("u_") + std::to_string(static_cast<unsigned long long>(tid));
    auto evt = ipc::json::encode_event("portfolio.snapshot", "unicast", user, "", payload);
    for (const auto &kv : sessions_) {
        if (kv.second.tid == tid) {
            send_event_unicast(kv.first, evt);
        }
    }
}

void CommunicationsManager::pump_once(int poll_timeout_ms) {
    auto ensure_drained_before_view = [&]() {
        // Make sure engine state (fills/book) is up-to-date before answering view queries
        drain_scheduler();
    };
    // 1) Handle requests
    for (auto &msg : cmd_.poll_once(poll_timeout_ms)) {
        auto req = ipc::json::decode_request(msg.line);
        logs_.log_comms_in(msg.fd, msg.line);
        if (!req) {
            send_response(msg.fd, ipc::json::encode_error("unknown", "", 400, "BAD_REQUEST", "Malformed JSON"));
            continue;
        }
        auto ensure_auth = [&](const std::string &op) -> bool {
            if (req->kind == ipc::json::OpKind::AuthLogin)
                return true;
            if (sessions_.find(msg.fd) == sessions_.end()) {
                send_response(msg.fd, ipc::json::encode_error(op, req->msg_id, 401, "AUTH_REQUIRED", "Login first"));
                return false;
            }
            return true;
        };

        switch (req->kind) {
        case ipc::json::OpKind::AuthLogin: {
            Session s;
            s.tid = next_tid_++;
            s.user = std::string("u_") + std::to_string(static_cast<unsigned long long>(s.tid));
            s.session = std::string("s_") + std::to_string(static_cast<unsigned long long>(s.tid));
            sessions_[msg.fd] = s;
            // Initialize default cash balance for new users: always 1000 USD, in cents
            if (accounts_.find(s.tid) == accounts_.end()) {
                const int64_t cents = 100; // fixed cents scale
                accounts_[s.tid].cash_subunits = 1000 * cents; // 1000.00 USD
            }
            std::string p;
            p.reserve(160);
            p += '{';
            p += '"';
            p += "status";
            p += '"';
            p += ':';
            p += '"';
            p += "ok";
            p += '"';
            p += ',';
            p += '"';
            p += "user";
            p += '"';
            p += ':';
            p += jstr(s.user);
            p += ',';
            p += '"';
            p += "session";
            p += '"';
            p += ':';
            p += jstr(s.session);
            p += ',';
            p += '"';
            p += "expires_in_ms";
            p += '"';
            p += ':';
            p += std::to_string(3600000);
            p += '}';
            send_response(msg.fd, ipc::json::encode_response_as("auth.login", req->msg_id, s.user, req->as, p));
            logs_.log_market("AUTH_LOGIN user=" + s.user);
        } break;

        case ipc::json::OpKind::AuthHeartbeat: {
            if (!ensure_auth("auth.heartbeat"))
                break;
            std::string p;
            p.reserve(64);
            p += '{';
            p += '"';
            p += "server_time";
            p += '"';
            p += ':';
            p += jstr(ipc::json::now_rfc3339_ms());
            p += '}';
            send_response(msg.fd, ipc::json::encode_response_as("auth.pong", req->msg_id, sessions_[msg.fd].user, req->as, p));
        } break;

        case ipc::json::OpKind::SymbolsList: {
            if (!ensure_auth("symbols.list"))
                break;
            std::string payload = ipc::svc::DirectoryService::build_symbols_list_payload(dir_seq_, dir_);
            send_response(msg.fd, ipc::json::encode_response_as("symbols.list", req->msg_id, sessions_[msg.fd].user, req->as, payload));
        } break;

        case ipc::json::OpKind::BookGet: {
            // Ensure any newly scheduled orders/fills are processed before snapshot
            ensure_drained_before_view();
            if (!ensure_auth("book.get"))
                break;
            if (!dir_.count(req->book.sym)) {
                send_response(msg.fd, ipc::json::encode_error("book.get", req->msg_id, 404, "NOT_FOUND", "Unknown symbol"));
                break;
            }
            const int depth = std::max(1, req->book.depth);
            Engine *peng = engine_for_symbol_name(req->book.sym);
            if (!peng) {
                send_response(msg.fd, ipc::json::encode_error("book.get", req->msg_id, 404, "NOT_FOUND", "Unknown symbol"));
                break;
            }
            auto collect_side = [&](const Side &s, bool bid) {
                std::vector<std::pair<PriceTick, Quantity>> v;
                v.reserve(s.levels.size());
                for (const auto &kv : s.levels) {
                    const auto &lvl = kv.second;
                    v.emplace_back(lvl.price, lvl.total_quantity);
                }
                std::sort(v.begin(), v.end(), [&](const auto &a, const auto &b) { return bid ? a.first > b.first : a.first < b.first; });
                if ((int)v.size() > depth)
                    v.resize(static_cast<size_t>(depth));
                return v;
            };
            auto bids = collect_side(peng->book.bids, true);
            auto asks = collect_side(peng->book.asks, false);
            uint64_t seq = 0;
            auto itbs = book_seq_by_sym_.find(peng->book.config.id);
            if (itbs != book_seq_by_sym_.end())
                seq = itbs->second;
            const DirSymbol &ds = dir_[req->book.sym];
            auto price_to_str = [&](PriceTick px) { return ticks_to_price_string(px, ds); };
            std::string payload = ipc::svc::BookService::build_snapshot_payload(req->book.sym, seq, snapshot_id_, bids, asks, price_to_str);
            send_response(msg.fd, ipc::json::encode_response_as("book.get", req->msg_id, sessions_[msg.fd].user, req->as, payload));
        } break;

        case ipc::json::OpKind::CandlesGet: {
            // Ensure engine is up-to-date before computing candles
            ensure_drained_before_view();
            if (!ensure_auth("candles.get"))
                break;
            if (!dir_.count(req->candles.sym)) {
                send_response(msg.fd, ipc::json::encode_error("candles.get", req->msg_id, 404, "NOT_FOUND", "Unknown symbol"));
                break;
            }
            Engine *peng = engine_for_symbol_name(req->candles.sym);
            if (!peng) {
                send_response(msg.fd, ipc::json::encode_error("candles.get", req->msg_id, 404, "NOT_FOUND", "Unknown symbol"));
                break;
            }
            const SymbolID sid = peng->book.config.id;
            const auto itv_ms = req->candles.interval_ms ? req->candles.interval_ms : 1000u;
            if (itv_ms == 0) {
                send_response(msg.fd, ipc::json::encode_error("candles.get", req->msg_id, 400, "BAD_REQUEST", "interval_ms must be > 0"));
                break;
            }
            uint64_t since = req->candles.since_ns;
            uint64_t until = req->candles.until_ns;
            if (until == 0) {
                const uint64_t last_trade = candles_.last_trade_ts(sid);
                const uint64_t now = now_ns();
                until = (now > last_trade) ? now : last_trade;
            }
            // Clamp since to retention window to avoid rebuilding arbitrarily old candles
            static const uint64_t kRetentionMs = 60ull * 60ull * 1000ull; // 1 hour
            if (until > 0 && since > 0) {
                const uint64_t cutoff_ns = (until > kRetentionMs * 1'000'000ull) ? (until - kRetentionMs * 1'000'000ull) : 0ull;
                if (since < cutoff_ns) since = cutoff_ns;
            }
            if (since > until) since = until;
            // Debug logging to help diagnose empty results
            logs_.log_market(std::string("CANDLES_GET req sym=") + req->candles.sym +
                             " sid=" + std::to_string(static_cast<unsigned long long>(sid)) +
                             " interval_ms=" + std::to_string(static_cast<unsigned long long>(itv_ms)) +
                             " since_ns=" + std::to_string(static_cast<unsigned long long>(since)) +
                             " until_ns=" + std::to_string(static_cast<unsigned long long>(until)) +
                             " limit=" + std::to_string(static_cast<unsigned long long>(req->candles.limit)) +
                             " last_full_seq_hint=" + std::to_string(static_cast<unsigned long long>(req->candles.last_full_candle_seq)) +
                             " svc_last_trade_ts=" + std::to_string(static_cast<unsigned long long>(candles_.last_trade_ts(sid))) +
                             " svc_ref_ts=" + std::to_string(static_cast<unsigned long long>(candles_.ref_ts(sid))));
            const DirSymbol &ds = dir_[req->candles.sym];
            auto price_to_str = [&](PriceTick px) { return ticks_to_price_string(px, ds); };
            std::string payload = candles_.build_candles_payload(req->candles.sym, itv_ms, sid, since, until, req->candles.limit, price_to_str,
                                                                 req->candles.last_full_candle_seq);
            if (payload.find("\"candles\":[]") != std::string::npos) {
                logs_.log_market(std::string("CANDLES_GET empty result for sym=") + req->candles.sym +
                                 " (no trades or out-of-range since/until)");
            }
            send_response(msg.fd, ipc::json::encode_response_as("candles.get", req->msg_id, sessions_[msg.fd].user, req->as, payload));
        } break;

        case ipc::json::OpKind::SubsAdd: {
            if (!ensure_auth("subs.add"))
                break;
            std::string p = std::string("{") + "\"status\":\"ok\"" + "}";
            send_response(msg.fd, ipc::json::encode_response_as("subs.add", req->msg_id, sessions_[msg.fd].user, req->as, p));
        } break;

        case ipc::json::OpKind::OrderPlace: {
            if (!ensure_auth("order.place"))
                break;
            if (!dir_.count(req->place.sym)) {
                send_response(msg.fd, ipc::json::encode_error("order.place", req->msg_id, 404, "NOT_FOUND", "Unknown symbol"));
                break;
            }
            if (dir_[req->place.sym].status == "halted") {
                send_response(msg.fd, ipc::json::encode_error("order.place", req->msg_id, 403, "HALTED", "Symbol halted"));
                break;
            }
            Engine *peng = engine_for_symbol_name(req->place.sym);
            if (!peng) {
                send_response(msg.fd, ipc::json::encode_error("order.place", req->msg_id, 404, "NOT_FOUND", "Unknown symbol"));
                break;
            }
            // Normalize and validate order parameters against directory
            const DirSymbol &ds = dir_[req->place.sym];
            PriceTick px_ticks{};
            const bool is_atp = (req->place.type == "ATP" || req->place.type == "atp");
            if (is_atp) {
                // Derive price from current opposite best price (top-of-book)
                const auto &book = peng->book;
                const auto &opp = req->place.buy ? book.asks : book.bids;
                if (!opp.has_levels) {
                    send_response(msg.fd, ipc::json::encode_error("order.place", req->msg_id, 400, "NO_LIQUIDITY", "ATP requires opposite quote at top-of-book"));
                    break;
                }
                px_ticks = opp.best_price;
            } else {
                if (!price_string_to_ticks(req->place.price, ds, px_ticks)) {
                    send_response(msg.fd, ipc::json::encode_error("order.place", req->msg_id, 400, "INVALID_TICK", "Price not aligned to tick"));
                    break;
                }
            }
            uint32_t qty_u32 = static_cast<uint32_t>(req->place.qty);
            if (qty_u32 < ds.min_qty_u32 || (qty_u32 % ds.lot_u32) != 0) {
                send_response(msg.fd, ipc::json::encode_error("order.place", req->msg_id, 400, "BAD_REQUEST", "Quantity violates min/lot"));
                break;
            }

            NewOrder neo{};
            neo.order_id = gen_oid();
            neo.trader_id = sessions_[msg.fd].tid;
            neo.symbol = peng->book.config.id;
            neo.buy = req->place.buy;
            neo.px = px_ticks;
            neo.qty = static_cast<Quantity>(qty_u32);
            const bool is_ioc = (req->place.tif == "IOC" || req->place.tif == "ioc");
            const bool is_fok = (req->place.tif == "FOK" || req->place.tif == "fok");
            neo.ioc = is_ioc; // true IOC only; FOK handled via pre-check below
            neo.post_only = false;

            // Pre-trade risk checks: cash and position, plus reservations for resting orders
            auto &acct = accounts_[neo.trader_id];
            const auto &cfg = peng->book.config;
            const int64_t cash_per_unit = static_cast<int64_t>(neo.px) * static_cast<int64_t>(cfg.cash_subunits_per_tick);
            auto get_live_pos = [&](hft::TraderID tid)->hft::Quantity{
                return peng->pnls.by_trader[tid].pos;
            };
            auto get_reserved_pos = [&](hft::TraderID tid)->hft::Quantity{
                auto it = reserved_pos_.find(tid);
                if (it == reserved_pos_.end()) return 0;
                auto it2 = it->second.find(cfg.id);
                return (it2 == it->second.end()) ? 0 : it2->second;
            };
            auto avail_cash = [&]() -> wide_int {
                return static_cast<wide_int>(acct.cash_subunits) - static_cast<wide_int>(acct.reserved_cash_subunits);
            };
            auto need_cash = [&]() -> wide_int {
                return static_cast<wide_int>(neo.qty) * static_cast<wide_int>(cash_per_unit);
            };
            if (!neo.buy) {
                // Enforce no short sell beyond available (live - reserved)
                hft::Quantity have = get_live_pos(neo.trader_id);
                hft::Quantity resv = get_reserved_pos(neo.trader_id);
                hft::Quantity avail = (have > resv) ? static_cast<hft::Quantity>(have - resv) : 0;
                if (avail < neo.qty) {
                    send_response(msg.fd, ipc::json::encode_error("order.place", req->msg_id, 403, "INSUFFICIENT_POSITION", "Not enough shares to sell"));
                    break;
                }
            } else {
                // Enforce sufficient cash for full notional
                if (need_cash() > 0 && avail_cash() < need_cash()) {
                    send_response(msg.fd, ipc::json::encode_error("order.place", req->msg_id, 403, "INSUFFICIENT_FUNDS", "Not enough cash"));
                    break;
                }
            }

            // Ack
            {
                std::string p;
                p.reserve(160);
                p += '{';
                p += '"';
                p += "status";
                p += '"';
                p += ':';
                p += '"';
                p += "accepted";
                p += '"';
                p += ',';
                p += '"';
                p += "order_id";
                p += '"';
                p += ':';
                p += jstr(std::to_string(static_cast<unsigned long long>(neo.order_id)));
                p += ',';
                p += '"';
                p += "received_ts";
                p += '"';
                p += ':';
                p += jstr(ipc::json::now_rfc3339_ms());
                p += '}';
                send_response(msg.fd, ipc::json::encode_response_as("order.place", req->msg_id, sessions_[msg.fd].user, req->as, p));
                logs_.log_market("ORDER_ACCEPTED order_id=" + std::to_string(static_cast<unsigned long long>(neo.order_id)) +
                                 " user=" + sessions_[msg.fd].user + " sym=" + req->place.sym + " side=" + std::string(neo.buy ? "buy" : "sell") +
                                 " qty=" + std::to_string(neo.qty) + " px=" + std::to_string(static_cast<long long>(neo.px)) +
                                 (is_atp ? " type=ATP" : ""));
            }
            // Track
            OrderState st;
            st.fd = msg.fd;
            st.tid = neo.trader_id;
            st.sym = req->place.sym;
            st.oid = neo.order_id;
            st.qty = neo.qty;
            st.filled = 0;
            st.buy = neo.buy;
            st.px = neo.px;
            st.type = is_atp ? std::string("ATP") : std::string("limit");
            st.client_order_id = req->place.client_order_id;
            st.corr_id = req->msg_id;
            st.autofill_pending = autofill_enabled_;
            st.status = "working";
            // Reservations for resting (non-IOC/FOK) orders
            if (!is_ioc && !is_fok) {
                if (st.buy) {
                    st.reserved_cash_per_unit = cash_per_unit;
                    st.reserved_qty = st.qty;
                    accounts_[st.tid].reserved_cash_subunits += static_cast<int64_t>(st.reserved_cash_per_unit) * static_cast<int64_t>(st.reserved_qty);
                } else {
                    st.reserved_qty = st.qty;
                    reserved_pos_[st.tid][peng->book.config.id] += st.reserved_qty;
                }
            }
            emit_portfolio_snapshot(st.tid);
            // FOK pre-check: ensure full immediate execution is possible; otherwise cancel immediately.
            auto can_fully_fill = [&]() -> bool {
                if (!is_fok) return true; // not FOK
                const Book &bk = peng->book;
                const Book::SmpPolicy pol = smp_policy_;
                const bool buy = neo.buy;
                const PriceTick limit_px = neo.px;
                const auto &opp = buy ? bk.asks : bk.bids;
                auto consider_node = [&](const OrderNode *n, uint32_t &need) -> bool {
                    if (need == 0) return true;
                    if (n->trader_id == neo.trader_id) {
                        if (pol == Book::SmpPolicy::CancelAggressive) {
                            return false; // would cancel immediately
                        } else if (pol == Book::SmpPolicy::CancelPassive) {
                            return true; // skip this node
                        } else { // DecrementAndCancel
                            uint32_t tq = (need < n->quantity) ? need : n->quantity;
                            need -= tq;
                            return true;
                        }
                    } else {
                        uint32_t tq = (need < n->quantity) ? need : n->quantity;
                        need -= tq;
                        return true;
                    }
                };
                auto walk_level = [&](const Level &lvl, uint32_t &need) -> bool {
                    const OrderNode *n = lvl.head;
                    while (n && need > 0) {
                        if (!consider_node(n, need)) return false;
                        n = n->next;
                    }
                    return true;
                };
                uint32_t need = neo.qty;
                if (is_atp) {
                    if (!opp.has_levels) return false;
                    // Must fully fill at current top only
                    auto it = opp.levels.find(opp.best_price);
                    if (it == opp.levels.end()) return false;
                    if (!walk_level(it->second, need)) return false;
                    return need == 0;
                }
                // Limit: sweep eligible prices only
                std::vector<PriceTick> prices; prices.reserve(opp.levels.size());
                for (const auto &kv : opp.levels) {
                    PriceTick p = kv.first;
                    if (buy) { if (p <= limit_px) prices.push_back(p); }
                    else     { if (p >= limit_px) prices.push_back(p); }
                }
                if (prices.empty()) return false;
                std::sort(prices.begin(), prices.end(), [&](PriceTick a, PriceTick b){ return buy ? a < b : a > b; });
                for (PriceTick p : prices) {
                    auto it = opp.levels.find(p);
                    if (it == opp.levels.end()) continue;
                    if (!walk_level(it->second, need)) return false;
                    if (need == 0) break;
                }
                return need == 0;
            }();

            if (!is_fok || can_fully_fill) {
                // Normal path: track as working and send to engine
                orders_[neo.order_id] = st;
                if (!st.client_order_id.empty())
                    by_client_id_[st.client_order_id] = st.oid;
                // Working update
                {
                    std::string p3;
                    p3.reserve(160);
                    p3 += '{';
                    p3 += '"';
                    p3 += "order_id";
                    p3 += '"';
                    p3 += ':';
                    p3 += jstr(std::to_string(static_cast<unsigned long long>(neo.order_id)));
                    p3 += ',';
                    p3 += '"';
                    p3 += "status";
                    p3 += '"';
                    p3 += ':';
                    p3 += jstr("working");
                    p3 += ',';
                    p3 += '"';
                    p3 += "filled_qty";
                    p3 += '"';
                    p3 += ':';
                    p3 += '0';
                    p3 += ',';
                    p3 += '"';
                    p3 += "remain_qty";
                    p3 += '"';
                    p3 += ':';
                    p3 += std::to_string(static_cast<unsigned>(neo.qty));
                    p3 += '}';
                    send_event_unicast(msg.fd, ipc::json::encode_event("order.update", "unicast", sessions_[msg.fd].user, req->msg_id, p3));
                    logs_.log_market("ORDER_UPDATE order_id=" + std::to_string(static_cast<unsigned long long>(neo.order_id)) +
                                     " status=working remain=" + std::to_string(static_cast<unsigned>(neo.qty)));
                }
                // Schedule
                net_.send_client_to_exchange(now_ns(), neo);
            } else {
                // FOK cannot be fully filled: cancel immediately (no engine submission)
                st.status = "cancelled";
                orders_history_[st.oid] = st;
                if (!st.client_order_id.empty()) hist_by_client_id_[st.client_order_id] = st.oid;
                std::string p3;
                p3.reserve(160);
                p3 += '{';
                p3 += '"'; p3 += "order_id"; p3 += '"'; p3 += ':'; p3 += jstr(std::to_string(static_cast<unsigned long long>(st.oid))); p3 += ',';
                p3 += '"'; p3 += "status"; p3 += '"'; p3 += ':'; p3 += jstr("cancelled"); p3 += ',';
                p3 += '"'; p3 += "filled_qty"; p3 += '"'; p3 += ':'; p3 += '0'; p3 += ',';
                p3 += '"'; p3 += "remain_qty"; p3 += '"'; p3 += ':'; p3 += std::to_string(static_cast<unsigned>(st.qty));
                p3 += '}';
                send_event_unicast(msg.fd, ipc::json::encode_event("order.update", "unicast", sessions_[msg.fd].user, req->msg_id, p3));
                logs_.log_market("ORDER_UPDATE order_id=" + std::to_string(static_cast<unsigned long long>(st.oid)) +
                                 " status=cancelled FOK_insufficient");
            }
        } break;

        case ipc::json::OpKind::OrderCancel: {
            if (!ensure_auth("order.cancel"))
                break;
            OrderID oid{0};
            if (!req->cancel.order_id.empty()) {
                oid = static_cast<OrderID>(std::strtoull(req->cancel.order_id.c_str(), nullptr, 10));
            } else if (!req->cancel.client_order_id.empty()) {
                auto it = by_client_id_.find(req->cancel.client_order_id);
                if (it != by_client_id_.end())
                    oid = it->second;
            }
            if (oid == 0) {
                send_response(msg.fd, ipc::json::encode_error("order.cancel", req->msg_id, 400, "BAD_REQUEST", "Missing order_id"));
                break;
            }
            net_.send_client_to_exchange(now_ns(), Cancel{oid});
            uint32_t remain = 0;
            // find in any engine
            for (auto *e : {default_engine_}) {
                auto itn = e->book.id_index.find(oid);
                if (itn != e->book.id_index.end() && itn->second) {
                    remain = itn->second->quantity;
                    break;
                }
            }
            if (remain == 0) {
                for (auto &kv : engines_) {
                    auto itn = kv.second->book.id_index.find(oid);
                    if (itn != kv.second->book.id_index.end() && itn->second) {
                        remain = itn->second->quantity;
                        break;
                    }
                }
            }
            unsigned filled_val = 0;
            if (auto itf = orders_.find(oid); itf != orders_.end())
                filled_val = static_cast<unsigned>(itf->second.filled);
            std::string p = ipc::svc::OrderService::build_order_update_payload(std::to_string(static_cast<unsigned long long>(oid)), "cancelled",
                                                                               filled_val, static_cast<unsigned>(remain));
            send_response(msg.fd, ipc::json::encode_response_as("order.cancel", req->msg_id, sessions_[msg.fd].user, req->as, p));
            auto it = orders_.find(oid);
            if (it != orders_.end()) {
                uint32_t filled = it->second.filled;
                it->second.status = "cancelled";
                // For ATP with partial fills, reflect the last fill price in history
                if (it->second.type == "ATP" && it->second.last_fill_px != 0) {
                    it->second.px = it->second.last_fill_px;
                }
                // Release reservations on cancel
                if (it->second.buy) {
                    if (it->second.reserved_qty > 0 && it->second.reserved_cash_per_unit > 0) {
                        int64_t left = static_cast<int64_t>(it->second.reserved_qty) * it->second.reserved_cash_per_unit;
                        accounts_[it->second.tid].reserved_cash_subunits = (accounts_[it->second.tid].reserved_cash_subunits >= left) ? (accounts_[it->second.tid].reserved_cash_subunits - left) : 0;
                        it->second.reserved_qty = 0;
                    }
                } else {
                    if (it->second.reserved_qty > 0) {
                        // Release reserved position using symbol id
                        hft::SymbolID sid = 0;
                        if (auto *e = engine_for_symbol_name(it->second.sym)) sid = e->book.config.id;
                        auto &rpp = reserved_pos_[it->second.tid][sid];
                        rpp = (rpp >= it->second.reserved_qty) ? (rpp - it->second.reserved_qty) : 0;
                        it->second.reserved_qty = 0;
                    }
                }
                std::string pu = ipc::svc::OrderService::build_order_update_payload(std::to_string(static_cast<unsigned long long>(oid)), "cancelled",
                                                                                    static_cast<unsigned>(filled), static_cast<unsigned>(remain));
                send_event_unicast(msg.fd, ipc::json::encode_event("order.update", "unicast", sessions_[msg.fd].user, it->second.corr_id, pu));
                logs_.log_market("ORDER_UPDATE order_id=" + std::to_string(static_cast<unsigned long long>(oid)) +
                                 " status=cancelled remain=" + std::to_string(static_cast<unsigned>(remain)));
                // Remove cancelled order from tracking so it no longer appears in order.list
                if (!it->second.client_order_id.empty()) {
                    auto itcid = by_client_id_.find(it->second.client_order_id);
                    if (itcid != by_client_id_.end() && itcid->second == oid)
                        by_client_id_.erase(itcid);
                }
                // Persist into history
                orders_history_[oid] = it->second;
                if (!it->second.client_order_id.empty()) hist_by_client_id_[it->second.client_order_id] = oid;
                hft::TraderID cancel_tid = it->second.tid;
                orders_.erase(it);
                emit_portfolio_snapshot(cancel_tid);
            }
        } break;

        case ipc::json::OpKind::OrderList: {
            // Ensure any newly scheduled orders/fills are processed before listing
            ensure_drained_before_view();
            if (!ensure_auth("order.list"))
                break;
            std::string arr;
            arr.reserve(256);
            arr += '[';
            bool first = true;
            std::vector<hft::OrderID> to_erase;
            for (auto &kv : orders_) {
                const OrderState &st = kv.second;
                if (st.fd != msg.fd)
                    continue;
                // Derive live state from engine book to account for SMP reductions/cancels
                uint32_t remain = 0;
                hft::PriceTick live_px = st.px;
                bool found = false;
                if (auto itn = default_engine_->book.id_index.find(st.oid); itn != default_engine_->book.id_index.end() && itn->second) {
                    remain = itn->second->quantity;
                    live_px = itn->second->price;
                    found = true;
                } else {
                    for (auto &ekv : engines_) {
                        auto itn2 = ekv.second->book.id_index.find(st.oid);
                        if (itn2 != ekv.second->book.id_index.end() && itn2->second) {
                            remain = itn2->second->quantity;
                            live_px = itn2->second->price;
                            found = true;
                            break;
                        }
                    }
                }
                std::string status = found ? std::string("working") : (st.filled >= st.qty ? std::string("filled") : std::string("cancelled"));
                if (!found) {
                    // No longer in book; keep remain at 0 and schedule local cleanup to avoid future confusion
                    to_erase.push_back(st.oid);
                }
                if (!first)
                    arr += ',';
                first = false;
                arr += '{';
                arr += '"';
                arr += "order_id";
                arr += '"';
                arr += ':';
                arr += jstr(std::to_string(static_cast<unsigned long long>(st.oid)));
                arr += ',';
                arr += '"';
                arr += "sym";
                arr += '"';
                arr += ':';
                arr += jstr(st.sym);
                arr += ',';
                arr += '"';
                arr += "side";
                arr += '"';
                arr += ':';
                arr += jstr(st.buy ? "buy" : "sell");
                arr += ',';
                arr += '"';
                arr += "type";
                arr += '"';
                arr += ':';
                arr += jstr("limit");
                arr += ',';
                arr += '"';
                arr += "price";
                arr += '"';
                arr += ':';
                arr += '"';
                arr += std::to_string(static_cast<long long>(live_px));
                arr += '"';
                arr += ',';
                arr += '"';
                arr += "qty";
                arr += '"';
                arr += ':';
                arr += std::to_string(static_cast<unsigned>(st.qty));
                arr += ',';
                arr += '"';
                arr += "filled_qty";
                arr += '"';
                arr += ':';
                arr += std::to_string(static_cast<unsigned>(st.filled));
                arr += ',';
                arr += '"';
                arr += "remain_qty";
                arr += '"';
                arr += ':';
                arr += std::to_string(static_cast<unsigned>(remain));
                arr += ',';
                arr += '"';
                arr += "status";
                arr += '"';
                arr += ':';
                arr += jstr(status);
                arr += '}';
            }
            arr += ']';
            std::string p;
            p.reserve(arr.size() + 16);
            p += '{';
            p += '"';
            p += "orders";
            p += '"';
            p += ':';
            p += arr;
            p += '}';
            send_response(msg.fd, ipc::json::encode_response_as("order.list", req->msg_id, sessions_[msg.fd].user, req->as, p));
            // Cleanup orders that are no longer in the book (IOC/SMP/filled already handled)
            for (auto oid : to_erase) {
                auto it = orders_.find(oid);
                if (it != orders_.end()) {
                    // Treat as cancelled/expired for history if not explicitly filled
                    it->second.status = (it->second.filled >= it->second.qty) ? std::string("filled") : std::string("cancelled");
                    if (it->second.type == "ATP" && it->second.last_fill_px != 0) {
                        it->second.px = it->second.last_fill_px;
                    }
                    // Release any remaining reservations
                    if (it->second.buy && it->second.reserved_qty > 0 && it->second.reserved_cash_per_unit > 0) {
                        int64_t left = static_cast<int64_t>(it->second.reserved_qty) * it->second.reserved_cash_per_unit;
                        accounts_[it->second.tid].reserved_cash_subunits = (accounts_[it->second.tid].reserved_cash_subunits >= left) ? (accounts_[it->second.tid].reserved_cash_subunits - left) : 0;
                        it->second.reserved_qty = 0;
                    }
                    if (!it->second.buy && it->second.reserved_qty > 0) {
                        hft::SymbolID sid = 0;
                        if (auto *e = engine_for_symbol_name(it->second.sym)) sid = e->book.config.id;
                        auto &rpp = reserved_pos_[it->second.tid][sid];
                        rpp = (rpp >= it->second.reserved_qty) ? (rpp - it->second.reserved_qty) : 0;
                        it->second.reserved_qty = 0;
                    }
                    orders_history_[oid] = it->second;
                    if (!it->second.client_order_id.empty()) hist_by_client_id_[it->second.client_order_id] = oid;
                    hft::TraderID cleanup_tid = it->second.tid;
                    orders_.erase(it);
                    emit_portfolio_snapshot(cleanup_tid);
                }
            }
        } break;

        case ipc::json::OpKind::OrderHistory: {
            if (!ensure_auth("order.history"))
                break;
            hft::OrderID oid{0};
            if (!req->history.order_id.empty()) {
                oid = static_cast<hft::OrderID>(std::strtoull(req->history.order_id.c_str(), nullptr, 10));
            } else if (!req->history.client_order_id.empty()) {
                auto it = by_client_id_.find(req->history.client_order_id);
                if (it == by_client_id_.end()) {
                    auto ih = hist_by_client_id_.find(req->history.client_order_id);
                    if (ih != hist_by_client_id_.end()) oid = ih->second;
                } else {
                    oid = it->second;
                }
            }
            if (oid == 0) {
                send_response(msg.fd, ipc::json::encode_error("order.history", req->msg_id, 400, "BAD_REQUEST", "Missing order_id"));
                break;
            }
            auto make_payload = [&](const OrderState &st, unsigned remain, const std::string &status) {
                std::string p; p.reserve(256);
                p += '{';
                p += '"'; p += "order_id"; p += '"'; p += ':'; p += jstr(std::to_string(static_cast<unsigned long long>(st.oid))); p += ',';
                p += '"'; p += "sym"; p += '"'; p += ':'; p += jstr(st.sym); p += ',';
                p += '"'; p += "side"; p += '"'; p += ':'; p += jstr(st.buy ? std::string("buy") : std::string("sell")); p += ',';
                p += '"'; p += "type"; p += '"'; p += ':'; p += jstr(st.type.empty()? std::string("limit"): st.type); p += ',';
                // Return price as raw ticks string (px)
                p += '"'; p += "price"; p += '"'; p += ':'; p += '"'; p += std::to_string(static_cast<long long>(st.px)); p += '"'; p += ',';
                p += '"'; p += "qty"; p += '"'; p += ':'; p += std::to_string(static_cast<unsigned>(st.qty)); p += ',';
                p += '"'; p += "filled_qty"; p += '"'; p += ':'; p += std::to_string(static_cast<unsigned>(st.filled)); p += ',';
                p += '"'; p += "remain_qty"; p += '"'; p += ':'; p += std::to_string(remain); p += ',';
                p += '"'; p += "status"; p += '"'; p += ':'; p += jstr(status);
                p += '}';
                return p;
            };
            // Check live first
            if (auto it = orders_.find(oid); it != orders_.end()) {
                unsigned remain = it->second.qty > it->second.filled ? (it->second.qty - it->second.filled) : 0u;
                std::string status = remain == 0 ? std::string("filled") : (it->second.filled > 0 ? std::string("partially_filled") : std::string("working"));
                auto payload = make_payload(it->second, remain, status);
                send_response(msg.fd, ipc::json::encode_response_as("order.history", req->msg_id, sessions_[msg.fd].user, req->as, payload));
                break;
            }
            // Then history
            if (auto ih = orders_history_.find(oid); ih != orders_history_.end()) {
                unsigned remain = ih->second.qty > ih->second.filled ? (ih->second.qty - ih->second.filled) : 0u;
                std::string status = !ih->second.status.empty()? ih->second.status : (remain == 0 ? std::string("filled") : std::string("cancelled"));
                auto payload = make_payload(ih->second, remain, status);
                send_response(msg.fd, ipc::json::encode_response_as("order.history", req->msg_id, sessions_[msg.fd].user, req->as, payload));
                break;
            }
            send_response(msg.fd, ipc::json::encode_error("order.history", req->msg_id, 404, "NOT_FOUND", "Unknown order_id"));
        } break;

        case ipc::json::OpKind::PortfolioGet: {
            if (!ensure_auth("portfolio.get"))
                break;
            hft::TraderID tid = sessions_[msg.fd].tid;
            std::string payload = build_portfolio_payload(tid);
            send_response(msg.fd, ipc::json::encode_response_as("portfolio.get", req->msg_id, sessions_[msg.fd].user, req->as, payload));
        } break;

        case ipc::json::OpKind::PortfolioAdd: {
            // Admin-only at higher layer; here we only require login
            if (!ensure_auth("portfolio.add"))
                break;
            // Resolve target trader id (tid) from provided tid or user
            hft::TraderID tid = 0;
            if (req->portfolio_add.tid != 0) tid = static_cast<hft::TraderID>(req->portfolio_add.tid);
            if (tid == 0 && !req->portfolio_add.user.empty()) {
                // Support direct pattern user name: "u_<tid>" even if not logged in
                const std::string &uname = req->portfolio_add.user;
                if (uname.size() > 2 && uname[0] == 'u' && uname[1] == '_') {
                    uint64_t v = 0; bool ok = true;
                    for (size_t i = 2; i < uname.size(); ++i) { char c = uname[i]; if (c < '0' || c > '9') { ok = false; break; } v = v*10ull + static_cast<unsigned>(c - '0'); }
                    if (ok && v != 0) tid = static_cast<hft::TraderID>(v);
                }
            }
            if (tid == 0 && !req->portfolio_add.user.empty()) {
                // Fallback: resolve by active sessions map
                for (const auto &kv : sessions_) { if (kv.second.user == req->portfolio_add.user) { tid = kv.second.tid; break; } }
            }
            if (tid == 0) {
                send_response(msg.fd, ipc::json::encode_error("portfolio.add", req->msg_id, 400, "BAD_REQUEST", "Missing user/tid"));
                break;
            }
            // Validate symbol
            const std::string &sym = req->portfolio_add.sym;
            if (sym.empty() || !dir_.count(sym)) {
                send_response(msg.fd, ipc::json::encode_error("portfolio.add", req->msg_id, 404, "SYMBOL_UNKNOWN", "Unknown symbol"));
                break;
            }
            // Validate qty (must be > 0)
            uint32_t qty = req->portfolio_add.qty;
            if (qty == 0) {
                send_response(msg.fd, ipc::json::encode_error("portfolio.add", req->msg_id, 400, "BAD_REQUEST", "qty must be > 0"));
                break;
            }
            // Locate engine for the symbol and mutate position for this trader
            hft::Engine *eng = engine_for_symbol_name(sym);
            if (!eng) {
                send_response(msg.fd, ipc::json::encode_error("portfolio.add", req->msg_id, 404, "SYMBOL_UNKNOWN", "Unknown symbol"));
                break;
            }
            eng->pnls.by_trader[tid].pos += static_cast<hft::Quantity>(qty);
            // No cash effect; reserved positions unchanged.
            std::string pr; pr.reserve(64);
            pr += '{'; pr += '"'; pr += "status"; pr += '"'; pr += ':'; pr += jstr("ok"); pr += '}';
            send_response(msg.fd, ipc::json::encode_response_as("portfolio.add", req->msg_id, sessions_[msg.fd].user, req->as, pr));
            logs_.log_market(std::string("PORTFOLIO_ADD tid=") + std::to_string(static_cast<unsigned long long>(tid)) +
                             " sym=" + sym + " qty=" + std::to_string(static_cast<unsigned>(qty)));
            emit_portfolio_snapshot(tid);
        } break;

        case ipc::json::OpKind::UserInfo: {
            if (!ensure_auth("user.info"))
                break;
            // Determine target user: explicit payload overrides, otherwise current session
            hft::TraderID tid = 0;
            std::string uname;
            if (req->user_info.tid != 0) tid = static_cast<hft::TraderID>(req->user_info.tid);
            if (tid == 0 && !req->user_info.user.empty()) {
                for (const auto &kv : sessions_) { if (kv.second.user == req->user_info.user) { tid = kv.second.tid; uname = kv.second.user; break; } }
            }
            if (tid == 0) {
                const auto it = sessions_.find(msg.fd);
                if (it != sessions_.end()) { tid = it->second.tid; uname = it->second.user; }
            }
            if (tid == 0) {
                send_response(msg.fd, ipc::json::encode_error("user.info", req->msg_id, 400, "BAD_REQUEST", "Unable to resolve user"));
                break;
            }
            if (uname.empty()) {
                // Try to find a session to obtain canonical name
                for (const auto &kv : sessions_) { if (kv.second.tid == tid) { uname = kv.second.user; break; } }
                if (uname.empty()) uname = std::string("u_") + std::to_string(static_cast<unsigned long long>(tid));
            }
            std::string p; p.reserve(96);
            p += '{';
            p += '"'; p += "user"; p += '"'; p += ':'; p += jstr(uname); p += ',';
            p += '"'; p += "tid"; p += '"'; p += ':'; p += std::to_string(static_cast<unsigned long long>(tid));
            p += '}';
            send_response(msg.fd, ipc::json::encode_response_as("user.info", req->msg_id, sessions_[msg.fd].user, req->as, p));
        } break;

        case ipc::json::OpKind::AdminCashAdd: {
            if (!ensure_auth("admin.cash.add"))
                break;
            auto parse_i64 = [](const std::string &s, int64_t &out)->bool{
                if (s.empty()) return false;
                bool neg = false;
                size_t i = 0;
                if (s[0] == '-') {
                    neg = true;
                    i = 1;
                }
                int64_t v = 0;
                for (; i < s.size(); ++i) {
                    char c = s[i];
                    if (c < '0' || c > '9') return false;
                    int d = c - '0';
                    if (v > (INT64_MAX - d) / 10) return false;
                    v = v * 10 + d;
                }
                out = neg ? -v : v;
                return true;
            };
            hft::TraderID tid = 0;
            if (req->ad_cash.tid != 0) tid = static_cast<hft::TraderID>(req->ad_cash.tid);
            if (tid == 0 && !req->ad_cash.user.empty()) {
                for (const auto &kv : sessions_) { if (kv.second.user == req->ad_cash.user) { tid = kv.second.tid; break; } }
            }
            if (tid == 0) {
                send_response(msg.fd, ipc::json::encode_error("admin.cash.add", req->msg_id, 400, "BAD_REQUEST", "Missing user/tid"));
                break;
            }
            int64_t amt = 0;
            if (!parse_i64(req->ad_cash.amount_subunits, amt)) {
                send_response(msg.fd, ipc::json::encode_error("admin.cash.add", req->msg_id, 400, "BAD_REQUEST", "amount_subunits invalid"));
                break;
            }
            accounts_[tid].cash_subunits += amt;
            std::string pr; pr.reserve(64);
            pr += '{'; pr += '"'; pr += "status"; pr += '"'; pr += ':'; pr += jstr("ok"); pr += '}';
            send_response(msg.fd, ipc::json::encode_response_as("admin.cash.add", req->msg_id, sessions_[msg.fd].user, req->as, pr));
            logs_.log_market(std::string("ADMIN_CASH_ADD tid=") + std::to_string(static_cast<unsigned long long>(tid)) + " amt=" + std::to_string(static_cast<long long>(amt)));
            emit_portfolio_snapshot(tid);
        } break;

        case ipc::json::OpKind::AdminSymbolsAdd: {
            if (!ensure_auth("admin.symbols.add"))
                break;
            const auto &a = req->ad_add;
            auto is_valid_dec = [](const std::string &s) {
                bool has_digit = false;
                for (char c : s) {
                    if (c == '.')
                        continue;
                    if (c < '0' || c > '9')
                        return false;
                    else
                        has_digit = true;
                }
                return has_digit && s != "0" && s != "0.0";
            };
            if (a.sym.empty() || !is_valid_dec(a.tick) || !is_valid_dec(a.min_qty) || !is_valid_dec(a.lot) ||
                (a.status != "open" && a.status != "halted")) {
                send_response(msg.fd, ipc::json::encode_error("admin.symbols.add", req->msg_id, 400, "BAD_REQUEST", "Invalid fields"));
                break;
            }
            auto it = dir_.find(a.sym);
            if (it != dir_.end()) {
                const auto &d0 = it->second;
                if (d0.tick == a.tick && d0.min_qty == a.min_qty && d0.lot == a.lot && d0.status == a.status) {
                    std::string p =
                        std::string("{") + "\"status\":\"ok\",\"dir_seq\":" + std::to_string(static_cast<unsigned long long>(dir_seq_)) + "}";
                    send_response(msg.fd, ipc::json::encode_response_as("admin.symbols.add", req->msg_id, sessions_[msg.fd].user, req->as, p));
                    break;
                } else if (!a.force) {
                    send_response(msg.fd, ipc::json::encode_error("admin.symbols.add", req->msg_id, 409, "SYMBOL_EXISTS", "Symbol exists"));
                    break;
                }
            }
            DirSymbol ds{a.sym, a.tick, a.min_qty, a.lot, a.status};
            if (!parse_tick(ds.tick, ds.tick_decimals, ds.step_subunits) || !parse_uint32_str(ds.min_qty, ds.min_qty_u32) ||
                !parse_uint32_str(ds.lot, ds.lot_u32)) {
                send_response(msg.fd, ipc::json::encode_error("admin.symbols.add", req->msg_id, 400, "BAD_REQUEST", "Invalid tick/min_qty/lot"));
                break;
            }
            dir_[a.sym] = ds;
            if (a.sym != id_to_sym_[default_engine_->book.config.id])
                ensure_engine_for(ds);
            uint64_t new_seq = ++dir_seq_;
            std::string pr = std::string("{") + "\"status\":\"ok\",\"dir_seq\":" + std::to_string(static_cast<unsigned long long>(new_seq)) + "}";
            send_response(msg.fd, ipc::json::encode_response_as("admin.symbols.add", req->msg_id, sessions_[msg.fd].user, req->as, pr));
            auto pupd = ipc::svc::DirectoryService::build_dir_update_payload("add", new_seq, ds.sym, ds.tick, ds.min_qty, ds.lot, ds.status,
                                                                             ds.tick_decimals, static_cast<long long>(ds.step_subunits), true);
            send_broadcast(ipc::json::encode_event("symbols.dir.update", "broadcast", "", "", pupd));
            logs_.log_market("SYMBOL_ADD sym=" + ds.sym + " tick=" + ds.tick + " min_qty=" + ds.min_qty + " lot=" + ds.lot + " status=" + ds.status +
                             " dir_seq=" + std::to_string(static_cast<unsigned long long>(new_seq)));
        } break;

        case ipc::json::OpKind::AdminSymbolsRemove: {
            if (!ensure_auth("admin.symbols.remove"))
                break;
            const auto &r = req->ad_remove;
            if (r.sym.empty() || !dir_.count(r.sym)) {
                send_response(msg.fd, ipc::json::encode_error("admin.symbols.remove", req->msg_id, 404, "SYMBOL_UNKNOWN", "Unknown symbol"));
                break;
            }
            cancel_all_for_symbol(r.sym, "SYMBOL_DELISTED");
            if (r.sym == id_to_sym_[default_engine_->book.config.id]) {
                // keep default engine but remove from directory
            } else {
                engines_.erase(r.sym);
            }
            dir_.erase(r.sym);
            uint64_t new_seq = ++dir_seq_;
            std::string pr = std::string("{") + "\"status\":\"ok\",\"dir_seq\":" + std::to_string(static_cast<unsigned long long>(new_seq)) + "}";
            send_response(msg.fd, ipc::json::encode_response_as("admin.symbols.remove", req->msg_id, sessions_[msg.fd].user, req->as, pr));
            auto pupd = ipc::svc::DirectoryService::build_dir_update_payload("remove", new_seq, r.sym, "", "", "", "",
                                                                             0, 0, false);
            send_broadcast(ipc::json::encode_event("symbols.dir.update", "broadcast", "", "", pupd));
            logs_.log_market("SYMBOL_REMOVE sym=" + r.sym + " dir_seq=" + std::to_string(static_cast<unsigned long long>(new_seq)));
            std::string notice;
            notice.reserve(128);
            notice += '{';
            notice += '"';
            notice += "level";
            notice += '"';
            notice += ':';
            notice += jstr("warn");
            notice += ',';
            notice += '"';
            notice += "text";
            notice += '"';
            notice += ':';
            notice += jstr(r.sym + " removed. All open orders cancelled.");
            notice += '}';
            send_broadcast(ipc::json::encode_event("broadcast.notice", "broadcast", "", "", notice));
        } break;

        case ipc::json::OpKind::AdminSymbolsUpdate: {
            if (!ensure_auth("admin.symbols.update"))
                break;
            const auto &u = req->ad_update;
            if (!dir_.count(u.sym)) {
                send_response(msg.fd, ipc::json::encode_error("admin.symbols.update", req->msg_id, 404, "SYMBOL_UNKNOWN", "Unknown symbol"));
                break;
            }
            auto &ds = dir_[u.sym];
            if (!u.status.empty())
                ds.status = u.status;
            if (!u.tick.empty()) {
                ds.tick = u.tick;
                if (!parse_tick(ds.tick, ds.tick_decimals, ds.step_subunits)) {
                    send_response(msg.fd, ipc::json::encode_error("admin.symbols.update", req->msg_id, 400, "INVALID_TICK", "Tick invalid"));
                    break;
                }
            }
            if (!u.min_qty.empty()) {
                ds.min_qty = u.min_qty;
                if (!parse_uint32_str(ds.min_qty, ds.min_qty_u32)) {
                    send_response(msg.fd, ipc::json::encode_error("admin.symbols.update", req->msg_id, 400, "BAD_REQUEST", "min_qty invalid"));
                    break;
                }
            }
            if (!u.lot.empty()) {
                ds.lot = u.lot;
                if (!parse_uint32_str(ds.lot, ds.lot_u32)) {
                    send_response(msg.fd, ipc::json::encode_error("admin.symbols.update", req->msg_id, 400, "BAD_REQUEST", "lot invalid"));
                    break;
                }
            }
            uint64_t new_seq = ++dir_seq_;
            std::string pr = std::string("{") + "\"status\":\"ok\",\"dir_seq\":" + std::to_string(static_cast<unsigned long long>(new_seq)) + "}";
            send_response(msg.fd, ipc::json::encode_response_as("admin.symbols.update", req->msg_id, sessions_[msg.fd].user, req->as, pr));
            auto pupd = ipc::svc::DirectoryService::build_dir_update_payload("update", new_seq, ds.sym, ds.tick, ds.min_qty, ds.lot, ds.status,
                                                                             ds.tick_decimals, static_cast<long long>(ds.step_subunits), true);
            send_broadcast(ipc::json::encode_event("symbols.dir.update", "broadcast", "", "", pupd));
            logs_.log_market("SYMBOL_UPDATE sym=" + ds.sym + " status=" + ds.status + " tick=" + ds.tick +
                             " dir_seq=" + std::to_string(static_cast<unsigned long long>(new_seq)));
            // Keep engine config in sync for cash/tick conversions
            if (auto *e = engine_for_symbol_name(ds.sym)) {
                e->book.config.tick_decimals = ds.tick_decimals;
                e->book.config.cash_subunits_per_tick = ds.step_subunits;
            }
            if (ds.status == "halted") {
                cancel_all_for_symbol(u.sym, "SYMBOL_HALTED");
            }
        } break;

        default: {
            send_response(msg.fd, ipc::json::encode_error(req->op, req->msg_id, 400, "BAD_REQUEST", "Unsupported op"));
        } break;
        }
    }

    // 2) Drain scheduler
    auto handler = overloaded{[&](const NewOrder &o) {
                                  if (auto *e = engine_for_symbol_id(o.symbol))
                                      e->on_new(o, sched_.now);
                              },
                              [&](const Cancel &c) {
                                  // Need trader/order meta to route to engine; try default then others
                                  if (auto *e = engine_for_symbol_id(default_engine_->book.config.id); e && e->book.id_index.count(c.order_id))
                                      e->on_cancel(c, sched_.now);
                                  for (auto &kv : engines_) {
                                      if (kv.second->book.id_index.count(c.order_id)) {
                                          kv.second->on_cancel(c, sched_.now);
                                          break;
                                      }
                                  }
                              },
                              [&](const Replace &r) {
                                  if (auto *e = engine_for_symbol_id(default_engine_->book.config.id); e && e->book.id_index.count(r.order_id)) {
                                      std::vector<ExecReport> tmp;
                                      e->on_replace(r, sched_.now);
                                  } else {
                                      for (auto &kv : engines_) {
                                          if (kv.second->book.id_index.count(r.order_id)) {
                                              kv.second->on_replace(r, sched_.now);
                                              break;
                                          }
                                      }
                                  }
                              }};
    while (sched_.step(handler)) {
    }

    // 2b) Try auto-fill pending working orders by injecting a contra order
    if (autofill_enabled_) {
        for (auto &kv : orders_) {
            OrderState &st = kv.second;
            if (!st.autofill_pending)
                continue;
            uint32_t remain = st.qty > st.filled ? (st.qty - st.filled) : 0;
            if (remain == 0) {
                st.autofill_pending = false;
                continue;
            }
            // Skip if symbol missing or halted
            auto itds = dir_.find(st.sym);
            if (itds == dir_.end() || itds->second.status == "halted") {
                st.autofill_pending = false;
                continue;
            }
            Engine *peng = engine_for_symbol_name(st.sym);
            if (!peng) {
                st.autofill_pending = false;
                continue;
            }
            NewOrder contra{};
            contra.order_id = gen_oid();
            contra.trader_id = liquidity_tid_;
            contra.symbol = peng->book.config.id;
            contra.buy = !st.buy;
            contra.px = st.px; // cross at same price
            contra.qty = static_cast<Quantity>(remain);
            contra.ioc = true; // do not rest any residue
            contra.post_only = false;
            net_.send_client_to_exchange(now_ns(), contra);
            st.autofill_pending = false;
        }
        // Drain again to process auto-fills immediately
        while (sched_.step(handler)) {
        }
    }

    // 2c) Emit book deltas per symbol by diffing price-levels against previous cache
    auto emit_delta_for = [&](Engine *eng) {
        if (!eng)
            return;
        const SymbolID sid = eng->book.config.id;
        std::string sym_name = id_to_sym_.count(sid) ? id_to_sym_[sid] : std::string("?");
        auto itds = dir_.find(sym_name);
        if (itds == dir_.end())
            return;
        const DirSymbol &ds = itds->second;
        std::unordered_map<PriceTick, Quantity> cur_bids, cur_asks;
        for (const auto &kv : eng->book.bids.levels)
            cur_bids[kv.first] = kv.second.total_quantity;
        for (const auto &kv : eng->book.asks.levels)
            cur_asks[kv.first] = kv.second.total_quantity;
        BookCache &cache = book_cache_[sid];
        std::vector<std::pair<PriceTick, Quantity>> bids_up, asks_up;
        std::vector<PriceTick> bids_rm, asks_rm;
        for (const auto &kv : cur_bids) {
            auto itp = cache.bids.find(kv.first);
            if (itp == cache.bids.end() || itp->second != kv.second)
                bids_up.emplace_back(kv.first, kv.second);
        }
        for (const auto &kv : cur_asks) {
            auto itp = cache.asks.find(kv.first);
            if (itp == cache.asks.end() || itp->second != kv.second)
                asks_up.emplace_back(kv.first, kv.second);
        }
        for (const auto &kv : cache.bids)
            if (!cur_bids.count(kv.first))
                bids_rm.push_back(kv.first);
        for (const auto &kv : cache.asks)
            if (!cur_asks.count(kv.first))
                asks_rm.push_back(kv.first);
        if (bids_up.empty() && asks_up.empty() && bids_rm.empty() && asks_rm.empty())
            return;
        uint64_t prev = cache.last_seq;
        uint64_t seq = ++book_seq_by_sym_[sid];
        cache.last_seq = seq;
        cache.bids = std::move(cur_bids);
        cache.asks = std::move(cur_asks);
        std::string p;
        p.reserve(512);
        p += '{';
        p += '"';
        p += "sym";
        p += '"';
        p += ':';
        p += jstr(sym_name);
        p += ',';
        p += '"';
        p += "snapshot_id";
        p += '"';
        p += ':';
        p += jstr(snapshot_id_);
        p += ',';
        p += '"';
        p += "seq";
        p += '"';
        p += ':';
        p += std::to_string(static_cast<unsigned long long>(seq));
        p += ',';
        p += '"';
        p += "prev_seq";
        p += '"';
        p += ':';
        p += std::to_string(static_cast<unsigned long long>(prev));
        p += ',';
        p += '"';
        p += "bids_upsert";
        p += '"';
        p += ':';
        p += '[';
        for (size_t i = 0; i < bids_up.size(); ++i) {
            if (i)
                p += ',';
            p += '[';
            p += '"';
            p += ticks_to_price_string(bids_up[i].first, ds);
            p += '"';
            p += ',';
            p += std::to_string(static_cast<unsigned>(bids_up[i].second));
            p += ']';
        }
        p += ']';
        p += ',';
        p += '"';
        p += "asks_upsert";
        p += '"';
        p += ':';
        p += '[';
        for (size_t i = 0; i < asks_up.size(); ++i) {
            if (i)
                p += ',';
            p += '[';
            p += '"';
            p += ticks_to_price_string(asks_up[i].first, ds);
            p += '"';
            p += ',';
            p += std::to_string(static_cast<unsigned>(asks_up[i].second));
            p += ']';
        }
        p += ']';
        p += ',';
        p += '"';
        p += "bids_remove";
        p += '"';
        p += ':';
        p += '[';
        for (size_t i = 0; i < bids_rm.size(); ++i) {
            if (i)
                p += ',';
            p += '"';
            p += ticks_to_price_string(bids_rm[i], ds);
            p += '"';
        }
        p += ']';
        p += ',';
        p += '"';
        p += "asks_remove";
        p += '"';
        p += ':';
        p += '[';
        for (size_t i = 0; i < asks_rm.size(); ++i) {
            if (i)
                p += ',';
            p += '"';
            p += ticks_to_price_string(asks_rm[i], ds);
            p += '"';
        }
        p += ']';
        p += '}';
        send_broadcast(ipc::json::encode_event("book.delta", "broadcast", "", "", p));
    };
    emit_delta_for(default_engine_);
    for (auto &kv : engines_)
        emit_delta_for(kv.second.get());

    // 3) Flush MD socket
    (void)mdc_.poll_once(0);

    // 4) Maintenance tasks: periodic book CSV dump and pruning old data
    if (logging_enabled_) {
        dump_books_csv_if_due();
    }

    // Prune candles/trades history older than retention to avoid unbounded growth
    static const uint64_t kRetentionMs = 60ull * 60ull * 1000ull; // 1 hour
    static const uint64_t kPruneIntervalNs = 60ull * 1'000'000'000ull; // every 60s
    static uint64_t last_prune_ns = 0;
    const uint64_t now = now_ns();
    if (last_prune_ns == 0 || now - last_prune_ns >= kPruneIntervalNs) {
        const uint64_t cutoff_ns = (now > kRetentionMs * 1'000'000ull) ? (now - kRetentionMs * 1'000'000ull) : 0ull;
        candles_.prune_older_than_ns(cutoff_ns);
        // Also prune any book-level transaction queues
        if (default_engine_) default_engine_->book.prune_transactions_older_than(cutoff_ns);
        for (auto &kv : engines_) kv.second->book.prune_transactions_older_than(cutoff_ns);
        last_prune_ns = now;
    }
}

void CommunicationsManager::drain_scheduler() {
    auto handler = overloaded{[&](const NewOrder &o) {
                                  if (auto *e = engine_for_symbol_id(o.symbol))
                                      e->on_new(o, sched_.now);
                              },
                              [&](const Cancel &c) {
                                  if (auto *e = engine_for_symbol_id(default_engine_->book.config.id); e && e->book.id_index.count(c.order_id))
                                      e->on_cancel(c, sched_.now);
                                  for (auto &kv : engines_) {
                                      if (kv.second->book.id_index.count(c.order_id)) {
                                          kv.second->on_cancel(c, sched_.now);
                                          break;
                                      }
                                  }
                              },
                              [&](const Replace &r) {
                                  if (auto *e = engine_for_symbol_id(default_engine_->book.config.id); e && e->book.id_index.count(r.order_id)) {
                                      e->on_replace(r, sched_.now);
                                  } else {
                                      for (auto &kv : engines_) {
                                          if (kv.second->book.id_index.count(r.order_id)) {
                                              kv.second->on_replace(r, sched_.now);
                                              break;
                                          }
                                      }
                                  }
                              }};
    while (sched_.step(handler)) {
    }
}

// --- Helpers ---
namespace {
static std::string format_minute_utc(std::chrono::system_clock::time_point tp) {
    using namespace std::chrono;
    auto t = system_clock::to_time_t(tp);
    std::tm tm{};
    gmtime_r(&t, &tm);
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%04d%02d%02d_%02d%02d", tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday, tm.tm_hour, tm.tm_min);
    return std::string(buf);
}
} // namespace

void CommunicationsManager::dump_books_csv_if_due() {
    using namespace std::chrono;
    const auto now = system_clock::now();
    const std::string minute = format_minute_utc(now);
    if (minute == last_book_dump_minute_)
        return; // already dumped this minute

    // Ensure logs directory exists (LogManager init should have created it, but be safe)
    std::error_code ec;
    std::filesystem::create_directories("logs", ec);

    // File per minute
    const std::string file = std::string("logs/order_book.csv");
    const bool file_exists = std::filesystem::exists(file, ec);

    std::ofstream out(file, std::ios::app);
    if (!out.good())
        return;

    // Header once per file
    if (!file_exists) {
        out << "ts,sym,side,price,qty\n";
    }

    auto emit_for = [&](hft::Engine *eng) {
        if (!eng)
            return;
        const hft::SymbolID sid = eng->book.config.id;
        std::string sym_name = id_to_sym_.count(sid) ? id_to_sym_[sid] : std::string("?");
        auto itds = dir_.find(sym_name);
        if (itds == dir_.end())
            return;
        const DirSymbol &ds = itds->second;

        // Gather and sort levels for stable CSV
        std::vector<std::pair<hft::PriceTick, hft::Quantity>> bids, asks;
        bids.reserve(eng->book.bids.levels.size());
        asks.reserve(eng->book.asks.levels.size());
        for (const auto &kv : eng->book.bids.levels)
            bids.emplace_back(kv.first, kv.second.total_quantity);
        for (const auto &kv : eng->book.asks.levels)
            asks.emplace_back(kv.first, kv.second.total_quantity);
        std::sort(bids.begin(), bids.end(), [](const auto &a, const auto &b) { return a.first > b.first; });
        std::sort(asks.begin(), asks.end(), [](const auto &a, const auto &b) { return a.first < b.first; });

        const std::string ts = ipc::json::now_rfc3339_ms();
        for (const auto &[px, qty] : bids) {
            out << ts << ',' << sym_name << ",bid," << '"' << ticks_to_price_string(px, ds) << '"' << ',' << qty << '\n';
        }
        for (const auto &[px, qty] : asks) {
            out << ts << ',' << sym_name << ",ask," << '"' << ticks_to_price_string(px, ds) << '"' << ',' << qty << '\n';
        }
    };

    emit_for(default_engine_);
    for (auto &kv : engines_)
        emit_for(kv.second.get());

    last_book_dump_minute_ = minute;
}

} // namespace ipc
