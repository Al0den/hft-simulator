from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, List, Optional, Tuple


@dataclass
class Trade:
    ts: float
    px: int
    qty: int


@dataclass
class MarketState:
    symbol: str
    last_trades: Deque[Trade] = field(default_factory=lambda: deque(maxlen=512))
    best_bid: Optional[int] = None
    best_ask: Optional[int] = None
    fair_value: Optional[int] = None  # in ticks
    target_spread_ticks: Optional[int] = None  # desired spread for agents (in ticks)
    default_mid: Optional[int] = 10000  # in ticks at 0.01 tick size (100.00)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def record_trade(self, px: int, qty: int) -> None:
        async with self._lock:
            self.last_trades.append(Trade(time.monotonic(), px, qty))

    async def set_bbo(self, bid: Optional[int], ask: Optional[int]) -> None:
        async with self._lock:
            self.best_bid = bid
            self.best_ask = ask

    async def bbo(self) -> Tuple[Optional[int], Optional[int]]:
        async with self._lock:
            return self.best_bid, self.best_ask

    async def last_price(self) -> Optional[int]:
        async with self._lock:
            return self.last_trades[-1].px if self.last_trades else None

    async def midpoint(self) -> Optional[int]:
        async with self._lock:
            if self.best_bid is not None and self.best_ask is not None:
                return int(round(0.5 * (self.best_bid + self.best_ask)))
            if self.last_trades:
                return int(self.last_trades[-1].px)
            if self.fair_value is not None:
                return int(self.fair_value)
            return self.default_mid

    async def target_mid(self) -> Optional[int]:
        """Fair target for agents: prefer external fair_value if present.

        Falls back to current midpoint if no fair_value is set.
        """
        if self.fair_value is not None:
            try:
                return int(self.fair_value)
            except Exception:
                return await self.midpoint()
        return await self.midpoint()

    async def target_spread(self) -> Optional[int]:
        async with self._lock:
            return self.target_spread_ticks

    async def realized_vol(self, lookback_sec: float = 2.0) -> float:
        now = time.monotonic()
        async with self._lock:
            arr = [t.px for t in self.last_trades if t.ts >= now - lookback_sec]
        if len(arr) < 2:
            return 0.0
        mu = sum(arr) / len(arr)
        var = sum((x - mu) ** 2 for x in arr) / max(1, len(arr) - 1)
        return var ** 0.5
