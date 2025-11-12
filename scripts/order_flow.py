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

# Prefer local package over any installed version




# Global debug toggle (set via --debug)
DEBUG = False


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


# --- Global order rate limiting ---

class RateLimiter:
    def __init__(self, rate_per_s: float, capacity: float = 1.0) -> None:
        self.rate = max(0.0, rate_per_s)
        self.capacity = max(0.0, capacity)
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, amount: float = 1.0) -> None:
        if self.rate <= 0:
            # If disabled, just sleep a bit to avoid tight loops
            await asyncio.sleep(3.0)
            return
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = now - self.updated
                if elapsed > 0:
                    self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
                    self.updated = now
                if self.tokens >= amount:
                    self.tokens -= amount
                    return
                need = max(0.0, amount - self.tokens)
                wait = need / max(self.rate, 1e-6)
                await asyncio.sleep(min(1.0, wait))


_RATE_LIMITER: Optional[RateLimiter] = None


# --- Thin request helpers via MarketClient ---

async def req(client: MarketClient, op: str, payload: Optional[Json] = None, *, timeout: float = 5.0) -> Json:
    # Prefer high-level send if available, else use api_request
    if DEBUG:
        print(f"[req->] op={op} payload={payload or {}} timeout={timeout}")
    try:
        if hasattr(client, "send"):
            resp = await client.send(op, payload or {}, timeout=timeout)  # type: ignore[attr-defined]
        else:
            resp = await client.api_request(op, payload or {}, timeout=timeout)
        if DEBUG:
            # Print compact view
            status = resp.get("status") if isinstance(resp, dict) else None
            err = resp.get("error") if isinstance(resp, dict) else None
            pl_keys = list((resp.get("payload") or {}).keys()) if isinstance(resp, dict) else []
            print(f"[req<-] op={op} status={status} error={err} payload_keys={pl_keys}")
        return resp
    except Exception as e:
        if DEBUG:
            print(f"[req!!] op={op} error={e}")
        raise


async def book_get(client: MarketClient, sym: str, depth: int = 5) -> Json:
    return await req(client, "book.get", {"sym": sym, "depth": depth, "side": "both"})


