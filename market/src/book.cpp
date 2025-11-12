#include "book.hpp"

#include <limits>

namespace hft {

namespace {
inline bool better_for_bid(PriceTick a, PriceTick b) { return a > b; }
inline bool better_for_ask(PriceTick a, PriceTick b) { return a < b; }

static void update_best_on_add(Side& s, PriceTick px) {
    if (!s.has_levels) {
        s.has_levels = true;
        s.best_price = px;
        return;
    }
    if (s.is_bid) {
        if (better_for_bid(px, s.best_price)) s.best_price = px;
    } else {
        if (better_for_ask(px, s.best_price)) s.best_price = px;
    }
}

static void recompute_best(Side& s) {
    if (s.levels.empty()) {
        s.has_levels = false;
        s.best_price = 0;
        return;
    }
    PriceTick best = 0;
    bool first = true;
    for (auto& kv : s.levels) {
        const PriceTick px = kv.first;
        if (first) {
            best = px; first = false; continue;
        }
        if (s.is_bid) {
            if (better_for_bid(px, best)) best = px;
        } else {
            if (better_for_ask(px, best)) best = px;
        }
    }
    s.best_price = best;
    s.has_levels = true;
}

static bool crosses(bool incoming_buy, PriceTick incoming_px, const Side& opp) {
    if (!opp.has_levels) return false;
    if (incoming_buy) {
        return incoming_px >= opp.best_price;
    } else {
        return incoming_px <= opp.best_price;
    }
}

static Side& side_for(Book& b, bool buy) { return buy ? b.bids : b.asks; }
static Side& opp_for(Book& b, bool buy)  { return buy ? b.asks : b.bids; }

} // namespace

void Book::add(const NewOrder& in, Ns now, std::vector<ExecReport>& fills) {
    Quantity remaining = in.qty;
    Side& my = side_for(*this, in.buy);
    Side& opp = opp_for(*this, in.buy);

    // Validation
    auto valid_price = [&](PriceTick p){
        if (p < config.min_price || p > config.max_price) return false;
        const auto base = config.min_price;
        const auto ts = config.tick_size;
        return ((p - base) % ts) == 0;
    };
    if (in.qty == 0 || !valid_price(in.px)) return; // reject invalid

    // Post-only: reject if would cross
    if (in.post_only && crosses(in.buy, in.px, opp)) {
        return;
    }

    while (remaining > 0 && crosses(in.buy, in.px, opp)) {
        auto it = opp.levels.find(opp.best_price);
        if (it == opp.levels.end()) { recompute_best(opp); if (!crosses(in.buy, in.px, opp)) break; continue; }
        Level& lvl = it->second;
        OrderNode* maker = lvl.front();
        if (!maker) { opp.levels.erase(it); recompute_best(opp); continue; }

        Quantity tq = (remaining < maker->quantity) ? remaining : maker->quantity;

        if (maker->trader_id == in.trader_id) {
            if (smp_policy == SmpPolicy::CancelAggressive) {
                return;
            } else if (smp_policy == SmpPolicy::CancelPassive) {
                lvl.pop();
                id_index.erase(maker->order_id);
                meta_index.erase(maker->order_id);
                delete maker;
                if (lvl.empty()) { opp.levels.erase(it); recompute_best(opp); }
                continue;
            } else if (smp_policy == SmpPolicy::DecrementAndCancel) {
                maker->quantity -= tq;
                lvl.total_quantity -= tq;
                remaining -= tq;
                if (maker->quantity == 0) {
                    lvl.pop();
                    id_index.erase(maker->order_id);
                    meta_index.erase(maker->order_id);
                    delete maker;
                }
                if (lvl.empty()) { opp.levels.erase(it); recompute_best(opp); }
                continue;
            }
        }

        ExecReport e{};
        e.maker_order_id = maker->order_id;
        e.taker_order_id = in.order_id;
        e.maker_tid = maker->trader_id;
        e.taker_tid = in.trader_id;
        e.maker_is_buy = maker->buy;
        e.taker_is_buy = in.buy;
        e.sym = config.id;
        e.px = maker->price; 
        e.qty = tq;
        e.ts = now;
        fills.push_back(e);

        // Record a standalone transaction independent of order identity
        transactions_by_symbol_[config.id].push_back(Transaction{now, config.id, e.px, tq, in.buy});

        maker->quantity -= tq;
        lvl.total_quantity -= tq;
        remaining -= tq;

        if (maker->quantity == 0) {
            lvl.pop();
            id_index.erase(e.maker_order_id);
            meta_index.erase(e.maker_order_id);
            delete maker;
        }
        if (lvl.empty()) {
            opp.levels.erase(it);
            recompute_best(opp);
        }
    }

    // Enqueue residual on same side
    if (remaining > 0) {
        if (in.ioc) return; // drop remainder for IOC
        OrderNode* n = new OrderNode();
        n->order_id = in.order_id;
        n->trader_id = in.trader_id;
        n->symbol_id = in.symbol;
        n->buy = in.buy;
        n->price = in.px;
        n->quantity = remaining;
        n->timestamp = now;

        auto [it2, inserted] = my.levels.try_emplace(in.px);
        Level& lvl = it2->second;
        if (inserted) lvl.price = in.px;
        lvl.push(n);
        id_index[in.order_id] = n;
        meta_index[in.order_id] = OrderMeta{in.trader_id, in.buy, in.symbol};
        update_best_on_add(my, in.px);
    }
}

bool Book::cancel(const Cancel& cx) {
    auto it = id_index.find(cx.order_id);
    if (it == id_index.end()) return false;
    OrderNode* node = it->second;
    Side& s = side_for(*this, node->buy);
    auto lit = s.levels.find(node->price);
    if (lit != s.levels.end()) {
        Level& lvl = lit->second;
        lvl.remove(node);
        if (lvl.empty()) {
            s.levels.erase(lit);
            recompute_best(s);
        }
    }
    id_index.erase(it);
    meta_index.erase(cx.order_id);
    delete node;
    return true;
}

bool Book::replace(const Replace& rx, Ns now, std::vector<ExecReport>& fills) {
    auto it = id_index.find(rx.order_id);
    if (it == id_index.end()) return false;
    OrderNode* node = it->second;
    // Remove existing
    Side& s = side_for(*this, node->buy);
    auto lit = s.levels.find(node->price);
    if (lit != s.levels.end()) {
        Level& lvl = lit->second;
        lvl.remove(node);
        if (lvl.empty()) {
            s.levels.erase(lit);
            recompute_best(s);
        }
    }
    id_index.erase(it);
    meta_index.erase(rx.order_id);
    TraderID tid = node->trader_id;
    SymbolID sym = node->symbol_id;
    bool buy = node->buy;
    delete node;

    // Re-insert as a fresh order with new px/qty
    NewOrder neo{rx.order_id, tid, sym, buy, rx.px, rx.qty, false, false};
    add(neo, now, fills);
    return true;
}

Quote Book::top(Ns now) const {
    Quote q{};
    q.sym = config.id;
    q.ts = now;

    if (bids.has_levels) {
        auto it = bids.levels.find(bids.best_price);
        if (it != bids.levels.end()) {
            q.bid_px = bids.best_price;
            q.bid_sz = it->second.total_quantity;
        }
    }
    if (asks.has_levels) {
        auto it = asks.levels.find(asks.best_price);
        if (it != asks.levels.end()) {
            q.ask_px = asks.best_price;
            q.ask_sz = it->second.total_quantity;
        }
    }
    return q;
}

Book::~Book() {
    auto cleanup_side = [](Side& s){
        for (auto& kv : s.levels) {
            Level& lvl = kv.second;
            OrderNode* n = lvl.head;
            while (n) { OrderNode* d = n; n = n->next; delete d; }
            lvl.head = lvl.tail = nullptr;
            lvl.total_quantity = 0;
        }
        s.levels.clear();
        s.has_levels = false;
        s.best_price = 0;
    };
    cleanup_side(bids);
    cleanup_side(asks);
    id_index.clear();
    meta_index.clear();
}

} // namespace hft
