#pragma once

#include "types.hpp"

namespace hft {

struct OrderNode{
    OrderID order_id{};
    TraderID trader_id{};
    SymbolID symbol_id{};
    bool buy;
    PriceTick price{};
    Quantity quantity{};
    Ns timestamp{};
    OrderNode* next{nullptr};
    OrderNode* prev{nullptr};
};

struct Level {
    PriceTick price{};
    OrderNode* head{nullptr};
    OrderNode* tail{nullptr};
    Quantity total_quantity{0};

    void push(OrderNode* node);
    OrderNode* front();
    void pop();
    void remove(OrderNode* node);
    bool empty() const { return head == nullptr; }
};

}