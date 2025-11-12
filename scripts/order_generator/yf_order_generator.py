#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import math
import os
import random
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple


# Ensure we can import order_flow_manager utilities when run from scripts/
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_HERE, os.pardir, os.pardir))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    from client_utils import MarketClient, req, get_bbo, new_client  # type: ignore
except Exception as e:
    raise ImportError(f"Failed to import MarketClient utilities from order_flow_manager: {e}")


Json = Dict[str, Any]


# ----------------------------
# Configuration & Parameters
# ----------------------------

@dataclass
class ConnCfg:
    base_url: str = os.environ.get("HFT_BASE_URL", "https://hft-simulator.fr")
    symbol: str = os.environ.get("HFT_SYMBOL", "AAPL")
    token_maker: Optional[str] = os.environ.get("HFT_TOKEN_MAKER")
    token_taker_buy: Optional[str] = os.environ.get("HFT_TOKEN_TAKER_BUY")
    token_taker_sell: Optional[str] = os.environ.get("HFT_TOKEN_TAKER_SELL")


@dataclass
class YFCfg:
    enabled: bool = True
    refresh_min_sec: float = 60.0
    refresh_max_sec: float = 120.0
    lookback_minutes: int = 90
    min_vol_annual: float = 0.05
    max_vol_annual: float = 1.00


@dataclass
class GenCfg:
    seed: int = 42
    dt: float = 0.25
    kappa: float = 0.15  # OU mean reversion to target mid
    tick: float = 0.01
    global_tps: float = 15.0
    # Spread baseline factor phi in [0.30, 0.60]
    phi: float = 0.40
    phi_min: float = 0.25
    phi_max: float = 0.60
    # Sizes
    size_mean: float = 1.0
    size_fill_mean: float = 0.8
    size_min: float = 0.1
    size_max: float = 5.0
    # TTL
    ttl_mean: float = 6.0
    # Self-trade intensity target ~0.4 Hz
    lambda0: float = 0.4
    lambda_k: float = 0.05  # feedback learning rate
    c_vol: float = 0.3  # sensitivity to vol z-score
    # Controls cadence
    control_sec: float = 3.0
    telemetry_sec: float = 5.0
    # Passive churn
    churn_prob_per_s: float = 0.02
    # Depth quoting
    depth_levels: int = 3  # additional levels per side (k=2..K)
    depth_decay: float = 0.6
    per_level_target: int = 2  # maintain up to N orders per side per price
    max_creations_per_step: int = 10  # safety cap per step
    max_cancels_per_step: int = 15  # safety cap for pruning
    # Vol stress widen trigger
    widen_jump_threshold: float = 0.25  # widen if sigma_ann jumps > 25%
    widen_factor: float = 1.3
    # Volatility shaping
    vol_multiplier: float = 1.0  # multiplies yfinance-derived vol
    target_daily_vol: Optional[float] = None  # e.g., 0.02 for ~2% daily
    target_annual_vol: Optional[float] = None  # e.g., 0.32 for ~32% annual
    vol_smoothing: float = 1.0  # 0..1, 1 = immediate apply
    # Absolute spread targeting (currency units). Total spread range.
    spread_abs_min: float = 0.10
    spread_abs_max: float = 0.20


@dataclass
class RunCfg:
    runtime_sec: float = 0.0  # 0 for infinite


# ----------------------------
# Helpers
# ----------------------------

def now_mono() -> float:
    return time.monotonic()


def expovariate(mean: float) -> float:
    if mean <= 0:
        return 0.0
    lam = 1.0 / mean
    u = random.random()
    return -math.log(max(1e-12, 1.0 - u)) / lam


def round_to_tick(x: float, tick: float) -> float:
    if tick <= 0:
        return float(int(round(x)))
    return round(x / tick) * tick


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


class RateLimiter:
    def __init__(self, rate_per_s: float, capacity: float = 1.0) -> None:
        self.rate = max(0.0, rate_per_s)
        self.capacity = max(0.0, capacity)
        self.tokens = self.capacity
        self.updated = now_mono()
        self._lock = asyncio.Lock()

    async def acquire(self, amount: float = 1.0) -> None:
        if self.rate <= 0:
            await asyncio.sleep(0.5)
            return
        async with self._lock:
            while True:
                t = now_mono()
                dt = t - self.updated
                if dt > 0:
                    self.tokens = min(self.capacity, self.tokens + dt * self.rate)
                    self.updated = t
                if self.tokens >= amount:
                    self.tokens -= amount
                    return
                need = max(0.0, amount - self.tokens)
                wait = need / max(self.rate, 1e-6)
                await asyncio.sleep(min(1.0, wait))


