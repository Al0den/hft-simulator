#pragma once
#include "types.hpp"

namespace hft {

enum class EvType : uint8_t { 
    New, Cancel, Replace, Exec, Quote, Timer 
};

struct NewOrder {
    OrderID order_id; 
    TraderID trader_id; 
    SymbolID symbol;
    bool buy; 
    PriceTick px; 
    Quantity qty;
    bool ioc{false}; 
    bool post_only{false};
};

struct Cancel { 
    OrderID order_id; 
};

struct Replace { 
    OrderID order_id; 
    PriceTick px; 
    Quantity qty; 
};

struct ExecReport {
    OrderID maker_order_id, taker_order_id;
    TraderID maker_tid, taker_tid;
    bool maker_is_buy, taker_is_buy;
    SymbolID sym; PriceTick px; Quantity qty; Ns ts;
};

struct Quote {
    SymbolID sym;
    PriceTick bid_px; Quantity bid_sz;
    PriceTick ask_px; Quantity ask_sz;
    Ns ts;
};

} // namespace hft
