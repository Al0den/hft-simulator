#!/usr/bin/env python3
"""Async order flow generator using MarketClient.

Spawns several agents that place/cancel/replace orders via the Gateway
using the MarketClient HTTP+WS API. Behavior mirrors scripts/order_flow.py:

- 2x MarketMakers quoting around a drifting mid near 100 with 1–2% spread
- 1x RandomTaker sending marketable IOC orders
- 1x MomentumTaker reacting to short-term moves
- 1x MeanReverter fading deviations from 100

Target feel: ~10–30 trades/s.

Usage:
  python examples/order_flow.py --base-url http://127.0.0.1:8000 --sym AAPL --tps 20 --runtime 0
  Optional auth: --token <JWT>

Notes:
- Uses MarketClient to perform handshake and requests over HTTP.
- Maintains BBO by periodically polling book.get (0.2s); MD streaming is optional.
"""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import random
import signal
import time
from dataclasses import dataclass, field
import contextlib
from typing import Any, Dict, List, Optional, Tuple


from alodenhftmarketclient import MarketClient  # type: ignore


Json = Dict[str, Any]


# --- Shared observations/state ---

@dataclass
class Tape:
    last_prints: List[Tuple[float, int, int]] = field(default_factory=list)  # (ts_monotonic, price_int, qty)
    best_bid: Optional[int] = None
    best_ask: Optional[int] = None
    target_mid: float = 100.0
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def add_trade(self, px_int: int, qty: int) -> None:
        now = time.monotonic()
        async with self._lock:
            self.last_prints.append((now, px_int, qty))
            cutoff = now - 3.0
            while self.last_prints and self.last_prints[0][0] < cutoff:
                self.last_prints.pop(0)

    async def set_bbo(self, bid: Optional[int], ask: Optional[int]) -> None:
        async with self._lock:
            self.best_bid = bid
            self.best_ask = ask

    async def get_bbo(self) -> Tuple[Optional[int], Optional[int]]:
        async with self._lock:
            return self.best_bid, self.best_ask

    async def last_price(self) -> Optional[int]:
        async with self._lock:
            return self.last_prints[-1][1] if self.last_prints else None


# --- Utilities ---

def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def poisson_interval(rate_per_s: float) -> float:
    if rate_per_s <= 0:
        return 1.0
    u = random.random()
    return -math.log(1.0 - u) / rate_per_s


def pick_int_around(x: float) -> int:
    return int(round(x))


def safe_price(p: float, min_px: int = 1, max_px: int = 1_000_000) -> int:
    return max(min_px, min(max_px, pick_int_around(p)))


# --- Thin request helpers via MarketClient ---

async def req(client: MarketClient, op: str, payload: Optional[Json] = None, *, timeout: float = 5.0) -> Json:
    # Prefer high-level send if available, else use api_request
    if hasattr(client, "send"):
        return await client.send(op, payload or {}, timeout=timeout)  # type: ignore[attr-defined]
    return await client.api_request(op, payload or {}, timeout=timeout)


async def book_get(client: MarketClient, sym: str, depth: int = 5) -> Json:
    return await req(client, "book.get", {"sym": sym, "depth": depth, "side": "both"})


async def order_place(client: MarketClient, sym: str, side: str, price: int, qty: int, tif: str = "GTC", type_: str = "limit") -> Json:
    return await req(client, "order.place", {"sym": sym, "side": side, "type": type_, "price": str(price), "qty": int(qty), "tif": tif})


async def order_cancel(client: MarketClient, order_id: Optional[str] = None, client_order_id: Optional[str] = None) -> Json:
    payload: Json = {}
    if order_id:
        payload["order_id"] = order_id
    if client_order_id:
        payload["client_order_id"] = client_order_id
    return await req(client, "order.cancel", payload)


async def order_list(client: MarketClient) -> List[Json]:
    resp = await req(client, "order.list", {})
    return list(resp.get("payload", {}).get("orders", []))


# --- Observer: poll book to maintain BBO ---

async def observer_task(client: MarketClient, sym: str, tape: Tape, *, interval: float = 0.2) -> None:
    while True:
        try:
            snap = await book_get(client, sym, depth=5)
            payload = snap.get("payload", {})
            bids = payload.get("bids", [])
            asks = payload.get("asks", [])
            bb = pick_int_around(float(bids[0][0])) if bids else None
            ba = pick_int_around(float(asks[0][0])) if asks else None
            await tape.set_bbo(bb, ba)
        except Exception:
            # ignore transient errors
            pass
        await asyncio.sleep(interval)


# --- Agents ---