# ----------------------------
# YFinance fetcher
# ----------------------------

@dataclass
class YFState:
    target_mid: Optional[float] = None
    sigma_ann: Optional[float] = None
    sigma_sec_abs: Optional[float] = None
    t_refresh: float = 0.0


class YFFetcher:
    def __init__(self, sym: str, yfcfg: YFCfg) -> None:
        self.sym = sym
        self.cfg = yfcfg
        self._have_yf = False
        self._yf = None
        self._z_hist: List[Tuple[float, float]] = []  # (t, sigma_sec_abs)
        with contextlib.suppress(Exception):
            import yfinance as yf  # type: ignore
            self._yf = yf
            self._have_yf = True

    def _compute_sigma(self, closes: List[float], lookback: int) -> Optional[float]:
        if not closes or len(closes) < (lookback + 1):
            return None
        # Use last lookback_minutes window for log returns
        arr = closes[-(lookback + 1) :]
        rets: List[float] = []
        for i in range(1, len(arr)):
            a = arr[i - 1]
            b = arr[i]
            if a and b and a > 0 and b > 0:
                rets.append(math.log(b / a))
        if len(rets) < 2:
            return None
        mu = sum(rets) / len(rets)
        var = sum((x - mu) ** 2 for x in rets) / max(1, len(rets) - 1)
        std = math.sqrt(max(0.0, var))
        return std

    async def refresh(self) -> Optional[YFState]:
        if not self.cfg.enabled:
            return None
        t0 = now_mono()
        mid: Optional[float] = None
        sigma_ann: Optional[float] = None
        sigma_sec_abs: Optional[float] = None
        if self._have_yf and self._yf is not None:
            def _blocking_fetch() -> Tuple[Optional[float], Optional[float]]:
                try:
                    T = self._yf.Ticker(self.sym)
                    period = f"{max(1, int(self.cfg.lookback_minutes + 5))}m"
                    df = T.history(period=period, interval="1m", auto_adjust=False)
                    closes = [float(x) for x in list(df["Close"].values)] if "Close" in df.columns else []
                    if closes:
                        mid_val = closes[-1]
                    else:
                        mid_val = None
                    sigma_min = self._compute_sigma(closes, self.cfg.lookback_minutes)
                    if sigma_min is None:
                        return mid_val, None
                    sigma_ann_local = float(sigma_min) * math.sqrt(252.0 * 6.5 * 60.0)
                    sigma_ann_local = clamp(sigma_ann_local, self.cfg.min_vol_annual, self.cfg.max_vol_annual)
                    return mid_val, sigma_ann_local
                except Exception:
                    return None, None

            loop = asyncio.get_running_loop()
            mid, sigma_ann = await loop.run_in_executor(None, _blocking_fetch)

        # Fallbacks if yfinance not available or fetch failed
        if mid is None:
            mid = None  # leave None; caller should fallback to market mid/default
        if sigma_ann is None:
            sigma_ann = 0.20

        # Per-second absolute sigma
        trading_seconds = 252.0 * 6.5 * 3600.0
        sigma_sec_abs = float(sigma_ann) * float(mid if mid is not None else 100.0) / math.sqrt(trading_seconds)

        st = YFState(target_mid=mid, sigma_ann=sigma_ann, sigma_sec_abs=sigma_sec_abs, t_refresh=t0)
        self._z_hist.append((t0, sigma_sec_abs))
        # prune history older than 10 minutes
        cut = t0 - 600.0
        while self._z_hist and self._z_hist[0][0] < cut:
            self._z_hist.pop(0)
        return st

    def zscore_sigma(self, current_sigma: float) -> float:
        if not self._z_hist:
            return 0.0
        vals = [s for (_, s) in self._z_hist]
        mu = sum(vals) / len(vals)
        var = sum((x - mu) ** 2 for x in vals) / max(1, len(vals) - 1)
        std = math.sqrt(max(1e-12, var))
        return (current_sigma - mu) / std if std > 0 else 0.0


# ----------------------------
# Internal order tracking
# ----------------------------

@dataclass
class ActiveOrder:
    id: Optional[str]
    side: str  # "buy" | "sell"
    price_ticks: int
    remaining: float
    expire_at: float
    created_at: float = field(default_factory=now_mono)