async def order_place(client: MarketClient, sym: str, side: str, price: int, qty: int, tif: str = "GTC", type_: str = "limit") -> Json:
    # Global rate limiting to prevent order spam across all agents
    if _RATE_LIMITER is not None:
        await _RATE_LIMITER.acquire(1.0)
    resp = await req(
        client,
        "order.place",
        {"sym": sym, "side": side, "type": type_, "price": str(price), "qty": int(qty), "tif": tif},
    )
    # Print a concise creation line for visibility
    try:
        order_id: Optional[str] = None
        if isinstance(resp, dict):
            payload = resp.get("payload", {}) if isinstance(resp.get("payload"), dict) else {}
            # Try common shapes for order id
            if isinstance(payload.get("order_id"), (str, int)):
                order_id = str(payload["order_id"])
            elif isinstance(payload.get("order"), dict):
                o = payload["order"]
                for key in ("order_id", "id"):
                    if isinstance(o.get(key), (str, int)):
                        order_id = str(o[key])
                        break
        print(f"[order] {sym} {side} px={price} qty={qty} tif={tif} type={type_} id={order_id or '-'}")
    except Exception:
        # Never let printing disrupt flow
        pass
    return resp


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
            if DEBUG:
                print(f"[md] bbo update bb={bb} ba={ba} (bids={len(bids)} asks={len(asks)})")
        except Exception as e:
            # ignore transient errors
            if DEBUG:
                print(f"[md!!] observer error: {e}")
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
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, base_size: int = 5, refresh_interval: float = 1.2):
        super().__init__(name, client, sym, tape)
        self.base_size = base_size
        self._last_refresh = 0.0
        self.refresh_interval = max(0.5, float(refresh_interval))
        # Track our current resting quotes per side to avoid cancel-all
        self._bid_id: Optional[str] = None
        self._ask_id: Optional[str] = None
        self._bid_px: Optional[int] = None
        self._ask_px: Optional[int] = None

    async def _estimate_mid(self) -> float:
        async with self.tape._lock:
            if self.tape.last_prints:
                return float(self.tape.last_prints[-1][1])
            bb, ba = self.tape.best_bid, self.tape.best_ask
            if bb is not None and ba is not None:
                return 0.5 * (bb + ba)
            return float(self.tape.target_mid)

    async def _refresh_quotes(self, now: float) -> None:
        # Start from observed market mid (last trade or BBO mid)
        ref_mid = await self._estimate_mid()

        # Keep quotes very close like a real market: small jitter around ref_mid
        # Bound both locally (±3 ticks from ref) and globally (within [90, 110])
        jitter = random.gauss(0.0, 0.6)  # frequent ±1 tick nudges
        tentative = ref_mid + jitter
        bounded_local = clamp(tentative, ref_mid - 3.0, ref_mid + 3.0)
        new_mid = clamp(bounded_local, 90.0, 110.0)

        async with self.tape._lock:
            self.tape.target_mid = new_mid
            mid = self.tape.target_mid

        # Prefer 1-tick spread, occasional 2-tick
        total_spread = random.choice([1, 1, 1, 2])
        half_spread = max(1, total_spread // 2)
        b1 = safe_price(mid - half_spread)
        a1 = safe_price(mid + half_spread)
        if a1 <= b1:
            a1 = b1 + 1

        # Keep a single level per side to avoid order spam
        levels = [
            (b1, a1, self.base_size),
        ]

        # Helper to extract order id from response payload
        def _extract_order_id(resp: Json) -> Optional[str]:
            payload = resp.get("payload") if isinstance(resp, dict) else None
            if isinstance(payload, dict):
                if isinstance(payload.get("order_id"), (str, int)):
                    return str(payload.get("order_id"))
                if isinstance(payload.get("order"), dict):
                    o = payload.get("order")
                    if isinstance(o.get("order_id"), (str, int)):
                        return str(o.get("order_id"))
                    if isinstance(o.get("id"), (str, int)):
                        return str(o.get("id"))
            if isinstance(resp.get("order_id"), (str, int)):
                return str(resp.get("order_id"))
            return None

        bp, ap, sz = levels[0]

        # Bid side: if price changed or no order, place new first, then cancel old
        if self._bid_px != bp or not self._bid_id:
            try:
                resp_b = await order_place(self.client, self.sym, "buy", bp, sz, tif="GTC")
                bid_id = _extract_order_id(resp_b)
                if bid_id:
                    old_id = self._bid_id
                    self._bid_id, self._bid_px = bid_id, bp
                    if old_id and old_id != bid_id:
                        with contextlib.suppress(Exception):
                            await order_cancel(self.client, order_id=old_id)
                if DEBUG:
                    print(f"[{self.name}] bid px={bp} qty={sz} id={self._bid_id}")
            except Exception as e:
                if DEBUG:
                    print(f"[{self.name}!!] place bid failed px={bp} qty={sz} err={e}")

        # Ask side: same logic
        if self._ask_px != a1 or not self._ask_id:
            try:
                resp_a = await order_place(self.client, self.sym, "sell", a1, sz, tif="GTC")
                ask_id = _extract_order_id(resp_a)
                if ask_id:
                    old_id = self._ask_id
                    self._ask_id, self._ask_px = ask_id, a1
                    if old_id and old_id != ask_id:
                        with contextlib.suppress(Exception):
                            await order_cancel(self.client, order_id=old_id)
                if DEBUG:
                    print(f"[{self.name}] ask px={a1} qty={sz} id={self._ask_id}")
            except Exception as e:
                if DEBUG:
                    print(f"[{self.name}!!] place ask failed px={a1} qty={sz} err={e}")

    async def run(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            if now - self._last_refresh >= self.refresh_interval:
                await self._refresh_quotes(now)
                self._last_refresh = now
            # Light sleep to yield; refresh cadence controlled by refresh_interval
            await asyncio.sleep(0.1)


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
            try:
                resp = await order_place(self.client, self.sym, side, px, qty, tif="IOC")
                if DEBUG:
                    print(f"[{self.name}] IOC {side} px={px} qty={qty} resp={resp.get('status', resp)}")
            except Exception as e:
                if DEBUG:
                    print(f"[{self.name}!!] IOC failed side={side} px={px} qty={qty} err={e}")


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
                    # Nudge rate with volatility but keep it modest; no hard high minimum
                    rate = clamp(self.base_rate + 0.5 * sd, 0.05, 2.0)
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
            try:
                resp = await order_place(self.client, self.sym, side, px, qty, tif="IOC")
                if DEBUG:
                    print(f"[{self.name}] IOC {side} px={px} qty={qty} resp={resp.get('status', resp)}")
            except Exception as e:
                if DEBUG:
                    print(f"[{self.name}!!] IOC failed side={side} px={px} qty={qty} err={e}")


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

async def run_flow(base_url: str, sym: str, tps: float, token_maker: Optional[str], token_taker: Optional[str], runtime: float) -> None:
    # Create two independent sessions to avoid SMP self-match: one for makers, one for takers
    makers_client = MarketClient(base_url)
    takers_client = MarketClient(base_url)

    # Handshakes
    hs_m = await makers_client.handshake(token=token_maker)
    hs_t = await takers_client.handshake(token=(token_taker or token_maker))
    if DEBUG:
        print(f"[handshake] makers status={hs_m.status} user_id={hs_m.user_id} admin={hs_m.is_admin}")
        print(f"[handshake] takers status={hs_t.status} user_id={hs_t.user_id} admin={hs_t.is_admin}")

    # Optional login for both sessions (best-effort)
    with contextlib.suppress(Exception):
        if DEBUG:
            print("[auth] makers auth.login...")
        await req(makers_client, "auth.login", {"api_key": "TEST", "nonce": "1", "sig": "NONE"})
    with contextlib.suppress(Exception):
        if DEBUG:
            print("[auth] takers auth.login...")
        await req(takers_client, "auth.login", {"api_key": "TEST", "nonce": "2", "sig": "NONE"})

    tape = Tape()
    # Seed BBO once
    with contextlib.suppress(Exception):
        snap = await book_get(makers_client, sym, depth=5)
        payload = snap.get("payload", {})
        bids = payload.get("bids", [])
        asks = payload.get("asks", [])
        bb = pick_int_around(float(bids[0][0])) if bids else None
        ba = pick_int_around(float(asks[0][0])) if asks else None
        await tape.set_bbo(bb, ba)

    # Start observer polling task
    obs_task = asyncio.create_task(observer_task(makers_client, sym, tape), name="observer")

    # Global order placement rate limiter (applies to all order_place calls)
    global _RATE_LIMITER
    _RATE_LIMITER = RateLimiter(rate_per_s=max(0.0, tps), capacity=1.0)

    # Rate split among taker agents (no hard minimums)
    target_tps = max(0.0, tps)
    rand_rate = target_tps * 0.60
    momo_rate = target_tps * 0.25
    meanrev_rate = target_tps * 0.15

    agents: List[Agent] = [
        # Makers on makers_client
        MarketMaker("MM-1", makers_client, sym, tape, base_size=6, refresh_interval=3.5),
        MarketMaker("MM-2", makers_client, sym, tape, base_size=8, refresh_interval=3.5),
        # Takers on takers_client to ensure actual prints
        RandomTaker("RT", takers_client, sym, tape, rate=rand_rate),
        MomentumTaker("MoT", takers_client, sym, tape, rate=momo_rate),
        MeanReverter("MR", takers_client, sym, tape, rate=meanrev_rate),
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
        await makers_client.aclose()
    with contextlib.suppress(Exception):
        await takers_client.aclose()


def main() -> None:
    ap = argparse.ArgumentParser(description="Order flow generator (MarketClient)")
    ap.add_argument("--base-url", default=os.environ.get("HFT_BASE_URL", "https://hft-simulator.fr"))
    ap.add_argument("--token", default=os.environ.get("HFT_SERVER_TOKEN"), help="JWT for makers (and takers if --taker-token not set)")
    ap.add_argument("--taker-token", default=os.environ.get("HFT_TAKER_TOKEN"), help="Optional JWT for takers session")
    ap.add_argument("--sym", default=os.environ.get("HFT_DEMO_SYM", "AAPL"))
    ap.add_argument("--tps", type=float, default=0.3, help="Target orders/sec (global limit)")
    ap.add_argument("--runtime", type=float, default=0.0, help="0 = until Ctrl-C")
    ap.add_argument("--debug", action="store_true", help="Enable verbose debug prints")
    args = ap.parse_args()

    # Set global debug flag
    global DEBUG
    DEBUG = bool(args.debug)

    print(f"Connecting to {args.base_url} (makers_token={'set' if args.token else 'handshake'}, takers_token={'set' if args.taker_token else 'makers'}) debug={DEBUG}")
    asyncio.run(run_flow(args.base_url, args.sym, args.tps, args.token, args.taker_token, args.runtime))


if __name__ == "__main__":
    main()
