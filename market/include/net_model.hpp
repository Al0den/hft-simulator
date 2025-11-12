#pragma once

#include "scheduler.hpp"

namespace hft {

struct NetPath {
    Ns base_ns{100};

    Ns (*jitter)() = nullptr;
};

struct NetModel {
    Scheduler *scheduler{nullptr};
    NetPath client_to_exchange{};
    NetPath exchange_to_client{};
    NetPath exchange_to_md{};

    template<class Msg>
    void send_client_to_exchange(Ns now, Msg&& m) {
        Ns delay = client_to_exchange.base_ns + (client_to_exchange.jitter ? client_to_exchange.jitter() : 0);
        scheduler->post(now + delay, std::forward<Msg>(m));
    }
};

}
