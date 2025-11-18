#pragma once

#include <chrono>
#include <memory>
#include <random>
#include <string>
#include <unordered_map>
#include <unordered_set>

#include "engine.hpp"
#include "ipc/json_codec.hpp"
#include "ipc/services/candles_service.hpp"
#include "ipc/uds_server.hpp"
#include "logging.hpp"
#include "md_publisher.hpp"
#include "net_model.hpp"
#include "scheduler.hpp"

namespace ipc {

// Orchestrates IPC, sessions, symbol directory, and wiring to engines.
class CommunicationsManager {
  public:
    CommunicationsManager(hft::Scheduler &sched, hft::MdPublisher &md, hft::NetModel &net, hft::Engine &default_engine,
                          const std::string &default_symbol_name);

    bool start(const std::string &cmd_path, const std::string &md_path, bool enable_logging = true);
    void stop();

    // One iteration: handle IPC, drain scheduled work, flush MD
    void pump_once(int poll_timeout_ms);

    // Config toggles
    void set_autofill_enabled(bool on) { autofill_enabled_ = on; }
    void set_smp_policy(hft::Book::SmpPolicy p) {
        if (default_engine_) default_engine_->book.smp_policy = p;
        smp_policy_ = p;
    }

  private:
    struct Session {
        std::string user;
        std::string session;
        hft::TraderID tid{0};
    };
    struct DirSymbol {
        std::string sym;
        std::string tick;    // decimal string, e.g. "0.01"
        std::string min_qty; // decimal string (integers expected)
        std::string lot;     // decimal string (integers expected)
        std::string status;
        // Derived normalized parameters
        int tick_decimals{0};     // number of decimals in tick
        int64_t step_subunits{1}; // tick step expressed at 10^tick_decimals scale
        uint32_t min_qty_u32{1};
        uint32_t lot_u32{1};
    };
    struct OrderState {
        int fd{-1};
        hft::TraderID tid{0};
        std::string sym;
        hft::OrderID oid{0};
        uint32_t qty{0};
        uint32_t filled{0};
        bool buy{true};
        hft::PriceTick px{0};
        hft::PriceTick last_fill_px{0};
        std::string type; // limit|ATP
        std::string client_order_id;
        std::string corr_id; // original request id
        bool autofill_pending{false};
        std::string status; // working|partially_filled|filled|cancelled (for history)
        // Reservations
        int64_t reserved_cash_per_unit{0}; // subunits per 1 qty for buy orders
        hft::Quantity reserved_qty{0};
    };

    // Refs
    hft::Scheduler &sched_;
    hft::MdPublisher &md_;
    hft::NetModel &net_;
    hft::Engine *default_engine_;

    // Sockets
    ipc::UdsServer cmd_;
    ipc::UdsServer mdc_;
    logging::LogManager logs_{};

    // State
    std::unordered_map<int, Session> sessions_;
    hft::TraderID next_tid_{1001};

    std::unordered_map<std::string, DirSymbol> dir_; // sym -> meta
    uint64_t dir_seq_{1};
    std::unordered_map<std::string, std::unique_ptr<hft::Engine>> engines_; // additional engines
    std::unordered_map<hft::SymbolID, std::string> id_to_sym_;
    std::unordered_map<hft::SymbolID, hft::Engine *> id_to_engine_;

    std::unordered_map<hft::OrderID, OrderState> orders_;
    std::unordered_map<std::string, hft::OrderID> by_client_id_;
    // Completed/cancelled orders retained for history queries
    std::unordered_map<hft::OrderID, OrderState> orders_history_;
    std::unordered_map<std::string, hft::OrderID> hist_by_client_id_;

    // Accounts and reservations
    struct Account { int64_t cash_subunits{0}; int64_t reserved_cash_subunits{0}; };
    std::unordered_map<hft::TraderID, Account> accounts_;
    std::unordered_map<hft::TraderID, std::unordered_map<hft::SymbolID, hft::Quantity>> reserved_pos_;

    // Transaction store & candlestick builder
    ipc::svc::CandleService candles_{};

    // Sequencing
    std::unordered_map<hft::SymbolID, uint64_t> book_seq_by_sym_{};
    struct BookCache {
        std::unordered_map<hft::PriceTick, hft::Quantity> bids;
        std::unordered_map<hft::PriceTick, hft::Quantity> asks;
        uint64_t last_seq{0};
    };
    std::unordered_map<hft::SymbolID, BookCache> book_cache_{};
    uint64_t trade_seq_{0};
    const std::string snapshot_id_ = "snap-1";

    // Simple liquidity provider config
    hft::TraderID liquidity_tid_{900001};
    bool autofill_enabled_{false};
    hft::Book::SmpPolicy smp_policy_{hft::Book::SmpPolicy::DecrementAndCancel};

    // Order id generator
    std::mt19937_64 oid_rng_{std::random_device{}()};
    std::uniform_int_distribution<hft::OrderID> oid_dist_{};
    std::unordered_set<hft::OrderID> used_oids_{};

    // Periodic book dump (CSV) state
    std::string last_book_dump_minute_{}; // formatted as YYYYMMDD_HHMM
    bool logging_enabled_{true};

    // Helpers
    static hft::Ns now_ns();
    hft::OrderID gen_oid();
    hft::Engine *engine_for_symbol_name(const std::string &sym);
    hft::Engine *engine_for_symbol_id(hft::SymbolID sid);
    void ensure_engine_for(const DirSymbol &ds);
    // Normalization helpers
    static bool parse_tick(const std::string &tick, int &decimals_out, int64_t &step_subunits_out);
    static bool parse_uint32_str(const std::string &s, uint32_t &out);
    static bool price_string_to_ticks(const std::string &price_str, const DirSymbol &ds, hft::PriceTick &out_ticks);
    static std::string ticks_to_price_string(hft::PriceTick ticks, const DirSymbol &ds);
    void on_trade_broadcast(const hft::ExecReport &e);
    void on_trade_unicast(hft::OrderID oid, const std::string &trade_id, const hft::ExecReport &e, bool is_maker);
    void cancel_all_for_symbol(const std::string &sym, const std::string &reason);
    std::string build_portfolio_payload(hft::TraderID tid);
    void emit_portfolio_snapshot(hft::TraderID tid);
    // Drain pending scheduled messages to advance engine/book state
    void drain_scheduler();
    void dump_books_csv_if_due();

    // wrappers to send and log
    void send_response(int fd, const std::string &line) {
        cmd_.send_line(fd, line);
        logs_.log_comms_out(fd, line);
    }
    void send_event_unicast(int fd, const std::string &line) {
        cmd_.send_line(fd, line);
        logs_.log_comms_out(fd, line);
    }
    void send_broadcast(const std::string &line) {
        mdc_.broadcast_line(line);
        logs_.log_broadcast(line);
    }
};

} // namespace ipc
