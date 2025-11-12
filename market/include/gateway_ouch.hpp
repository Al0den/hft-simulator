#pragma once
#include "net_model.hpp"
#include <functional>

namespace hft {

struct OuchGateway {
  Scheduler* sched{};
  NetModel* net{};

  std::function<void(const NewOrder&, Ns)> exch_new;
  std::function<void(const Cancel&, Ns)>   exch_cancel;
  std::function<void(const Replace&, Ns)>  exch_replace;

  void send(const NewOrder& o, Ns now) { net->send_client_to_exchange(now, o); }
  void send(const Cancel& c, Ns now) { net->send_client_to_exchange(now, c); }
  void send(const Replace& r, Ns now) { net->send_client_to_exchange(now, r); }
};

} // namespace hft
