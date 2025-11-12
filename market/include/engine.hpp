#pragma once

#include "types.hpp"
#include "msg.hpp"
#include "book.hpp"
#include "md_publisher.hpp"
#include "pnl.hpp"

namespace hft {

struct Engine {
public:
    Book book;
    PnLBook pnls;
    MdPublisher* md{nullptr};
    SymbolID sym{};

    explicit Engine(const SymbolConfig& symbol_config);
    Engine(const SymbolConfig& symbol_config, MdPublisher* publisher);

    void on_new(const NewOrder& in, Ns now);
    void on_cancel(const Cancel& cx, Ns now);
    void on_replace(const Replace& rx, Ns now);

private:
    void publish_top(Ns now);
    void apply_fills(const std::vector<ExecReport>& fills, Ns now);
};


}
