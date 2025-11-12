#pragma once
#include "gateway_ouch.hpp"
#include "md_publisher.hpp"

namespace hft {

struct IStrategy {
  virtual ~IStrategy() = default;
  virtual void on_quote(const Quote& q, Ns now) = 0;
  virtual void on_exec(const ExecReport& e, Ns now) = 0;
  virtual void on_timer(Ns now) = 0;
};

struct StrategyCtx {
  OuchGateway* gw{};
  TraderID tid{};
};

} // namespace hft