class Agent:
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape):
        self.name = name
        self.client = client
        self.sym = sym
        self.tape = tape
        self._stop = asyncio.Event()

    async def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        raise NotImplementedError


class MarketMaker(Agent):
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, base_size: int = 5):
        super().__init__(name, client, sym, tape)
        self.base_size = base_size
        self._last_refresh = 0.0

    async def _estimate_mid(self) -> float:
        async with self.tape._lock:
            if self.tape.last_prints:
                return float(self.tape.last_prints[-1][1])
            bb, ba = self.tape.best_bid, self.tape.best_ask
            if bb is not None and ba is not None:
                return 0.5 * (bb + ba)
            return float(self.tape.target_mid)

    async def _refresh_quotes(self, now: float) -> None:
        mid = await self._estimate_mid()
        # OU step toward 100 with noise
        mu = 100.0
        kappa = 0.20
        dt = 0.1
        vol = 1.5
        drift = kappa * (mu - mid) * dt
        shock = random.gauss(0.0, vol)
        new_mid = mid + drift + shock
        async with self.tape._lock:
            self.tape.target_mid = clamp(new_mid, 80.0, 120.0)
            mid = self.tape.target_mid

        total_spread = random.choice([1, 1, 2])
        half_spread = max(1, total_spread // 2)
        b1 = safe_price(mid - half_spread)
        a1 = safe_price(mid + half_spread)
        if a1 <= b1:
            a1 = b1 + 1

        levels = [
            (b1, a1, self.base_size),
            (max(1, b1 - 1), a1 + 1, int(self.base_size * 1.5)),
            (max(1, b1 - 2), a1 + 2, int(self.base_size * 2.0)),
        ]

        # Cancel all our working orders (best-effort)
        try:
            for o in await order_list(self.client):
                oid = str(o.get("order_id") or "")
                if oid:
                    with contextlib.suppress(Exception):
                        await order_cancel(self.client, order_id=oid)
        except Exception:
            pass

        # Place fresh quotes
        for (bp, ap, sz) in levels:
            with contextlib.suppress(Exception):
                await order_place(self.client, self.sym, "buy", bp, sz, tif="GTC")
            with contextlib.suppress(Exception):
                await order_place(self.client, self.sym, "sell", ap, sz, tif="GTC")

    async def run(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            if now - self._last_refresh >= 0.1:
                await self._refresh_quotes(now)
                self._last_refresh = now
            await asyncio.sleep(0.01 + random.random() * 0.01)


class RandomTaker(Agent):
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, rate: float):
        super().__init__(name, client, sym, tape)
        self.rate = rate

    async def run(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(poisson_interval(self.rate))
            bb, ba = await self.tape.get_bbo()
            if bb is None and ba is None:
                continue
            side = "buy" if random.random() < 0.5 else "sell"
            if side == "buy" and ba is not None:
                px = ba + random.choice([0, 0, 1])
            elif side == "sell" and bb is not None:
                px = bb - random.choice([0, 0, 1])
            else:
                lp = await self.tape.last_price() or 100
                px = lp + (1 if side == "buy" else -1)
            qty = random.randint(1, 5)
            with contextlib.suppress(Exception):
                await order_place(self.client, self.sym, side, px, qty, tif="IOC")


class MomentumTaker(Agent):
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, rate: float = 5.0):
        super().__init__(name, client, sym, tape)
        self.base_rate = rate

    async def run(self) -> None:
        while not self._stop.is_set():
            # adapt rate based on recent volatility
            async with self.tape._lock:
                prints = list(self.tape.last_prints)
            rate = self.base_rate
            if len(prints) >= 5:
                now = time.monotonic()
                recent = [px for (ts, px, _q) in prints if ts > now - 1.0]
                if len(recent) >= 3:
                    mu = sum(recent) / len(recent)
                    var = sum((p - mu) ** 2 for p in recent) / max(1, len(recent) - 1)
                    sd = math.sqrt(var)
                    rate = clamp(self.base_rate + 0.5 * sd, 2.0, 15.0)
            await asyncio.sleep(poisson_interval(rate))

            async with self.tape._lock:
                arr = list(self.tape.last_prints[-8:])
            if len(arr) < 3:
                continue
            p0 = arr[0][1]
            p1 = arr[-1][1]
            side = "buy" if p1 > p0 else "sell"
            bb, ba = await self.tape.get_bbo()
            if side == "buy" and ba is not None:
                px = ba
            elif side == "sell" and bb is not None:
                px = bb
            else:
                continue
            qty = random.randint(1, 4)
            with contextlib.suppress(Exception):
                await order_place(self.client, self.sym, side, px, qty, tif="IOC")


class MeanReverter(Agent):
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, rate: float = 4.0):
        super().__init__(name, client, sym, tape)
        self.rate = rate

    async def run(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(poisson_interval(self.rate))
            lp = await self.tape.last_price()
            if lp is None:
                continue
            if lp > 102:
                side = "sell"
            elif lp < 98:
                side = "buy"
            else:
                continue
            bb, ba = await self.tape.get_bbo()
            if side == "sell" and bb is not None:
                px = max(bb, lp - 1)
            elif side == "buy" and ba is not None:
                px = min(ba, lp + 1)
            else:
                px = lp
            qty = random.randint(1, 3)
            with contextlib.suppress(Exception):
                await order_place(self.client, self.sym, side, px, qty, tif="IOC")


# --- Orchestrator ---

async def run_flow(base_url: str, sym: str, tps: float, token: Optional[str], runtime: float) -> None:
    client = MarketClient(base_url)
    # Handshake; set token if provided
    await client.handshake(token=token)
    # Optional login; keep payload minimal if server requires it
    with contextlib.suppress(Exception):
        await req(client, "auth.login", {"api_key": "TEST", "nonce": "1", "sig": "NONE"})

    tape = Tape()
    # Seed BBO once
    with contextlib.suppress(Exception):
        snap = await book_get(client, sym, depth=5)
        payload = snap.get("payload", {})
        bids = payload.get("bids", [])
        asks = payload.get("asks", [])
        bb = pick_int_around(float(bids[0][0])) if bids else None
        ba = pick_int_around(float(asks[0][0])) if asks else None
        await tape.set_bbo(bb, ba)

    # Start observer polling task
    obs_task = asyncio.create_task(observer_task(client, sym, tape), name="observer")

    # Rate split among agents
    target_tps = clamp(tps, 8.0, 40.0)
    rand_rate = target_tps * 0.60
    momo_rate = max(3.0, target_tps * 0.25)
    meanrev_rate = max(2.0, target_tps * 0.15)

    agents: List[Agent] = [
        MarketMaker("MM-1", client, sym, tape, base_size=6),
        MarketMaker("MM-2", client, sym, tape, base_size=8),
        RandomTaker("RT", client, sym, tape, rate=rand_rate),
        MomentumTaker("MoT", client, sym, tape, rate=momo_rate),
        MeanReverter("MR", client, sym, tape, rate=meanrev_rate),
    ]

    agent_tasks = [asyncio.create_task(a.run(), name=a.name) for a in agents]

    # Periodic status
    async def reporter() -> None:
        t0 = time.monotonic()
        while True:
            if runtime > 0 and (time.monotonic() - t0) >= runtime:
                break
            async with tape._lock:
                bb, ba = tape.best_bid, tape.best_ask
                lp = tape.last_prints[-1][1] if tape.last_prints else None
            if lp is not None and bb is not None and ba is not None:
                spread = ba - bb
                print(f"[md] last={lp} bb={bb} ba={ba} spread={spread} mid~{(bb+ba)/2:.1f}")
            await asyncio.sleep(1.0)

    rep_task = asyncio.create_task(reporter(), name="reporter")

    # Cancellation handling
    stop_event = asyncio.Event()

    def _handle_stop():
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, _handle_stop)

    # Await runtime or signal
    if runtime > 0:
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=runtime)
        except asyncio.TimeoutError:
            pass
    else:
        await stop_event.wait()

    print("\nShutting down agents...")
    for a in agents:
        await a.stop()
    for t in agent_tasks:
        t.cancel()
        with contextlib.suppress(Exception):
            await t
    rep_task.cancel()
    with contextlib.suppress(Exception):
        await rep_task
    obs_task.cancel()
    with contextlib.suppress(Exception):
        await obs_task

    with contextlib.suppress(Exception):
        await client.aclose()


def main() -> None:
    ap = argparse.ArgumentParser(description="Order flow generator (MarketClient)")
    ap.add_argument("--base-url", default=os.environ.get("HFT_BASE_URL", "http://hft-simulator.fr"))
    ap.add_argument("--token", default=os.environ.get("HFT_SERVER_TOKEN"))
    ap.add_argument("--sym", default=os.environ.get("HFT_DEMO_SYM", "AAPL"))
    ap.add_argument("--tps", type=float, default=20.0)
    ap.add_argument("--runtime", type=float, default=0.0, help="0 = until Ctrl-C")
    args = ap.parse_args()

    print(f"Connecting to {args.base_url} (token={'set' if args.token else 'handshake'})")
    asyncio.run(run_flow(args.base_url, args.sym, args.tps, args.token, args.runtime))


if __name__ == "__main__":
    main()
