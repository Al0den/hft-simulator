#include <cstdio>

#include "engine.hpp"
#include "md_publisher.hpp"
#include "scheduler.hpp"

int main() {
    using namespace hft;
    Scheduler sched;
    MdPublisher md;

    SymbolConfig aapl{.id = 1, .name = "AAPL", .tick_size = 1};
    Engine eng{aapl, &md};

    md.on_quote = [&](const Quote &q) {
        std::printf("QUOTE sym=%llu ts=%llu bid=%lld@%u ask=%lld@%u\n", static_cast<unsigned long long>(q.sym), static_cast<unsigned long long>(q.ts),
                    static_cast<long long>(q.bid_px), static_cast<unsigned>(q.bid_sz), static_cast<long long>(q.ask_px),
                    static_cast<unsigned>(q.ask_sz));
    };
    md.on_exec = [&](const ExecReport &e) {
        std::printf("EXEC ts=%llu sym=%llu px=%lld qty=%u maker_oid=%llu taker_oid=%llu\n", static_cast<unsigned long long>(e.ts),
                    static_cast<unsigned long long>(e.sym), static_cast<long long>(e.px), static_cast<unsigned>(e.qty),
                    static_cast<unsigned long long>(e.maker_order_id), static_cast<unsigned long long>(e.taker_order_id));
    };

    auto handler = overloaded{[&](const NewOrder &o) { eng.on_new(o, sched.now); }, [&](const Cancel &c) { eng.on_cancel(c, sched.now); },
                              [&](const Replace &r) { eng.on_replace(r, sched.now); }};

    sched.post(1'000'000ull, NewOrder{/*oid*/ 1, /*tid*/ 101, /*sym*/ 1, /*buy*/ true, /*px*/ 10000, /*qty*/ 100});
    sched.post(1'000'500ull, NewOrder{/*oid*/ 2, /*tid*/ 202, /*sym*/ 1, /*buy*/ false, /*px*/ 9900, /*qty*/ 50});
    sched.post(1'000'800ull, NewOrder{/*oid*/ 3, /*tid*/ 303, /*sym*/ 1, /*buy*/ false, /*px*/ 10000, /*qty*/ 120});

    while (sched.step(handler)) { /* no-op */
    }

    return 0;
}
