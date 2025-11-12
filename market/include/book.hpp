#pragma once

#include "types.hpp"
#include "fifo_list.hpp"
#include "msg.hpp"

#include <unordered_map>
#include <vector>
#include <deque>

namespace hft {

struct Side {
    std::unordered_map<PriceTick, Level> levels;
    bool is_bid{true};
    bool has_levels{false};
    PriceTick best_price{0};
    Side() = default;
    explicit Side(bool is_bid_) : is_bid(is_bid_) {}
};

struct Book {
    SymbolConfig config;
    Side bids{true}, asks{false};
    enum class SmpPolicy { None, CancelAggressive, CancelPassive, DecrementAndCancel };
    SmpPolicy smp_policy{SmpPolicy::DecrementAndCancel};

    std::unordered_map<OrderID, OrderNode*> id_index;
    struct OrderMeta { TraderID tid; bool is_buy; SymbolID sym; };
    std::unordered_map<OrderID, OrderMeta> meta_index;

    // Transactions: standalone trade records independent of order lifecycle
    struct Transaction { Ns ts; SymbolID symbol; PriceTick px; Quantity qty; bool taker_buy; };
    // Indexed by symbol for efficient per-symbol access; per-symbol deque is timestamp-ordered by construction
    std::unordered_map<SymbolID, std::deque<Transaction>> transactions_by_symbol_;

    Book() = default;
    explicit Book(const SymbolConfig& cfg) : config(cfg) {}

    void add(const NewOrder& in, Ns now, std::vector<ExecReport>& fills);
    bool cancel(const Cancel& cx);
    bool replace(const Replace& rx, Ns now, std::vector<ExecReport>& fills);

    Quote top(Ns now) const;

    // Accessors for transactions per symbol (timestamp-ordered per symbol)
    const std::deque<Transaction>& transaction_queue(SymbolID sid) const {
        static const std::deque<Transaction> kEmpty;
        auto it = transactions_by_symbol_.find(sid);
        return it == transactions_by_symbol_.end() ? kEmpty : it->second;
    }
    bool pop_transaction(SymbolID sid, Transaction& out) {
        auto it = transactions_by_symbol_.find(sid);
        if (it == transactions_by_symbol_.end() || it->second.empty()) return false;
        out = it->second.front();
        it->second.pop_front();
        if (it->second.empty()) transactions_by_symbol_.erase(it);
        return true;
    }

    bool get_meta(OrderID oid, OrderMeta& out) const {
        auto it = meta_index.find(oid);
        if (it == meta_index.end()) return false;
        out = it->second;
        return true;
    }

    // Prune recorded transactions older than cutoff timestamp (ns) to cap memory usage.
    void prune_transactions_older_than(Ns cutoff_ns) {
        for (auto it = transactions_by_symbol_.begin(); it != transactions_by_symbol_.end();) {
            auto &dq = it->second;
            while (!dq.empty() && dq.front().ts < cutoff_ns) dq.pop_front();
            if (dq.empty()) it = transactions_by_symbol_.erase(it); else ++it;
        }
    }
    ~Book();
};

}
