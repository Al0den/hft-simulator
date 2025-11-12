#pragma once

#include <queue>
#include <variant>

#include "msg.hpp"

template<class... Ts> struct overloaded : Ts... { using Ts::operator()...; };
template<class... Ts> overloaded(Ts...) -> overloaded<Ts...>;

namespace hft {

using Payload = std::variant<NewOrder, Cancel, Replace>;

struct TimedMsg {
    Ns at;
    uint64_t seq;
    Payload msg;
};

struct ByTimeThenSeq {
    bool operator()(const TimedMsg& a, const TimedMsg& b) const {
        if (a.at != b.at) return a.at > b.at; // earlier first
        return a.seq > b.seq; // lower seq first
    }
};

struct Scheduler {
    Ns now{0};
    uint64_t next_seq{0};
    std::priority_queue<TimedMsg, std::vector<TimedMsg>, ByTimeThenSeq> pq;

    template<class M>
    void post(Ns at, M&& m) {
        pq.push(TimedMsg{at, next_seq++, Payload{std::forward<M>(m)}});
    }

    template<typename Dispatch>
    bool step(Dispatch&& dispatch) {
        if (pq.empty()) return false;
        auto t = pq.top(); pq.pop();
        now = t.at;
        std::visit([&](auto&& m){ dispatch(m); }, t.msg);
        return true;
    }
};

}