class OrderBook:
    def __init__(self) -> None:
        self.bids: Dict[int, List[ActiveOrder]] = {}
        self.asks: Dict[int, List[ActiveOrder]] = {}

    def add(self, ao: ActiveOrder) -> None:
        book = self.bids if ao.side == "buy" else self.asks
        arr = book.setdefault(int(ao.price_ticks), [])
        arr.append(ao)

    def best(self, side: str) -> Optional[Tuple[int, ActiveOrder]]:
        book = self.bids if side == "buy" else self.asks
        if not book:
            return None
        if side == "buy":
            px = max(book.keys())
        else:
            px = min(book.keys())
        arr = book[px]
        return (px, arr[0]) if arr else None

    def pop_best(self, side: str) -> Optional[ActiveOrder]:
        book = self.bids if side == "buy" else self.asks
        if not book:
            return None
        px = max(book.keys()) if side == "buy" else min(book.keys())
        arr = book.get(px, [])
        if not arr:
            return None
        ao = arr.pop(0)
        if not arr:
            book.pop(px, None)
        return ao

    def get_at_price(self, side: str, price_ticks: int) -> Optional[List[ActiveOrder]]:
        book = self.bids if side == "buy" else self.asks
        return book.get(int(price_ticks))

    def has_price(self, side: str, price_ticks: int) -> bool:
        book = self.bids if side == "buy" else self.asks
        return int(price_ticks) in book and len(book[int(price_ticks)]) > 0

    def remove(self, ao: ActiveOrder) -> None:
        book = self.bids if ao.side == "buy" else self.asks
        arr = book.get(int(ao.price_ticks), [])
        try:
            arr.remove(ao)
        except ValueError:
            pass
        if not arr:
            book.pop(int(ao.price_ticks), None)

    def all_orders(self) -> List[ActiveOrder]:
        out: List[ActiveOrder] = []
        for d in (self.bids, self.asks):
            for arr in d.values():
                out.extend(arr)
        return out

    def count(self) -> int:
        return sum(len(v) for v in self.bids.values()) + sum(len(v) for v in self.asks.values())


# ----------------------------
# Generator main
# ----------------------------

