#pragma once

#include <functional>   

#include "msg.hpp"

namespace hft {

struct MdPublisher {
    using QuoteSink = std::function<void(const Quote&)>;
    using ExecSink = std::function<void(const ExecReport&)>;

    QuoteSink on_quote;
    ExecSink on_exec;

    void publish(const Quote& q) {
        if (on_quote) on_quote(q);
    }

    void publish(const ExecReport& e) {
        if (on_exec) on_exec(e);
    }
};

}