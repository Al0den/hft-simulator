#pragma once
#include <unordered_map>

#include "types.hpp"
#include "msg.hpp"

namespace hft {

struct Position { Quantity pos{0}; int64_t cash{0}; };

struct PnLBook {
  std::unordered_map<TraderID, Position> by_trader;
  void apply(const ExecReport& e);
};

} 