class YFOrderGenerator:
    def __init__(self, conn: ConnCfg, yfcfg: YFCfg, gcfg: GenCfg, rcfg: RunCfg) -> None:
        self.conn = conn
        self.yfcfg = yfcfg
        self.gcfg = gcfg
        self.rcfg = rcfg

        self.maker: Optional[MarketClient] = None
        self.taker_buy: Optional[MarketClient] = None
        self.taker_sell: Optional[MarketClient] = None

        self.tick: float = max(1e-9, gcfg.tick)
        self._tick_decimals: int = max(0, -int(f"{self.tick:.12f}".rstrip("0").split(".")[-1].__len__() if "." in f"{self.tick:.12f}" else 0))
        # Price helpers updated after symbol meta
        self._format_price: Callable[[int], str] = lambda p: str(int(round(p * self.tick)))

        self.book = OrderBook()
        self.rate = RateLimiter(gcfg.global_tps, capacity=1.0)
        self.yf = YFFetcher(conn.symbol, yfcfg)

        # YF state
        self.target_mid: float = 100.0
        self.sigma_ann: float = 0.20
        self.sigma_sec_abs: float = 0.20 * self.target_mid / math.sqrt(252 * 6.5 * 3600)
        self.last_sigma_ann: float = self.sigma_ann

        # Simulated mid S
        self.S: float = self.target_mid

        # Self-trade intensity state
        self.lambda0: float = gcfg.lambda0
        self.lambda_burst: float = 1.0
        self.fill_rate_ema: float = 0.0
        self.fill_times: List[float] = []
        self._last_control: float = now_mono()
        self._last_telemetry: float = 0.0

    async def _load_symbol_meta(self, client: MarketClient) -> None:
        # Attempt to get tick/decimals/min_qty/lot from server
        try:
            arr = []
            if hasattr(client, "get_symbols"):
                arr = await client.get_symbols(force_refresh=True)  # type: ignore[attr-defined]
            else:
                resp = await req(client, "symbols.list", {})
                arr = resp.get("payload", {}).get("symbols", [])
            sym = self.conn.symbol
            meta = None
            for s in arr or []:
                if isinstance(s, dict) and s.get("sym") == sym:
                    meta = s
                    break
            if not meta:
                return
            tick_val = meta.get("tick")
            if tick_val is not None:
                self.tick = float(tick_val)
            td = meta.get("tick_decimals")
            if isinstance(td, int):
                self._tick_decimals = max(0, td)
            else:
                # derive from tick
                s = f"{self.tick:.12f}".rstrip("0").rstrip(".")
                self._tick_decimals = len(s.split(".")[-1]) if "." in s else 0
            # format function
            def _fmt(p_ticks: int) -> str:
                return f"{p_ticks * self.tick:.{self._tick_decimals}f}".rstrip("0").rstrip(".")
            self._format_price = _fmt
        except Exception:
            pass

    async def _place(self, client: MarketClient, order: Json, *, source: str = "gen") -> Optional[str]:
        await self.rate.acquire()
        price_ticks = int(order["price"])  # internal in ticks
        qty = order["qty"]
        tif = order.get("tif", "GTC")
        side = order["side"]
        payload = {
            "sym": self.conn.symbol,
            "side": side,
            "type": order.get("type", "limit"),
            "price": self._format_price(price_ticks),
            "qty": int(max(1, round(float(qty)))),
            "tif": tif,
        }
        try:
            resp = await req(client, "order.place", payload)
            order_id: Optional[str] = None
            if isinstance(resp, dict):
                pl = resp.get("payload") if isinstance(resp.get("payload"), dict) else None
                if isinstance(pl, dict):
                    if isinstance(pl.get("order_id"), (str, int)):
                        order_id = str(pl.get("order_id"))
                    elif isinstance(pl.get("order"), dict):
                        od = pl.get("order")
                        for k in ("order_id", "id"):
                            v = od.get(k)
                            if isinstance(v, (str, int)):
                                order_id = str(v)
                                break
            uid = getattr(client, "_user_id", None)
            user_str = f"user={uid}" if uid else "user=-"
            print(f"[create] src={source} {user_str} {self.conn.symbol} {side} px={payload['price']} qty={payload['qty']} tif={payload['tif']} id={order_id or '-'}")
            return order_id
        except Exception:
            return None

    async def _cancel(self, client: MarketClient, order_id: str, *, reason: str = "ttl_expired") -> None:
        payload_variants = (
            {"order_id": order_id},
            {"id": order_id},
        )
        for pl in payload_variants:
            try:
                await req(client, "order.cancel", pl, timeout=3.0)
                print(f"[cancel] id={order_id} reason={reason}")
                return
            except Exception:
                continue

    async def connect(self) -> None:
        # Try base_url as provided; on TLS/connection failure, auto-fallback to alternate scheme
        def _alts(url: str) -> List[str]:
            u = url.strip().rstrip("/")
            if u.startswith("http://"):
                return [u, "https://" + u[len("http://"):]]
            if u.startswith("https://"):
                return [u, "http://" + u[len("https://"):]]
            # assume http if scheme missing
            return ["http://" + u, "https://" + u]

        last_err: Optional[Exception] = None
        chosen: Optional[str] = None
        for base in _alts(self.conn.base_url):
            try:
                self.maker = await new_client(base, token=self.conn.token_maker, connect_md=True, on_cmd_event=None, label="Maker")
                # If we got here, handshake succeeded; reuse this base for other clients
                self.taker_buy = await new_client(base, token=self.conn.token_taker_buy, connect_md=False, on_cmd_event=None, label="TakerBuy")
                self.taker_sell = await new_client(base, token=self.conn.token_taker_sell, connect_md=False, on_cmd_event=None, label="TakerSell")
                chosen = base
                break
            except Exception as e:
                last_err = e
                continue
        if self.maker is None or chosen is None:
            raise RuntimeError(f"Failed to connect to base_url={self.conn.base_url} (tried fallbacks); last_err={last_err}")
        # Update stored base_url to the working one
        self.conn.base_url = chosen
        # Load symbol meta for proper tick/formatting
        await self._load_symbol_meta(self.maker)
        # Seed target mid from book if available
        bb, ba = await get_bbo(self.maker, self.conn.symbol, tick_size=self.tick)
        if bb is not None and ba is not None:
            self.target_mid = 0.5 * (bb + ba) * self.tick
        self.S = self.target_mid

    def _sample_size(self, mean: float) -> float:
        # Exponential clipped to bounds
        u = random.random()
        x = -math.log(max(1e-12, 1.0 - u)) * mean
        return clamp(x, self.gcfg.size_min, self.gcfg.size_max)

    async def _yfinance_refresh_loop(self) -> None:
        if not self.yfcfg.enabled:
            return
        prev_sigma = self.sigma_ann
        while True:
            st = await self.yf.refresh()
            if st is not None:
                # Update target mid if provided
                if st.target_mid is not None:
                    self.target_mid = float(st.target_mid)
                # Base vol from yfinance
                sigma_ann_base = float(st.sigma_ann if st.sigma_ann is not None else self.sigma_ann)
                sigma_ann_base = clamp(sigma_ann_base, self.yfcfg.min_vol_annual, self.yfcfg.max_vol_annual)
                sigma_sec_abs_base = float(st.sigma_sec_abs if st.sigma_sec_abs is not None else self.sigma_sec_abs)

                # Apply multiplier / targets
                mid = float(self.target_mid)
                day_seconds = 6.5 * 3600.0
                year_seconds = 252.0 * day_seconds

                # Start with base
                sigma_ann_new = sigma_ann_base
                sigma_sec_abs_new = sigma_sec_abs_base

                # Target daily/annual overrides
                if self.gcfg.target_daily_vol is not None:
                    v = max(1e-6, float(self.gcfg.target_daily_vol))
                    sigma_sec_abs_new = v * mid / math.sqrt(day_seconds)
                    sigma_ann_new = v * math.sqrt(252.0)
                elif self.gcfg.target_annual_vol is not None:
                    v = max(1e-6, float(self.gcfg.target_annual_vol))
                    sigma_sec_abs_new = v * mid / math.sqrt(year_seconds)
                    sigma_ann_new = v
                # Multiplier
                sigma_sec_abs_new *= max(0.01, float(self.gcfg.vol_multiplier))
                sigma_ann_new *= max(0.01, float(self.gcfg.vol_multiplier))

                # Optional smoothing
                a = clamp(self.gcfg.vol_smoothing, 0.0, 1.0)
                self.sigma_ann = (1.0 - a) * self.sigma_ann + a * sigma_ann_new
                self.sigma_ann = clamp(self.sigma_ann, self.yfcfg.min_vol_annual, self.yfcfg.max_vol_annual)
                self.sigma_sec_abs = (1.0 - a) * self.sigma_sec_abs + a * sigma_sec_abs_new
                # Stress widen on sigma jump
                if prev_sigma > 0 and (self.sigma_ann - prev_sigma) / prev_sigma > self.gcfg.widen_jump_threshold:
                    self.gcfg.phi = clamp(self.gcfg.phi * self.gcfg.widen_factor, self.gcfg.phi_min, self.gcfg.phi_max)
                    # Optionally cancel quotes that are too tight
                    await self._cancel_too_tight_quotes(reason="volatility_widen")
                prev_sigma = self.sigma_ann
            wait = self.yfcfg.refresh_min_sec
            if self.yfcfg.refresh_max_sec > self.yfcfg.refresh_min_sec:
                wait = self.yfcfg.refresh_min_sec + random.random() * (self.yfcfg.refresh_max_sec - self.yfcfg.refresh_min_sec)
            await asyncio.sleep(wait)

    async def _cancel_too_tight_quotes(self, reason: str) -> None:
        # Cancel quotes within current half-spread around S to widen temporarily
        if not self.maker:
            return
        h_base = max(self.tick, self.gcfg.phi * self.sigma_sec_abs)
        h = clamp(h_base, self.tick, 5 * self.tick)
        bid_min = int(round_to_tick((self.S - h) / self.tick, 1.0))
        ask_max = int(round_to_tick((self.S + h) / self.tick, 1.0))
        # Cancel bids above bid_min and asks below ask_max
        to_cancel: List[ActiveOrder] = []
        for px, arr in list(self.book.bids.items()):
            if px >= bid_min:
                to_cancel.extend(list(arr))
        for px, arr in list(self.book.asks.items()):
            if px <= ask_max:
                to_cancel.extend(list(arr))
        for ao in to_cancel:
            if ao.id:
                await self._cancel(self.maker, ao.id, reason=reason)
            self.book.remove(ao)

    async def _place_quote_if_needed(self, side: str, price_ticks: int, size: float, ttl_mean: float) -> None:
        if not self.maker:
            return
        if self.book.has_price(side, price_ticks):
            return
        order = {"side": side, "type": "limit", "tif": "GTC", "price": int(price_ticks), "qty": int(round(size))}
        oid = await self._place(self.maker, order, source="LimitOrderCreated")
        expire = now_mono() + expovariate(ttl_mean)
        ao = ActiveOrder(id=oid, side=side, price_ticks=int(price_ticks), remaining=float(size), expire_at=expire)
        self.book.add(ao)

    async def _ensure_orders_at_price(self, side: str, price_ticks: int, target: int, ttl_mean: float) -> None:
        """Ensure up to `target` active orders at the given price/side.
        Respects a per-step creation budget.
        """
        if not self.maker:
            return
        arr = self.book.get_at_price(side, price_ticks) or []
        while len(arr) < max(1, target) and self._created_this_step < self.gcfg.max_creations_per_step:
            size = self._sample_size(self.gcfg.size_mean)
            order = {"side": side, "type": "limit", "tif": "GTC", "price": int(price_ticks), "qty": int(round(size))}
            oid = await self._place(self.maker, order, source="LimitOrderCreated")
            expire = now_mono() + expovariate(ttl_mean)
            ao = ActiveOrder(id=oid, side=side, price_ticks=int(price_ticks), remaining=float(size), expire_at=expire)
            self.book.add(ao)
            self._created_this_step += 1
            arr = self.book.get_at_price(side, price_ticks) or []

    async def _cancel_expired(self) -> None:
        if not self.maker:
            return
        now = now_mono()
        for ao in list(self.book.all_orders()):
            if now >= ao.expire_at:
                if ao.id:
                    await self._cancel(self.maker, ao.id, reason="ttl_expired")
                self.book.remove(ao)
        # Passive churn
        p = self.gcfg.churn_prob_per_s * self.gcfg.dt
        if random.random() < p and self.book.count() > 0:
            orders = self.book.all_orders()
            ao = random.choice(orders)
            if ao.id and self.maker:
                await self._cancel(self.maker, ao.id, reason="passive_churn")
            self.book.remove(ao)

    async def _prune_outside_prices(self, allowed_bids: set[int], allowed_asks: set[int]) -> None:
        """Cancel a limited number of same-side orders not on the current target ladder.
        Helps keep the effective spread stable and book focused.
        """
        if not self.maker:
            return
        budget = self.gcfg.max_cancels_per_step
        # Bids worse than min allowed bid or not in allowed: cancel first
        for px, arr in list(self.book.bids.items()):
            if budget <= 0:
                break
            if px not in allowed_bids:
                for ao in list(arr):
                    if budget <= 0:
                        break
                    if ao.id:
                        await self._cancel(self.maker, ao.id, reason="superseded")
                    self.book.remove(ao)
                    budget -= 1
        # Asks worse than max allowed ask or not in allowed
        for px, arr in list(self.book.asks.items()):
            if budget <= 0:
                break
            if px not in allowed_asks:
                for ao in list(arr):
                    if budget <= 0:
                        break
                    if ao.id:
                        await self._cancel(self.maker, ao.id, reason="superseded")
                    self.book.remove(ao)
                    budget -= 1

    async def _self_trade_step(self) -> None:
        # NHPP via thinning on dt grid: probability per step
        lam_t = self.lambda0
        # Add vol sensitivity via z-score of sigma_sec_abs
        z = self.yf.zscore_sigma(self.sigma_sec_abs)
        lam_t *= (1.0 + self.gcfg.c_vol * z)
        lam_t *= self.lambda_burst
        p = max(0.0, lam_t * self.gcfg.dt)
        did_trade = False
        if random.random() < p:
            # Attempt a self-trade at our own top-of-book if present
            side = "buy" if random.random() < 0.5 else "sell"
            top = self.book.best("sell" if side == "buy" else "buy")
            if top is not None:
                px_ticks, maker_ao = top
                size = self._sample_size(self.gcfg.size_fill_mean)
                fill = min(size, maker_ao.remaining)
                # Place taker IOC with separate agent token
                client = self.taker_buy if side == "buy" else self.taker_sell
                if client is not None:
                    price_cross = px_ticks + (1 if side == "buy" else -1)
                    await self._place(client, {"side": side, "type": "limit", "tif": "IOC", "price": int(price_cross), "qty": int(round(fill))}, source="TradeExecuted")
                # Decrement internal maker order
                maker_ao.remaining -= float(fill)
                if maker_ao.remaining <= 0.0:
                    # fully filled; remove without cancel
                    self.book.remove(maker_ao)
                did_trade = True
                # Burstiness: boost intensity briefly
                self.lambda_burst = min(1.5, self.lambda_burst * 1.2)
        # Decay burstiness
        self.lambda_burst = 1.0 + (self.lambda_burst - 1.0) * math.exp(-self.gcfg.dt / 1.5)
        # Feedback control on fill rate EMA
        x = 1.0 if did_trade else 0.0
        # Per-second EMA; choose alpha to represent ~5s half-life
        alpha = 1.0 - math.exp(-self.gcfg.dt / 5.0)
        self.fill_rate_ema = (1.0 - alpha) * self.fill_rate_ema + alpha * (x / max(1e-6, self.gcfg.dt))

    async def _controls_step(self) -> None:
        t = now_mono()
        if t - self._last_control < self.gcfg.control_sec:
            return
        self._last_control = t
        # Compute median recent fill interval (approx using timestamps list)
        # We approximate using EMA-derived rate -> median interval ~ ln(2) / rate
        rate = max(1e-6, self.fill_rate_ema)
        median_interval = math.log(2.0) / rate
        # Adjust phi and lambda0 to keep fills ~2–3s
        if median_interval > 3.0:
            # too rare: tighten spreads or increase intensity
            self.gcfg.phi = max(self.gcfg.phi_min, self.gcfg.phi - 0.02)
            self.lambda0 *= 1.07
        elif median_interval < 2.0:
            # too frequent: widen spreads or decrease intensity
            self.gcfg.phi = min(self.gcfg.phi_max, self.gcfg.phi + 0.02)
            self.lambda0 *= 0.93
        # Gentle nudging via feedback law
        err = 0.4 - rate
        self.lambda0 = max(0.05, self.lambda0 * math.exp(self.gcfg.lambda_k * err))

    async def _telemetry(self) -> None:
        t = now_mono()
        if t - self._last_telemetry < self.gcfg.telemetry_sec:
            return
        self._last_telemetry = t
        h_base = max(self.tick, self.gcfg.phi * self.sigma_sec_abs)
        h_jit = h_base * (1.0 + 0.15 * random.gauss(0.0, 1.0))
        h = clamp(h_jit, self.tick, 5.0 * self.tick)
        print(
            f"metrics: S={self.S:.4f} target_mid={self.target_mid:.4f} sigma_ann={self.sigma_ann:.3f} "
            f"h={h:.4f} active={self.book.count()} rate_ema={self.fill_rate_ema:.3f} lam0={self.lambda0:.3f} phi={self.gcfg.phi:.3f}"
        )

    async def step(self) -> None:
        # Update market BBO to keep sanity of quotes
        if self.maker is None:
            return
        bb, ba = await get_bbo(self.maker, self.conn.symbol, tick_size=self.tick)
        # Per-step creation budget counter
        self._created_this_step = 0

        # OU process for S
        dt = self.gcfg.dt
        # Use last sigma_sec_abs and target_mid
        mu = self.target_mid
        kappa = clamp(self.gcfg.kappa, 0.05, 0.25)
        S_new = self.S + kappa * (mu - self.S) * dt + self.sigma_sec_abs * math.sqrt(dt) * random.gauss(0.0, 1.0)
        # Jump guard: cap per-step relative move at 2%
        max_move = 0.02 * max(1e-6, self.S)
        dS = clamp(S_new - self.S, -max_move, max_move)
        self.S = self.S + dS

        # Half-spread targeting with band [spread_abs_min/2, spread_abs_max/2]
        h_base = max(self.tick, self.gcfg.phi * self.sigma_sec_abs)
        # initial jitter around base
        h_jit = h_base * (1.0 + 0.15 * random.gauss(0.0, 1.0))
        h_lo = max(self.tick, 0.5 * float(self.gcfg.spread_abs_min))
        h_hi = max(h_lo + self.tick, 0.5 * float(self.gcfg.spread_abs_max))
        # If base is far below band, sample uniformly within band for variability
        if h_jit < 0.9 * h_lo:
            h = h_lo + random.random() * (h_hi - h_lo)
        else:
            h = clamp(h_jit, h_lo, h_hi)

        # Top of book quotes
        bid_px = int(round_to_tick((self.S - h) / self.tick, 1.0))
        ask_px = int(round_to_tick((self.S + h) / self.tick, 1.0))
        # Sanity: ensure not crossing through the book; use opposite side constraints
        # bid must be strictly below best ask; ask must be strictly above best bid
        if ba is not None:
            bid_px = min(bid_px, int(ba) - 1)
        if bb is not None:
            ask_px = max(ask_px, int(bb) + 1)
        if ask_px <= bid_px:
            ask_px = bid_px + 1

        # Maintain up to per_level_target orders at top-of-book levels
        await self._ensure_orders_at_price("buy", bid_px, self.gcfg.per_level_target, self.gcfg.ttl_mean)
        await self._ensure_orders_at_price("sell", ask_px, self.gcfg.per_level_target, self.gcfg.ttl_mean)

        allowed_bids = {bid_px}
        allowed_asks = {ask_px}

        # Depth levels (optional)
        for k in range(2, max(2, self.gcfg.depth_levels + 1)):
            d = k * (ask_px - bid_px) // 2  # roughly k*h in ticks
            b2 = bid_px - d
            a2 = ask_px + d
            if ba is not None:
                b2 = min(b2, int(ba) - 1)
            if bb is not None:
                a2 = max(a2, int(bb) + 1)
            if a2 <= b2:
                a2 = b2 + 1
            size_k = self._sample_size(self.gcfg.size_mean) * (self.gcfg.depth_decay ** k)
            await self._ensure_orders_at_price("buy", b2, self.gcfg.per_level_target, self.gcfg.ttl_mean)
            await self._ensure_orders_at_price("sell", a2, self.gcfg.per_level_target, self.gcfg.ttl_mean)
            allowed_bids.add(b2)
            allowed_asks.add(a2)

        # Optionally prune quotes not on current target ladder (prevents spread creep)
        await self._prune_outside_prices(allowed_bids, allowed_asks)
            
        # Cancellations
        await self._cancel_expired()

        # Self-trades
        await self._self_trade_step()

        # Controls + telemetry
        await self._controls_step()
        await self._telemetry()

    async def run(self) -> None:
        random.seed(self.gcfg.seed)
        await self.connect()
        # Start YF refresh task
        yf_task = asyncio.create_task(self._yfinance_refresh_loop()) if self.yfcfg.enabled else None
        t_end = now_mono() + self.rcfg.runtime_sec if self.rcfg.runtime_sec > 0 else None
        try:
            while True:
                if t_end is not None and now_mono() >= t_end:
                    break
                await self.step()
                await asyncio.sleep(self.gcfg.dt)
        finally:
            if yf_task is not None:
                yf_task.cancel()
                with contextlib.suppress(Exception):
                    await yf_task


