from __future__ import annotations

import asyncio
import contextlib
import random
import time
from typing import Any, Dict, List, Optional
from decimal import Decimal

from .config import SimulatorConfig
from .state import MarketState
from .hawkes import init_hawkes, step_hawkes
from .agents import MarketMaker, MeanReverter, LiquidityProvider, InformedTrader, AgentBase
from .client_util import MarketClient, req, get_bbo, new_client


Json = Dict[str, Any]


class RateLimiter:
    def __init__(self, rate_per_s: float, capacity: float = 1.0) -> None:
        self.rate = max(0.0, rate_per_s)
        self.capacity = max(0.0, capacity)
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, amount: float = 1.0) -> None:
        if self.rate <= 0:
            await asyncio.sleep(0.5)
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


class OrderFlowManager:
    def __init__(self, cfg: SimulatorConfig) -> None:
        self.cfg = cfg
        self.observer: Optional[MarketClient] = None
        self.hawkes_buy_clients: List[MarketClient] = []
        self.hawkes_sell_clients: List[MarketClient] = []
        self.agent_clients: Dict[str, MarketClient] = {}
        self.state = MarketState(cfg.conn.symbol)
        self.tick_size = max(1e-9, cfg.runtime.tick_size)
        # Determine printing precision from tick size
        self._ts_decimals = max(0, -Decimal(str(self.tick_size)).as_tuple().exponent)
        # store default midpoint in ticks
        self.state.default_mid = int(round(cfg.runtime.initial_mid / self.tick_size))
        self.ratelimiter = RateLimiter(cfg.runtime.global_tps_limit, capacity=1.0)
        self._agents: List[AgentBase] = []
        self._stop = asyncio.Event()
        self._last_metrics_print = 0.0
        self._init_time = time.monotonic()
        # Yahoo Finance following state
        self._yf_enabled = bool(cfg.runtime.yfinance)
        self._yf_prev_px: Optional[int] = None  # ticks
        self._yf_last_px: Optional[int] = None  # ticks
        self._yf_last_bid: Optional[int] = None
        self._yf_last_ask: Optional[int] = None
        self._yf_last_update: float = 0.0
        self._yf_move_start: float = 0.0
        self._yf_move_end: float = 0.0
        self._yf_move_from: Optional[int] = None
        self._yf_move_to: Optional[int] = None
        self._yf_anchor_recent: Dict[int, float] = {}
        self._yf_tasks: List[asyncio.Task] = []
        self._yf_passive_client: Optional[MarketClient] = None
        self._yf_buy_client: Optional[MarketClient] = None
        self._yf_sell_client: Optional[MarketClient] = None
        self._yf_micro_offset: float = 0.0
        self._yf_last_anchor_time: float = 0.0
        self._yf_anchor_ids: Dict[str, int] = {}  # order_id -> price_ticks
        self._last_cancel_check: float = 0.0
        # Agents throttling
        self._agents_next_decision: Dict[str, float] = {}
        self._agents_delayed_logged: bool = False
        # Spread jitter state
        self._yf_spread_micro_offset: float = 0.0

    async def _load_symbol_meta(self) -> None:
        """Fetch symbol metadata via MarketClient.get_symbols() or symbols.list and
        update tick size, formatting decimals, and min qty/lot accordingly.
        """
        sym = self.cfg.conn.symbol
        meta = None
        try:
            if hasattr(self.observer, "get_symbols"):
                arr = await self.observer.get_symbols(force_refresh=True)  # type: ignore[attr-defined]
            else:
                resp = await req(self.observer, "symbols.list", {})
                arr = resp.get("payload", {}).get("symbols", [])
            for s in arr:
                if isinstance(s, dict) and s.get("sym") == sym:
                    meta = s
                    break
        except Exception:
            meta = None
        if not meta:
            return
        try:
            tick_val = meta.get("tick")
            if tick_val is not None:
                self.tick_size = float(tick_val)
            td = meta.get("tick_decimals")
            if isinstance(td, int):
                self._ts_decimals = max(0, td)
            else:
                self._ts_decimals = max(0, -Decimal(str(self.tick_size)).as_tuple().exponent)
            if meta.get("min_qty") is not None:
                self.min_qty = max(1, int(meta.get("min_qty")))
            if meta.get("lot") is not None:
                self.lot = max(1, int(meta.get("lot")))
            # recompute default mid with updated tick
            self.state.default_mid = int(round(self.cfg.runtime.initial_mid / self.tick_size))
            print(f"Symbol meta: tick={self.tick_size} decimals={self._ts_decimals} min_qty={self.min_qty} lot={self.lot}")
        except Exception:
            pass

    async def _event_hook(self, evt: Json) -> None:
        # Basic processing of CMD events for fills and trades
        try:
            kind = evt.get("event") or evt.get("op")
            if kind == "trade" or kind == "fill":
                px = int(round(float(evt.get("price")) / self.tick_size)) if evt.get("price") is not None else None
                qty = int(evt.get("qty")) if evt.get("qty") is not None else None
                if px is not None and qty is not None:
                    await self.state.record_trade(px, qty)
        except Exception:
            pass

    async def start(self) -> None:
        random.seed(self.cfg.runtime.seed)
        print(f"Connecting to {self.cfg.conn.base_url} symbol={self.cfg.conn.symbol} tps={self.cfg.runtime.global_tps_limit}")
        # Observer client for MD snapshots and trade events
        self.observer = await new_client(
            self.cfg.conn.base_url,
            token=None,
            connect_md=True,
            on_cmd_event=self._event_hook,
            label="Observer",
        )

        # Load symbol metadata (tick size, display decimals, min qty, lot)
        await self._load_symbol_meta()

        # Hawkes takers: distinct clients (optional tokens; None -> standard handshake)
        # Build Hawkes buy/sell client pools
        def _token_iter(lst: List[str]):
            it = iter(lst)
            while True:
                try:
                    yield next(it)
                except StopIteration:
                    while True:
                        yield None

        hb_tokens = list(self.cfg.conn.hawkes_buy_tokens)
        hs_tokens = list(self.cfg.conn.hawkes_sell_tokens)
        # Include single-token fields if present and not already included
        if self.cfg.conn.hawkes_buy_token:
            hb_tokens = [self.cfg.conn.hawkes_buy_token] + hb_tokens
        if self.cfg.conn.hawkes_sell_token:
            hs_tokens = [self.cfg.conn.hawkes_sell_token] + hs_tokens

        hb_it = _token_iter(hb_tokens)
        hs_it = _token_iter(hs_tokens)

        for i in range(max(1, self.cfg.hawkes.buy_agents)):
            tok = next(hb_it)
            cli = await new_client(self.cfg.conn.base_url, token=tok, connect_md=False, on_cmd_event=self._event_hook, label=f"Hawkes-B{i+1}")
            self.hawkes_buy_clients.append(cli)
        for i in range(max(1, self.cfg.hawkes.sell_agents)):
            tok = next(hs_it)
            cli = await new_client(self.cfg.conn.base_url, token=tok, connect_md=False, on_cmd_event=self._event_hook, label=f"Hawkes-S{i+1}")
            self.hawkes_sell_clients.append(cli)

        # Seed BBO
        bid, ask = await get_bbo(self.observer, self.cfg.conn.symbol, tick_size=self.tick_size)  # type: ignore[arg-type]
        await self.state.set_bbo(bid, ask)
        mid0 = await self.state.midpoint()
        print(f"Initial BBO bb={self._fmt(bid)} ba={self._fmt(ask)} mid~{self._fmt(mid0)}")

        # Build agents and assign per-agent clients with distinct tokens if provided
        token_iter = iter(self.cfg.conn.agent_tokens or [])
        def next_token() -> Optional[str]:
            try:
                return next(token_iter)
            except StopIteration:
                return None

        for i in range(self.cfg.agents.makers.count):
            agent = MarketMaker(
                name=f"MM-{i+1}",
                symbol=self.cfg.conn.symbol,
                base_size=self.cfg.agents.makers.base_size,
                base_spread_ticks=self.cfg.agents.makers.base_spread_ticks,
                max_spread_ticks=self.cfg.agents.makers.max_spread_ticks,
                inv_limit=self.cfg.agents.makers.inv_limit,
                k_inv=self.cfg.agents.makers.k_inv,
            )
            self._agents.append(agent)
            self.agent_clients[agent.name] = await new_client(self.cfg.conn.base_url, token=next_token(), connect_md=False, on_cmd_event=self._event_hook, label=agent.name)

        for i in range(self.cfg.agents.mean_reverters.count):
            agent = MeanReverter(
                name=f"MR-{i+1}",
                symbol=self.cfg.conn.symbol,
                window=self.cfg.agents.mean_reverters.window,
                threshold_ticks=self.cfg.agents.mean_reverters.threshold_ticks,
                max_size=self.cfg.agents.mean_reverters.max_size,
                aggressiveness=self.cfg.agents.mean_reverters.aggressiveness,
            )
            self._agents.append(agent)
            self.agent_clients[agent.name] = await new_client(self.cfg.conn.base_url, token=next_token(), connect_md=False, on_cmd_event=self._event_hook, label=agent.name)

        for i in range(self.cfg.agents.liquidity_providers.count):
            agent = LiquidityProvider(
                name=f"LP-{i+1}",
                symbol=self.cfg.conn.symbol,
                size=self.cfg.agents.liquidity_providers.size,
                levels=list(self.cfg.agents.liquidity_providers.levels),
            )
            self._agents.append(agent)
            self.agent_clients[agent.name] = await new_client(self.cfg.conn.base_url, token=next_token(), connect_md=False, on_cmd_event=self._event_hook, label=agent.name)

        for i in range(self.cfg.agents.informed.count):
            agent = InformedTrader(
                name=f"IT-{i+1}",
                symbol=self.cfg.conn.symbol,
                signal_vol_per_s=self.cfg.agents.informed.signal_vol_per_s,
                signal_drift_per_s=self.cfg.agents.informed.signal_drift_per_s,
                size=self.cfg.agents.informed.size,
                aggressiveness=self.cfg.agents.informed.aggressiveness,
            )
            self._agents.append(agent)
            self.agent_clients[agent.name] = await new_client(self.cfg.conn.base_url, token=next_token(), connect_md=False, on_cmd_event=self._event_hook, label=agent.name)

        # Initialize informed traders' signal near current mid in ticks
        current_mid = await self.state.midpoint()
        if current_mid is None:
            current_mid = self.state.default_mid
        for a in self._agents:
            if isinstance(a, InformedTrader):
                a.signal = float(current_mid)
        # Start Yahoo Finance follower if enabled
        if self._yf_enabled:
            await self._start_yfinance()

    def _format_price_ticks(self, ticks: int) -> str:
        if ticks is None:
            return "-"
        price = Decimal(int(ticks)) * Decimal(str(self.tick_size))
        if self._ts_decimals <= 0:
            return str(int(price))
        s = f"{price:.{self._ts_decimals}f}"
        # trim trailing zeros and dot
        s = s.rstrip('0').rstrip('.')
        return s

    def _fmt(self, p: Optional[int]) -> str:
        if p is None:
            return "-"
        return self._format_price_ticks(int(p))

        

    async def _place(self, client: MarketClient, order: Json, source: str) -> None:
        await self.ratelimiter.acquire()
        price_ticks = int(order["price"])  # internal prices are in ticks
        price_str = self._format_price_ticks(price_ticks)
        # Normalize quantity to server min/lot
        qty_raw = int(order["qty"])
        qty_norm = max(getattr(self, "min_qty", 1), qty_raw)
        lot = max(1, getattr(self, "lot", 1))
        if lot > 1:
            qty_norm = ((qty_norm + lot - 1) // lot) * lot
        payload = {
            "sym": self.cfg.conn.symbol,
            "side": order["side"],
            "type": order.get("type", "limit"),
            "price": price_str,
            "qty": qty_norm,
            "tif": order.get("tif", "GTC"),
        }
        try:
            resp = await req(client, "order.place", payload)
            # Try to extract an order id from common structures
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
            print(f"[order] src={source} {user_str} {payload['sym']} {payload['side']} px={payload['price']} qty={payload['qty']} tif={payload['tif']} type={payload['type']} id={order_id or '-'}")
            # Track ids for YF anchors for possible cancellations
            if source == "YF-Anchor" and order_id:
                self._yf_anchor_ids[order_id] = price_ticks
        except Exception:
            # Silent failure to keep flow running
            pass

    async def _metrics_tick(self) -> None:
        now = time.monotonic()
        if now - self._last_metrics_print >= self.cfg.runtime.metrics_interval_sec:
            self._last_metrics_print = now
            bb, ba = await self.state.bbo()
            lp = await self.state.last_price()
            if bb is not None and ba is not None:
                spread_val = (ba - bb)
                # Spread and mid printed with appropriate precision
                spread = self._format_price_ticks(spread_val)
                mid_ticks = int(round((bb + ba) / 2.0))
                print(f"md: last={self._fmt(lp)} bb={self._fmt(bb)} ba={self._fmt(ba)} spread={spread} mid~{self._fmt(mid_ticks)}")
            else:
                mid = await self.state.midpoint()
                print(f"md: last={self._fmt(lp)} bb={self._fmt(bb)} ba={self._fmt(ba)} mid~{self._fmt(mid)}")

    async def run(self) -> None:
        await self.start()

        # Hawkes process state
        H = init_hawkes(self.cfg.hawkes.mu)

        try:
            for step in range(self.cfg.runtime.steps):
                if self._stop.is_set():
                    break

                # Update BBO snapshot
                bid, ask = await get_bbo(self.observer, self.cfg.conn.symbol, tick_size=self.tick_size)  # type: ignore[arg-type]
                await self.state.set_bbo(bid, ask)

                # Hawkes baseline arrivals
                H, k = step_hawkes(H, self.cfg.runtime.dt_sec, self.cfg.hawkes.mu, self.cfg.hawkes.alpha, self.cfg.hawkes.beta)
                for _ in range(k):
                    side = "buy" if random.random() < self.cfg.hawkes.buy_prob else "sell"
                    qty = random.randint(self.cfg.hawkes.size_min, self.cfg.hawkes.size_max)
                    # Place near-touch IOC
                    bb, ba = await self.state.bbo()
                    if side == "buy" and ba is not None:
                        px = ba + 1  # cross by one tick to ensure taker
                    elif side == "sell" and bb is not None:
                        px = bb - 1  # cross by one tick to ensure taker
                    else:
                        mid = await self.state.midpoint()
                        if mid is None:
                            continue
                        px = int(round(mid))
                    if side == "buy" and self.hawkes_buy_clients:
                        client = random.choice(self.hawkes_buy_clients)
                    elif side == "sell" and self.hawkes_sell_clients:
                        client = random.choice(self.hawkes_sell_clients)
                    else:
                        client = None
                    if client is None:
                        continue
                    await self._place(client, {"side": side, "type": "limit", "tif": self.cfg.hawkes.tif, "price": px, "qty": qty}, source="Hawkes")  # type: ignore[arg-type]

                # Yahoo Finance guided flow
                if self._yf_enabled:
                    await self._yf_step()

                # Agents decisions
                now = time.monotonic()
                agents_ready = (now - self._init_time) >= float(self.cfg.runtime.agents_start_delay_sec)
                if not agents_ready and not self._agents_delayed_logged:
                    remaining = self.cfg.runtime.agents_start_delay_sec - (now - self._init_time)
                    print(f"Delaying agents start for {max(0.0, remaining):.1f}s to wait for yfinance")
                    self._agents_delayed_logged = True
                for agent in self._agents:
                    if not agents_ready:
                        continue
                    # Advance signals for informed traders
                    if hasattr(agent, "advance_signal"):
                        agent.advance_signal(self.cfg.runtime.dt_sec)  # type: ignore[attr-defined]
                    # Throttle agent decision rate
                    nd = self._agents_next_decision.get(agent.name, 0.0)
                    if now < nd:
                        continue
                    self._agents_next_decision[agent.name] = now + max(0.05, float(self.cfg.runtime.agent_decision_interval_sec) * (0.7 + 0.6 * random.random()))
                    orders = await agent.decide(self.state)
                    if not orders:
                        continue
                    # Send all agent orders via their own client identity
                    for od in orders:
                        client = self.agent_clients.get(agent.name)
                        if client is None:
                            continue
                        await self._place(client, od, source=agent.name)  # type: ignore[arg-type]

                # Random cancellations to keep the market moving (our YF anchors only)
                if self._yf_enabled:
                    await self._cancel_step()

                await self._metrics_tick()
                await asyncio.sleep(self.cfg.runtime.dt_sec)
        finally:
            with contextlib.suppress(Exception):
                await self.observer.aclose()  # type: ignore[union-attr]
            for c in self.hawkes_buy_clients:
                with contextlib.suppress(Exception):
                    await c.aclose()
            for c in self.hawkes_sell_clients:
                with contextlib.suppress(Exception):
                    await c.aclose()
            for c in list(self.agent_clients.values()):
                with contextlib.suppress(Exception):
                    await c.aclose()
            # Stop yfinance tasks
            for t in self._yf_tasks:
                t.cancel()
            with contextlib.suppress(Exception):
                await asyncio.gather(*self._yf_tasks, return_exceptions=True)
            for c in (self._yf_passive_client, self._yf_buy_client, self._yf_sell_client):
                if c is not None:
                    with contextlib.suppress(Exception):
                        await c.aclose()

    def stop(self) -> None:
        self._stop.set()

    # --- Yahoo Finance integration ---

    async def _start_yfinance(self) -> None:
        # Build clients: passive maker + aggressive side-specific takers
        try:
            self._yf_passive_client = await new_client(self.cfg.conn.base_url, token=self.cfg.conn.maker_token, connect_md=False, on_cmd_event=self._event_hook, label="YF-Passive")
        except Exception:
            self._yf_passive_client = None
        try:
            self._yf_buy_client = await new_client(self.cfg.conn.base_url, token=self.cfg.conn.taker_token_buy or self.cfg.conn.taker_token, connect_md=False, on_cmd_event=self._event_hook, label="YF-Buy")
        except Exception:
            self._yf_buy_client = None
        try:
            self._yf_sell_client = await new_client(self.cfg.conn.base_url, token=self.cfg.conn.taker_token_sell or self.cfg.conn.taker_token, connect_md=False, on_cmd_event=self._event_hook, label="YF-Sell")
        except Exception:
            self._yf_sell_client = None
        # Seed target with current mid if available
        cur_mid = await self.state.midpoint()
        if cur_mid is not None:
            self._yf_last_px = int(cur_mid)
            self.state.fair_value = int(cur_mid)
        # Launch background polling task
        task = asyncio.create_task(self._yf_loop())
        self._yf_tasks.append(task)

    async def _yf_loop(self) -> None:
        # Poll Yahoo Finance in background, updating reference price and bid/ask if available
        import math
        sym = self.cfg.conn.symbol
        min_wait = max(10.0, float(self.cfg.runtime.yf_poll_min_sec))
        max_wait = max(min_wait, float(self.cfg.runtime.yf_poll_max_sec))
        while not self._stop.is_set():
            t0 = time.monotonic()
            px: Optional[float] = None
            bid: Optional[float] = None
            ask: Optional[float] = None
            # Try yfinance if installed
            try:
                import yfinance as yf  # type: ignore
                def _blocking_fetch() -> tuple[Optional[float], Optional[float], Optional[float]]:
                    try:
                        tk = yf.Ticker(sym)
                        # Prefer fast_info when available
                        fi = getattr(tk, "fast_info", None)
                        if fi is not None:
                            lp = getattr(fi, "last_price", None)
                            b = getattr(fi, "bid", None)
                            a = getattr(fi, "ask", None)
                            # Some symbols don't populate bid/ask
                            return (float(lp) if lp is not None else None,
                                    float(b) if b is not None else None,
                                    float(a) if a is not None else None)
                        # Fallback: last 1m close
                        hist = tk.history(period="1d", interval="1m")
                        if hist is not None and not hist.empty:
                            last_row = hist.iloc[-1]
                            return (float(last_row.get("Close")), None, None)
                    except Exception:
                        return (None, None, None)
                    return (None, None, None)
                loop = asyncio.get_running_loop()
                px, bid, ask = await loop.run_in_executor(None, _blocking_fetch)
            except Exception:
                # yfinance not available or failed; skip this round
                px = None
                bid = None
                ask = None

            if px is not None and math.isfinite(px):
                price_ticks = self._yf_quantize_to_ticks(float(px))
                bid_ticks = self._yf_quantize_to_ticks(float(bid)) if bid is not None and math.isfinite(bid) else None
                ask_ticks = self._yf_quantize_to_ticks(float(ask)) if ask is not None and math.isfinite(ask) else None
                # Update move plan: converge in configured seconds
                self._yf_prev_px = self._yf_last_px
                self._yf_last_px = price_ticks
                self._yf_last_bid = bid_ticks
                self._yf_last_ask = ask_ticks
                self._yf_last_update = t0
                # Start a smooth move from current fair value (or current mid) to new px
                cur_mid = await self.state.midpoint()
                start_px = int(cur_mid) if cur_mid is not None else (self._yf_prev_px if self._yf_prev_px is not None else price_ticks)
                self._yf_move_from = start_px
                self._yf_move_to = price_ticks
                self._yf_move_start = t0
                self._yf_move_end = t0 + float(self.cfg.runtime.yf_convergence_sec)
                # Also set fair value immediately to guide other agents
                self.state.fair_value = price_ticks
                print(f"[yfinance] target={self._fmt(price_ticks)} bid={self._fmt(bid_ticks)} ask={self._fmt(ask_ticks)} converge={self.cfg.runtime.yf_convergence_sec:.0f}s")

            # Sleep a random amount in [min, max]
            wait = min_wait if max_wait <= min_wait else (min_wait + random.random() * (max_wait - min_wait))
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass

    def _yf_quantize_to_ticks(self, usd_price: float) -> int:
        """Quantize a floating USD price from Yahoo to the nearest tradable tick.

        Returns internal tick integer consistent with the exchange tick size.
        """
        try:
            return int(round(float(usd_price) / self.tick_size))
        except Exception:
            return int(round(usd_price))

    async def _yf_step(self) -> None:
        # Determine current target mid in ticks based on interpolation/convergence window
        now = time.monotonic()
        target: Optional[int] = None
        if self._yf_move_to is not None and now < self._yf_move_end and now >= self._yf_move_start:
            span = max(1e-6, self._yf_move_end - self._yf_move_start)
            alpha = (now - self._yf_move_start) / span
            start_px = int(self._yf_move_from if self._yf_move_from is not None else self._yf_move_to)
            end_px = int(self._yf_move_to)
            target = int(round((1.0 - alpha) * start_px + alpha * end_px))
        else:
            # Mild microstructure jitter around the last reference
            base = self._yf_last_px or self._yf_prev_px
            if base is None:
                return
            # OU-like jitter that re-centers over time
            self._yf_micro_offset = 0.95 * self._yf_micro_offset + random.gauss(0.0, 0.3)
            self._yf_micro_offset = max(-3.0, min(3.0, self._yf_micro_offset))
            target = int(base + int(round(self._yf_micro_offset)))
        if target is None:
            return
        # Update fair value for other agents to lean on
        self.state.fair_value = int(target)

        # Desired near-touch spread (clamped)
        spread_ticks: int
        if self._yf_last_bid is not None and self._yf_last_ask is not None and self._yf_last_ask > self._yf_last_bid:
            s = int(self._yf_last_ask - self._yf_last_bid)
            # Apply bias to avoid too-tight spreads and add small random walk jitter
            s = s + int(self.cfg.runtime.yf_spread_bias_ticks)
            # Random walk jitter bounded by yf_spread_jitter_ticks
            self._yf_spread_micro_offset = 0.9 * self._yf_spread_micro_offset + random.gauss(0.0, 0.2)
            jitter = int(round(max(-float(self.cfg.runtime.yf_spread_jitter_ticks), min(float(self.cfg.runtime.yf_spread_jitter_ticks), self._yf_spread_micro_offset))))
            spread_ticks = max(self.cfg.runtime.yf_spread_min_ticks, min(self.cfg.runtime.yf_spread_max_ticks, s + jitter))
        else:
            s = max(self.cfg.runtime.yf_spread_min_ticks, 2) + int(self.cfg.runtime.yf_spread_bias_ticks)
            # Random walk jitter
            self._yf_spread_micro_offset = 0.9 * self._yf_spread_micro_offset + random.gauss(0.0, 0.2)
            jitter = int(round(max(-float(self.cfg.runtime.yf_spread_jitter_ticks), min(float(self.cfg.runtime.yf_spread_jitter_ticks), self._yf_spread_micro_offset))))
            spread_ticks = max(self.cfg.runtime.yf_spread_min_ticks, min(self.cfg.runtime.yf_spread_max_ticks, s + jitter))

        # 1) Passive anchors: maintain a small ladder of quotes around the target mid
        # Share target spread for agents
        self.state.target_spread_ticks = int(spread_ticks)
        await self._yf_place_anchors(target, int(spread_ticks))

        # 2) Aggressive nudges: if current mid deviates from target, gently cross to pull it toward target
        bb, ba = await self.state.bbo()
        mid = await self.state.midpoint()
        if mid is None:
            return
        diff = int(target - int(mid))
        if abs(diff) >= 1:
            # Scale size with distance, bounded for coherence
            units = max(1, min(5, abs(diff) // max(1, spread_ticks)))
            size = max(1, min(5, units))
            if diff > 0 and ba is not None and self._yf_buy_client is not None:
                px = int(ba) + 1  # ensure taker
                await self._place(self._yf_buy_client, {"side": "buy", "type": "limit", "tif": "IOC", "price": px, "qty": size}, source="YF-Aggro")  # type: ignore[arg-type]
            elif diff < 0 and bb is not None and self._yf_sell_client is not None:
                px = int(bb) - 1
                await self._place(self._yf_sell_client, {"side": "sell", "type": "limit", "tif": "IOC", "price": px, "qty": size}, source="YF-Aggro")  # type: ignore[arg-type]

    async def _yf_place_anchors(self, target: int, spread: int) -> None:
        # Place a small number of passive GTC orders near the target to keep depth and a realistic spread
        if self._yf_passive_client is None:
            return
        now = time.monotonic()
        # Only place anchors about once per second to stay coherent
        if now - self._yf_last_anchor_time < 1.0:
            return
        self._yf_last_anchor_time = now
        # Clean old records to avoid unbounded growth
        stale_keys = [k for k, ts in self._yf_anchor_recent.items() if now - ts > 10.0]
        for k in stale_keys:
            self._yf_anchor_recent.pop(k, None)

        # Compute intended near best quotes
        # Center around target: bid at floor(target - spread/2), ask at ceil(target + spread/2)
        half_lo = spread // 2
        half_hi = spread - half_lo
        near_bid = target - half_hi
        near_ask = target + half_lo
        bb, ba = await self.state.bbo()
        if ba is not None:
            near_bid = min(near_bid, int(ba) - 1)
        if bb is not None:
            near_ask = max(near_ask, int(bb) + 1)

        # Candidate levels around near touch using configured offsets
        levels: List[int] = list(self.cfg.runtime.yf_anchor_levels)
        # Randomize to avoid constant duplication order
        random.shuffle(levels)
        max_pairs_per_step = 1  # keep coherent rate; global limiter applies as well
        placed_pairs = 0
        for d in levels:
            if placed_pairs >= max_pairs_per_step:
                break
            b_px = int(near_bid - d)
            a_px = int(near_ask + d)
            # Skip if we recently placed these exact prices
            if (b_px in self._yf_anchor_recent) or (a_px in self._yf_anchor_recent):
                continue
            size = max(1, int(self.cfg.runtime.yf_anchor_size - 0.2 * d))
            # Place pair
            await self._place(self._yf_passive_client, {"side": "buy", "type": "limit", "tif": "GTC", "price": b_px, "qty": size}, source="YF-Anchor")  # type: ignore[arg-type]
            await self._place(self._yf_passive_client, {"side": "sell", "type": "limit", "tif": "GTC", "price": a_px, "qty": size}, source="YF-Anchor")  # type: ignore[arg-type]
            self._yf_anchor_recent[b_px] = now
            self._yf_anchor_recent[a_px] = now
            placed_pairs += 1

    async def _cancel_step(self) -> None:
        # Throttle cancellation checks to ~1 Hz
        now = time.monotonic()
        if now - self._last_cancel_check < 1.0:
            return
        self._last_cancel_check = now
        if not self._yf_anchor_ids or self._yf_passive_client is None:
            return
        # With some probability per second, cancel up to N of our own anchors
        if random.random() > min(1.0, max(0.0, float(self.cfg.runtime.cancel_prob_per_sec))):
            return
        to_cancel = min(len(self._yf_anchor_ids), max(1, int(self.cfg.runtime.cancel_max_per_step)))
        ids = list(self._yf_anchor_ids.keys())
        random.shuffle(ids)
        ids = ids[:to_cancel]
        for oid in ids:
            await self._cancel_order(self._yf_passive_client, oid)

    async def _cancel_order(self, client: MarketClient, order_id: str) -> None:
        pl_variants = (
            {"order_id": order_id},
            {"id": order_id},
        )
        success = False
        for payload in pl_variants:
            try:
                resp = await req(client, "order.cancel", payload, timeout=3.0)
                success = True
                break
            except Exception:
                continue
        if success:
            with contextlib.suppress(Exception):
                px = self._yf_anchor_ids.pop(order_id, None)
            print(f"[cancel] src=YF-Anchor id={order_id} px={self._fmt(px)} ok")
