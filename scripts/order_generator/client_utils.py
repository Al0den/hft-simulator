from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, Optional
import contextlib
import os
import sys


# Prefer local source tree if present to avoid incompatible installed versions
MarketClient = None  # type: ignore[assignment]

# Prefer local source tree package if available, by prepending its root to sys.path
_here = os.path.dirname(os.path.abspath(__file__))
_local_root = os.path.abspath(os.path.join(_here, os.pardir, "..", "market-client"))
if os.path.isdir(_local_root):
    if _local_root not in sys.path:
        sys.path.insert(0, _local_root)
    try:
        from alodenhftmarketclient import MarketClient as _MC  # type: ignore
        MarketClient = _MC  # type: ignore[assignment]
    except Exception:
        try:
            from alodenhftmarketclient.client import MarketClient as _MC  # type: ignore
            MarketClient = _MC  # type: ignore[assignment]
        except Exception:
            MarketClient = None  # type: ignore[assignment]

# Fallback to other names if local is not present
if MarketClient is None:
    try:
        from market_client import MarketClient as _MC  # type: ignore
        MarketClient = _MC  # type: ignore[assignment]
    except Exception:
        try:
            from alodenhftmarketclient.client import MarketClient as _MC  # type: ignore
            MarketClient = _MC  # type: ignore[assignment]
        except Exception:
            pass

if MarketClient is None:  # pragma: no cover
    raise ImportError("Could not import MarketClient (checked local ../market-client, market_client, and alodenhftmarketclient.client)")


Json = Dict[str, Any]


async def connect_clients(base_url: str,
                          token_maker: Optional[str],
                          token_taker_buy: Optional[str],
                          token_taker_sell: Optional[str],
                          *,
                          connect_md: bool = True,
                          on_cmd_event: Optional[Callable[[Json], None]] = None) -> tuple[MarketClient, MarketClient, MarketClient]:
    """Create three MarketClient sessions: makers, taker_buy, taker_sell.
    Best-effort open CMD/MD and set event hooks if supported.
    """
    makers = MarketClient(base_url)
    taker_buy = MarketClient(base_url)
    taker_sell = MarketClient(base_url)

    # Handshake with optional tokens; if tokens are None, perform a standard handshake
    await makers.handshake(token=token_maker)
    await taker_buy.handshake(token=token_taker_buy)
    await taker_sell.handshake(token=token_taker_sell)

    # Optional: login over CMD path if server expects it
    with contextlib.suppress(Exception):
        await req(makers, "auth.login", {"api_key": "TEST", "nonce": "1", "sig": "NONE"})
    with contextlib.suppress(Exception):
        await req(taker_buy, "auth.login", {"api_key": "TEST", "nonce": "2", "sig": "NONE"})
    with contextlib.suppress(Exception):
        await req(taker_sell, "auth.login", {"api_key": "TEST", "nonce": "3", "sig": "NONE"})

    # Optional: register event hook and open CMD
    if on_cmd_event is not None:
        try:
            if hasattr(makers, "set_event_hook"):
                makers.set_event_hook(on_cmd_event)  # type: ignore[attr-defined]
            if hasattr(taker_buy, "set_event_hook"):
                taker_buy.set_event_hook(on_cmd_event)  # type: ignore[attr-defined]
            if hasattr(taker_sell, "set_event_hook"):
                taker_sell.set_event_hook(on_cmd_event)  # type: ignore[attr-defined]
        except Exception:
            pass
        for client in (makers, taker_buy, taker_sell):
            try:
                if hasattr(client, "open_cmd"):
                    # Fire and forget; events will flow in background per client implementation
                    await client.open_cmd()  # type: ignore[attr-defined]
            except Exception:
                pass

    # Optional: open MD streams
    if connect_md:
        for client in (makers, taker_buy, taker_sell):
            try:
                if hasattr(client, "open_md"):
                    await client.open_md()  # type: ignore[attr-defined]
            except Exception:
                pass

    return makers, taker_buy, taker_sell


async def req(client: MarketClient, op: str, payload: Optional[Json] = None, *, timeout: float = 5.0) -> Json:
    payload = payload or {}
    if hasattr(client, "send"):
        return await client.send(op, payload, timeout=timeout)  # type: ignore[attr-defined]
    return await client.api_request(op, payload, timeout=timeout)


async def get_bbo(client: MarketClient, sym: str, *, tick_size: float = 0.01) -> tuple[Optional[int], Optional[int]]:
    # Prefer in-memory snapshot if available
    try:
        snap = client.book_snapshot(sym, depth=1)  # type: ignore[attr-defined]
        if snap:
            bids = snap.get("bids") or []
            asks = snap.get("asks") or []
            bb = int(round(float(bids[0][0]) / tick_size)) if bids else None
            ba = int(round(float(asks[0][0]) / tick_size)) if asks else None
            return bb, ba
    except Exception:
        pass

    # Fallback: on-demand book.get
    resp = await req(client, "book.get", {"sym": sym, "depth": 1, "side": "both"})
    payload = resp.get("payload", {})
    bids = payload.get("bids", [])
    asks = payload.get("asks", [])
    bb = int(round(float(bids[0][0]) / tick_size)) if bids else None
    ba = int(round(float(asks[0][0]) / tick_size)) if asks else None
    return bb, ba
async def new_client(base_url: str,
                     *,
                     token: Optional[str] = None,
                     connect_md: bool = False,
                     on_cmd_event: Optional[Callable[[Json], None]] = None,
                     label: Optional[str] = None) -> MarketClient:
    c = MarketClient(base_url)
    try:
        hs = await c.handshake(token=token)
        # Attach user metadata for logging
        try:
            setattr(c, "_user_id", getattr(hs, "user_id", None))
            if label is not None:
                setattr(c, "_label", label)
        except Exception:
            pass
    except Exception:
        # Ensure we bubble up errors, but don't block attaching attributes
        raise
    # Best-effort login
    with contextlib.suppress(Exception):
        await req(c, "auth.login", {"api_key": "TEST", "nonce": "0", "sig": "NONE"})
    if on_cmd_event is not None:
        with contextlib.suppress(Exception):
            if hasattr(c, "set_event_hook"):
                c.set_event_hook(on_cmd_event)  # type: ignore[attr-defined]
    # Open CMD and optionally MD
    with contextlib.suppress(Exception):
        if hasattr(c, "open_cmd"):
            await c.open_cmd()  # type: ignore[attr-defined]
    if connect_md:
        with contextlib.suppress(Exception):
            if hasattr(c, "open_md"):
                await c.open_md()  # type: ignore[attr-defined]
    return c