# ----------------------------
# CLI
# ----------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="YFinance-driven order generator (self-trade ~0.4 Hz)")
    p.add_argument("--base-url", default=os.environ.get("HFT_BASE_URL", "https://hft-simulator.fr"))
    p.add_argument("--sym", default=os.environ.get("HFT_SYMBOL", "AAPL"))
    p.add_argument("--token-maker", default=os.environ.get("HFT_TOKEN_MAKER"))
    p.add_argument("--token-taker-buy", default=os.environ.get("HFT_TOKEN_TAKER_BUY"))
    p.add_argument("--token-taker-sell", default=os.environ.get("HFT_TOKEN_TAKER_SELL"))
    p.add_argument("--dt", type=float, default=0.25)
    p.add_argument("--phi", type=float, default=0.40)
    p.add_argument("--tick", type=float, default=0.01)
    p.add_argument("--runtime", type=float, default=0.0, help="seconds to run; 0=infinite")
    p.add_argument("--global-tps", type=float, default=15.0)
    p.add_argument("--depth-levels", type=int, default=3)
    p.add_argument("--per-level-target", type=int, default=2)
    p.add_argument("--ttl-mean", type=float, default=6.0)
    p.add_argument("--max-create-per-step", type=int, default=10)
    p.add_argument("--max-cancel-per-step", type=int, default=15)
    p.add_argument("--size-mean", type=float, default=1.0)
    p.add_argument("--size-fill-mean", type=float, default=0.8)
    p.add_argument("--yf-disable", action="store_true", help="disable yfinance refresh")
    p.add_argument("--spread-min", type=float, default=0.10, help="target total spread min (currency)")
    p.add_argument("--spread-max", type=float, default=0.20, help="target total spread max (currency)")
    return p.parse_args()


