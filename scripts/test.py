#!/usr/bin/env python3
"""Async order flow generator using MarketClient.

Spawns several agents that place/cancel/replace orders via the bridge server
using the MarketClient HTTP+WS API. Behavior mirrors scripts/order_flow.py:

- 2x MarketMakers quoting around a drifting mid near 100 with 1–2% spread
- 1x RandomTaker sending marketable IOC orders
- 1x MomentumTaker reacting to short-term moves
- 1x MeanReverter fading deviations from 100

Target feel: ~10–30 trades/s.

Usage:
  python scripts/test.py --base-url http://127.0.0.1:8000 --sym AAPL --tps 20 --runtime 0

Notes:
- Uses MarketClient to login via /login and perform requests over HTTP.
- Maintains BBO by periodically polling book.get (0.2s); MD streaming is optional.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import hashlib
import hmac
import math
import os
import random
import signal
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


from alodenhftmarketclient import MarketClient  # type: ignore


Json = Dict[str, Any]
ADMIN_CASH_SUBUNITS = 100_000_000  # $1,000,000 represented in cents
ADMIN_POSITION_QTY = 1_000_000


def response_payload(resp: Json) -> Json:
    payload = resp.get("payload")
    return payload if isinstance(payload, dict) else {}


def compute_passkey_proof(admin_key: str, nonce_b64: str) -> str:
    try:
        nonce = base64.b64decode(nonce_b64)
    except Exception as exc:  # pragma: no cover - defensive
        raise ValueError("Invalid nonce in passkey challenge") from exc
    digest = hmac.new(admin_key.encode("utf-8"), nonce, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def extract_symbol_name(entry: Any) -> Optional[str]:
    if not isinstance(entry, dict):
        return None
    return (
        entry.get("sym")
        or entry.get("symbol")
        or entry.get("name")
    )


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


@dataclass
class BookState:
    seq: int = 0
    bids: Dict[str, int] = field(default_factory=dict)
    asks: Dict[str, int] = field(default_factory=dict)
    snapshot_id: str = ""


class BookTracker:
    """Maintains a local book using MD deltas, mirroring the website logic."""

    def __init__(self, client: MarketClient, sym: str, tape: Tape, depth: int = 50) -> None:
        self.client = client
        self.sym = sym
        self.tape = tape
        self.depth = depth
        self._state: Optional[BookState] = None
        self._lock = asyncio.Lock()

    async def sync_snapshot(self) -> None:
        resp = await book_get(self.client, self.sym, depth=self.depth)
        payload = response_payload(resp)
        state = BookState(
            seq=int(payload.get("seq") or 0),
            bids=self._levels_to_map(payload.get("bids", [])),
            asks=self._levels_to_map(payload.get("asks", [])),
            snapshot_id=str(payload.get("snapshot_id") or ""),
        )
        async with self._lock:
            self._state = state
        await self._publish_best(state)

    async def on_md_event(self, evt: Json) -> None:
        if not isinstance(evt, dict):
            return
        if evt.get("type") != "event":
            return
        op = evt.get("op")
        if op == "book.delta":
            await self._handle_book_delta(evt.get("payload") or {})
        elif op in {"trade.print", "TRANSACTION"}:
            await self._handle_trade(evt.get("payload") or {})

    async def _handle_book_delta(self, payload: Json) -> None:
        sym = payload.get("sym")
        if sym != self.sym:
            return
        prev_seq = int(payload.get("prev_seq") or 0)
        snap_id = str(payload.get("snapshot_id") or "")
        need_resync = False
        async with self._lock:
            state = self._state
            if (
                state is None
                or (state.seq and prev_seq and prev_seq != state.seq)
                or (state.snapshot_id and snap_id and snap_id != state.snapshot_id)
            ):
                need_resync = True
        if need_resync:
            await self.sync_snapshot()
            return
        async with self._lock:
            state = self._state
            if state is None:
                state = BookState()
                self._state = state
            for price, qty in payload.get("bids_upsert", []):
                state.bids[str(price)] = int(float(qty))
            for price, qty in payload.get("asks_upsert", []):
                state.asks[str(price)] = int(float(qty))
            for price in payload.get("bids_remove", []):
                state.bids.pop(str(price), None)
            for price in payload.get("asks_remove", []):
                state.asks.pop(str(price), None)
            seq = payload.get("seq")
            state.seq = int(seq) if seq is not None else state.seq + 1
            if snap_id:
                state.snapshot_id = snap_id
            best = self._best_prices(state)
        await self._publish_best_from_tuple(best)

    async def _handle_trade(self, payload: Json) -> None:
        sym = payload.get("sym")
        if sym != self.sym:
            return
        price = self._price_to_int(payload.get("price"))
        qty_raw = payload.get("qty")
        try:
            qty = int(qty_raw)
        except Exception:
            try:
                qty = int(float(qty_raw))
            except Exception:
                qty = None
        if price is None or qty is None:
            return
        await self.tape.add_trade(price, qty)

    def _levels_to_map(self, levels: Any) -> Dict[str, int]:
        out: Dict[str, int] = {}
        if not isinstance(levels, list):
            return out
        for item in levels:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            price, qty = item[0], item[1]
            try:
                out[str(price)] = int(float(qty))
            except Exception:
                continue
        return out

    def _best_prices(self, state: BookState) -> Tuple[Optional[int], Optional[int]]:
        best_bid: Optional[int] = None
        best_ask: Optional[int] = None
        for price, qty in state.bids.items():
            if qty <= 0:
                continue
            px = self._price_to_int(price)
            if px is None:
                continue
            if best_bid is None or px > best_bid:
                best_bid = px
        for price, qty in state.asks.items():
            if qty <= 0:
                continue
            px = self._price_to_int(price)
            if px is None:
                continue
            if best_ask is None or px < best_ask:
                best_ask = px
        return best_bid, best_ask

    def _price_to_int(self, value: Any) -> Optional[int]:
        try:
            return pick_int_around(float(value))
        except Exception:
            return None

    async def _publish_best(self, state: BookState) -> None:
        await self._publish_best_from_tuple(self._best_prices(state))

    async def _publish_best_from_tuple(self, best: Tuple[Optional[int], Optional[int]]) -> None:
        bid, ask = best
        await self.tape.set_bbo(bid, ask)
        if bid is not None and ask is not None:
            async with self.tape._lock:
                self.tape.target_mid = 0.5 * (bid + ask)
class OrderRateLimiter:
    """Token bucket limiting total order placements per second."""

    def __init__(self, rate_per_s: float, *, burst: Optional[float] = None) -> None:
        if rate_per_s <= 0:
            raise ValueError("TPS must be > 0")
        self.rate = float(rate_per_s)
        self.capacity = float(burst) if burst and burst > 0 else max(1.0, self.rate)
        self.tokens = self.capacity
        self._lock = asyncio.Lock()
        self._last = time.monotonic()

    async def acquire(self) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                elapsed = now - self._last
                self._last = now
                self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return
                deficit = 1.0 - self.tokens
                wait = deficit / self.rate if self.rate > 0 else 0.1
            await asyncio.sleep(wait)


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

async def req(
    client: MarketClient,
    op: str,
    payload: Optional[Json] = None,
    *,
    timeout: float = 5.0,
    as_role: Optional[str] = None,
) -> Json:
    # Prefer high-level send if available, else use api_request
    if hasattr(client, "send"):
        return await client.send(op, payload or {}, timeout=timeout, as_role=as_role)  # type: ignore[attr-defined]
    return await client.api_request(op, payload or {}, timeout=timeout, as_role=as_role)


async def book_get(client: MarketClient, sym: str, depth: int = 5) -> Json:
    return await req(client, "book.get", {"sym": sym, "depth": depth, "side": "both"})


async def order_place(
    client: MarketClient,
    sym: str,
    side: str,
    price: int,
    qty: int,
    tif: str = "GTC",
    type_: str = "limit",
    *,
    rate_limiter: Optional[OrderRateLimiter] = None,
) -> Json:
    if rate_limiter is not None:
        await rate_limiter.acquire()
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


# --- Agents ---

class Agent:
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, rate_limiter: OrderRateLimiter):
        self.name = name
        self.client = client
        self.sym = sym
        self.tape = tape
        self.rate_limiter = rate_limiter
        self._stop = asyncio.Event()

    async def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        raise NotImplementedError


class MarketMaker(Agent):
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, rate_limiter: OrderRateLimiter, base_size: int = 5):
        super().__init__(name, client, sym, tape, rate_limiter)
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
                await order_place(self.client, self.sym, "buy", bp, sz, tif="GTC", rate_limiter=self.rate_limiter)
            with contextlib.suppress(Exception):
                await order_place(self.client, self.sym, "sell", ap, sz, tif="GTC", rate_limiter=self.rate_limiter)

    async def run(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            if now - self._last_refresh >= 0.1:
                await self._refresh_quotes(now)
                self._last_refresh = now
            await asyncio.sleep(0.01 + random.random() * 0.01)


class RandomTaker(Agent):
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, rate_limiter: OrderRateLimiter, rate: float):
        super().__init__(name, client, sym, tape, rate_limiter)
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
                await order_place(self.client, self.sym, side, px, qty, tif="IOC", rate_limiter=self.rate_limiter)


class MomentumTaker(Agent):
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, rate_limiter: OrderRateLimiter, rate: float = 5.0):
        super().__init__(name, client, sym, tape, rate_limiter)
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
                await order_place(self.client, self.sym, side, px, qty, tif="IOC", rate_limiter=self.rate_limiter)


class MeanReverter(Agent):
    def __init__(self, name: str, client: MarketClient, sym: str, tape: Tape, rate_limiter: OrderRateLimiter, rate: float = 4.0):
        super().__init__(name, client, sym, tape, rate_limiter)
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
                await order_place(self.client, self.sym, side, px, qty, tif="IOC", rate_limiter=self.rate_limiter)


# --- Admin bootstrap -------------------------------------------------------

async def bootstrap_admin_account(
    client: MarketClient,
    user_id: Optional[str],
    admin_key: Optional[str],
    *,
    cash_subunits: int = ADMIN_CASH_SUBUNITS,
    per_symbol_qty: int = ADMIN_POSITION_QTY,
) -> None:
    if not admin_key:
        raise RuntimeError("Admin key required. Provide via --admin-key or ADMIN_KEY env var.")
    if not user_id:
        raise RuntimeError("Login did not return a user id; cannot grant admin resources.")

    print(f"[admin] Requesting admin access for {user_id}")
    challenge = response_payload(
        await req(client, "admin.passkey.challenge", {}, as_role="admin")
    )
    challenge_id = challenge.get("challenge_id")
    nonce = challenge.get("nonce")
    if not (challenge_id and nonce):
        raise RuntimeError("Admin challenge response missing challenge_id/nonce")
    proof = compute_passkey_proof(admin_key, nonce)
    verify = response_payload(
        await req(
            client,
            "admin.passkey.verify",
            {"challenge_id": challenge_id, "proof": proof},
            as_role="admin",
        )
    )
    if not verify.get("is_admin"):
        raise RuntimeError("Admin verification failed")
    print(f"[admin] Verified admin status (already_admin={bool(verify.get('already_admin'))})")

    await req(
        client,
        "admin.cash.add",
        {"user": user_id, "amount_subunits": str(cash_subunits)},
        as_role="admin",
    )
    dollars = cash_subunits / 100.0
    print(f"[admin] Granted ${dollars:,.0f} cash to {user_id}")

    symbols = await client.get_symbols(force_refresh=True)
    granted = 0
    for entry in symbols:
        sym = extract_symbol_name(entry)
        if not sym:
            continue
        await req(
            client,
            "admin.portfolio.add",
            {"user": user_id, "sym": sym, "qty": per_symbol_qty},
            as_role="admin",
        )
        granted += 1
    print(f"[admin] Granted {per_symbol_qty:,} shares for {granted} symbols")


# --- Orchestrator ---

async def run_flow(base_url: str, sym: str, tps: float, runtime: float, admin_key: Optional[str]) -> None:
    client = MarketClient(base_url)
    info = await client.login()
    print(f"[login] status={info.status} user={info.user} session={info.session}")
    await bootstrap_admin_account(client, info.user, admin_key)
    if tps <= 0:
        raise ValueError("TPS must be greater than 0")
    rate_limiter = OrderRateLimiter(tps)

    tape = Tape()
    book_tracker = BookTracker(client, sym, tape)
    await book_tracker.sync_snapshot()
    try:
        await client.connect_md(symbols=[sym], on_event=book_tracker.on_md_event)
        print(f"[md] Subscribed to {sym} deltas")
    except Exception as exc:
        print(f"[md] Failed to subscribe to MD stream: {exc}. Book updates may stale.")

    # Rate split among agents
    target_tps = float(tps)
    rand_rate = max(0.1, target_tps * 0.60)
    momo_rate = max(0.1, target_tps * 0.25)
    meanrev_rate = max(0.1, target_tps * 0.15)

    agents: List[Agent] = [
        MarketMaker("MM-1", client, sym, tape, rate_limiter, base_size=6),
        MarketMaker("MM-2", client, sym, tape, rate_limiter, base_size=8),
        RandomTaker("RT", client, sym, tape, rate_limiter, rate=rand_rate),
        MomentumTaker("MoT", client, sym, tape, rate_limiter, rate=momo_rate),
        MeanReverter("MR", client, sym, tape, rate_limiter, rate=meanrev_rate),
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
    ap.add_argument("--sym", default=os.environ.get("HFT_DEMO_SYM", "AAPL"))
    ap.add_argument("--tps", type=float, default=20.0, help="Target orders per second (float, >0)")
    ap.add_argument("--runtime", type=float, default=0.0, help="0 = until Ctrl-C")
    ap.add_argument(
        "--admin-key",
        default=os.environ.get("ADMIN_KEY") or os.environ.get("GATEWAY_ADMIN_PASSKEY"),
        help="Admin passkey used for automatic funding (defaults to ADMIN_KEY env var)",
    )
    args = ap.parse_args()
    if args.tps <= 0:
        ap.error("--tps must be greater than 0")

    print(f"Connecting to {args.base_url}")
    asyncio.run(run_flow(args.base_url, args.sym, args.tps, args.runtime, args.admin_key))


if __name__ == "__main__":
    main()
