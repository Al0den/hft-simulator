#include "fifo_list.hpp"

namespace hft {

void Level::push(OrderNode* node) {
    node->next = nullptr;
    node->prev = tail;
    if (tail) tail->next = node;
    tail = node;
    if (!head) head = node;
    total_quantity += node->quantity;
}

OrderNode* Level::front() {
    return head;
}

void Level::pop() {
    if (!head) return;
    OrderNode* old = head;
    if (old->next) {
        head = old->next;
        head->prev = nullptr;
    } else {
        head = tail = nullptr;
    }
    total_quantity -= old->quantity;
}

void Level::remove(OrderNode* node) {
    if (!node) return;
    if (node->prev) node->prev->next = node->next;
    else head = node->next;

    if (node->next) node->next->prev = node->prev;
    else tail = node->prev;

    total_quantity -= node->quantity;
}

} // namespace hft

