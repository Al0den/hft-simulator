from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .state import MarketState


Order = Dict[str, object]


@dataclass
class AgentBase:
    name: str
    symbol: str
    inventory: int = 0
    cash: float = 0.0

    async def on_fill(self, side: str, px: int, qty: int) -> None:
        sgn = 1 if side == "buy" else -1
        self.inventory += sgn * qty
        self.cash -= sgn * qty * px

    async def decide(self, mkt: MarketState) -> List[Order]:  # returns list of order requests
        raise NotImplementedError


# --- Market Maker ---

@dataclass
class MarketMaker(AgentBase):
    base_size: int = 5
    base_spread_ticks: int = 1
    max_spread_ticks: int = 3
    inv_limit: int = 200
    k_inv: float = 0.005
    _last_quotes: Tuple[Optional[int], Optional[int]] = field(default_factory=lambda: (None, None))

    async def decide(self, mkt: MarketState) -> List[Order]:
        bb, ba = await mkt.bbo()
        mid = await mkt.target_mid()
        if mid is None:
            return []

        # If a target spread exists (from Yahoo), prefer it; else derive from volatility
        ts = await mkt.target_spread()
        if ts is not None:
            spread = max(self.base_spread_ticks, min(self.max_spread_ticks, int(ts)))
        else:
            vol = await mkt.realized_vol(lookback_sec=2.0)
            # widen with volatility
            vol_spread = min(self.max_spread_ticks, int(round(0.5 + 0.2 * vol)))
            spread = max(self.base_spread_ticks, vol_spread)

        # inventory leaning
        lean = int(round(self.k_inv * self.inventory))

        m = int(round(mid))
        half_lo = spread // 2
        half_hi = spread - half_lo
        bid_px = m - half_hi - max(0, lean)
        ask_px = m + half_lo - min(0, lean)
        # Keep inside the touch but improve if possible
        if ba is not None:
            bid_px = min(bid_px, int(ba) - 1)
        if bb is not None:
            ask_px = max(ask_px, int(bb) + 1)
        # Ensure validity: ask >= bid + 1
        if ask_px <= bid_px:
            ask_px = bid_px + 1

        size_bid = self.base_size
        size_ask = self.base_size

        # Use GTC passive quotes
        orders: List[Order] = [
            {"side": "buy", "type": "limit", "tif": "GTC", "price": bid_px, "qty": size_bid},
            {"side": "sell", "type": "limit", "tif": "GTC", "price": ask_px, "qty": size_ask},
        ]
        self._last_quotes = (bid_px, ask_px)
        return orders


# --- Mean Reverter ---

@dataclass
class MeanReverter(AgentBase):
    window: int = 30
    threshold_ticks: int = 2
    max_size: int = 4
    aggressiveness: float = 0.6

    async def decide(self, mkt: MarketState) -> List[Order]:
        fv = await mkt.target_mid()
        if fv is None:
            return []
        mid = await mkt.midpoint()
        cur = mid if mid is not None else fv
        # Deviation from external fair value (Yahoo)
        dev = cur - fv
        if abs(dev) < self.threshold_ticks:
            return []
        side = "sell" if dev > 0 else "buy"
        # size scales with deviation
        size = max(1, int(round(min(self.max_size, self.aggressiveness * abs(dev)))))
        bb, ba = await mkt.bbo()
        if side == "buy" and ba is not None:
            px = int(ba) + 1  # ensure crossing
        elif side == "sell" and bb is not None:
            px = int(bb) - 1  # ensure crossing
        else:
            px = int(round(cur))
        return [{"side": side, "type": "limit", "tif": "IOC", "price": px, "qty": size}]


# --- Liquidity Provider ---

@dataclass
class LiquidityProvider(AgentBase):
    size: int = 3
    levels: List[int] = field(default_factory=lambda: [1, 2])

    async def decide(self, mkt: MarketState) -> List[Order]:
        mid = await mkt.target_mid()
        if mid is None:
            return []
        ts = await mkt.target_spread()
        m = int(round(mid))
        orders: List[Order] = []
        # Place near-touch at half the target spread, plus additional depths from configured levels
        base_d = max(1, int(ts // 2)) if ts is not None else (self.levels[0] if self.levels else 1)
        depths = [base_d] + [base_d + d for d in self.levels if d > 0]
        bb, ba = await mkt.bbo()
        for d in depths:
            b = m - d
            a = m + d
            if ba is not None:
                b = min(b, int(ba) - 1)
            if bb is not None:
                a = max(a, int(bb) + 1)
            if a <= b:
                a = b + 1
            orders.append({"side": "buy", "type": "limit", "tif": "GTC", "price": b, "qty": self.size})
            orders.append({"side": "sell", "type": "limit", "tif": "GTC", "price": a, "qty": self.size})
        return orders


# --- Informed Trader ---

@dataclass
class InformedTrader(AgentBase):
    signal: float = 100.0
    signal_drift_per_s: float = 0.0
    signal_vol_per_s: float = 0.5
    size: int = 2
    aggressiveness: float = 1.0

    def advance_signal(self, dt: float) -> None:
        # Discrete-time Ornstein–Uhlenbeck-ish random walk without mean reversion
        self.signal += self.signal_drift_per_s * dt + math.sqrt(max(0.0, self.signal_vol_per_s * dt)) * random.gauss(0.0, 1.0)

    async def decide(self, mkt: MarketState) -> List[Order]:
        fv = await mkt.target_mid()
        mid = await mkt.midpoint()
        if fv is None and mid is None:
            return []
        cur = mid if mid is not None else fv if fv is not None else 0
        target = fv if fv is not None else cur
        side = "buy" if target > cur else "sell"
        bb, ba = await mkt.bbo()
        if side == "buy" and ba is not None:
            px = int(ba) + 1  # ensure crossing
        elif side == "sell" and bb is not None:
            px = int(bb) - 1  # ensure crossing
        else:
            px = int(round(cur))
        return [{"side": side, "type": "limit", "tif": "IOC", "price": px, "qty": self.size}]