async def amain() -> None:
    args = parse_args()
    conn = ConnCfg(
        base_url=args.base_url,
        symbol=args.sym,
        token_maker=args.token_maker,
        token_taker_buy=args.token_taker_buy,
        token_taker_sell=args.token_taker_sell,
    )
    yfcfg = YFCfg(enabled=(not args.yf_disable))
    gcfg = GenCfg(
        dt=max(0.05, float(args.dt)),
        phi=clamp(float(args.phi), 0.25, 0.60),
        tick=max(1e-9, float(args.tick)),
        global_tps=max(0.1, float(args.global_tps)),
    )
    # Override selected generator parameters from CLI
    gcfg.depth_levels = max(0, int(args.depth_levels))
    gcfg.per_level_target = max(1, int(args.per_level_target))
    gcfg.ttl_mean = max(0.5, float(args.ttl_mean))
    gcfg.max_creations_per_step = max(1, int(args.max_create_per_step))
    gcfg.max_cancels_per_step = max(1, int(args.max_cancel_per_step))
    gcfg.size_mean = max(0.1, float(args.size_mean))
    gcfg.size_fill_mean = max(0.1, float(args.size_fill_mean))
    # Spread band overrides
    gcfg.spread_abs_min = max(gcfg.tick, float(args.spread_min))
    gcfg.spread_abs_max = max(gcfg.spread_abs_min + gcfg.tick, float(args.spread_max))
    rcfg = RunCfg(runtime_sec=max(0.0, float(args.runtime)))
    gen = YFOrderGenerator(conn, yfcfg, gcfg, rcfg)
    await gen.run()


def main() -> None:
    try:
        asyncio.run(amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
