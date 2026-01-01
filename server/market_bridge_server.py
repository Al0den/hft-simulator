"""Simplified trading bridge server.

This FastAPI app provides a lightweight trading API with session cookies,
static symbols, synthetic quotes, and in-memory order storage. It is designed
for the demo UI in ``website/`` and intentionally keeps the surface area small.
"""
from __future__ import annotations

import math
import os
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

from fastapi import Cookie, Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

app = FastAPI(title="HFT Simulator", version="2.0")

_default_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
_env_origins = os.getenv("ALLOWED_ORIGINS")
_allowed_origins = (
    [o.strip() for o in _env_origins.split(",") if o.strip()]
    if _env_origins
    else _default_origins
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@dataclass
class Session:
    session_id: str
    username: str
    created_at: float


@dataclass
class Order:
    id: int
    symbol: str
    side: str
    quantity: int
    price: float
    status: str
    created_at: float


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=40)


class OrderRequest(BaseModel):
    symbol: str = Field(..., min_length=1)
    side: str = Field(..., pattern="^(buy|sell)$")
    quantity: int = Field(..., gt=0, le=1_000_000)
    price: float = Field(..., gt=0)


_sessions: Dict[str, Session] = {}
_orders: Dict[str, List[Order]] = {}
_order_counter = 0

_base_prices = {
    "AAPL": 180.0,
    "MSFT": 420.0,
    "AMZN": 150.0,
    "BTCUSD": 65_000.0,
    "ETHUSD": 3_500.0,
}


def _next_order_id() -> int:
    global _order_counter
    _order_counter += 1
    return _order_counter


def _quote_for(symbol: str) -> Optional[dict]:
    base = _base_prices.get(symbol)
    if base is None:
        return None
    t = time.time()
    drift = math.sin(t / 15.0) * 0.004 * base
    spread = max(0.01 * base * 0.01, 0.02 * base * 0.001)
    mid = base + drift
    bid = round(mid - spread, 2)
    ask = round(mid + spread, 2)
    return {
        "symbol": symbol,
        "bid": bid,
        "ask": ask,
        "mid": round((bid + ask) / 2, 2),
        "updated_at": int(t * 1000),
    }


def get_session(session_id: Optional[str] = Cookie(default=None)) -> Session:
    if not session_id or session_id not in _sessions:
        raise HTTPException(status_code=401, detail="Session expired; please log in again")
    return _sessions[session_id]


@app.get("/")
def root() -> dict:
    return {
        "service": "hft-simulator",
        "version": app.version,
        "endpoints": ["/api/login", "/api/session", "/api/symbols", "/api/quotes", "/api/order", "/api/orders"],
    }


@app.post("/api/login")
def login(payload: LoginRequest, response: Response) -> dict:
    username = payload.username.strip()
    if not username:
        raise HTTPException(status_code=400, detail="Username is required")
    session_id = uuid.uuid4().hex
    session = Session(session_id=session_id, username=username, created_at=time.time())
    _sessions[session_id] = session
    response.set_cookie(
        key="session_id",
        value=session_id,
        max_age=7 * 24 * 60 * 60,
        httponly=True,
        samesite="lax",
    )
    return {"session_id": session_id, "username": username, "created_at": session.created_at}


@app.post("/api/logout")
def logout(response: Response, session: Session = Depends(get_session)) -> dict:
    _sessions.pop(session.session_id, None)
    _orders.pop(session.session_id, None)
    response.delete_cookie("session_id")
    return {"ok": True}


@app.get("/api/session")
def session_info(session: Session = Depends(get_session)) -> dict:
    return {
        "session_id": session.session_id,
        "username": session.username,
        "created_at": session.created_at,
    }


@app.get("/api/symbols")
def list_symbols() -> dict:
    return {
        "symbols": [
            {"symbol": sym, "description": f"Synthetic price for {sym}"}
            for sym in sorted(_base_prices.keys())
        ]
    }


@app.get("/api/quotes")
def list_quotes() -> dict:
    quotes = [_quote_for(sym) for sym in sorted(_base_prices.keys())]
    return {"quotes": [q for q in quotes if q]}


@app.post("/api/order")
def place_order(payload: OrderRequest, session: Session = Depends(get_session)) -> dict:
    symbol = payload.symbol.upper()
    if symbol not in _base_prices:
        raise HTTPException(status_code=400, detail="Unknown symbol")
    order = Order(
        id=_next_order_id(),
        symbol=symbol,
        side=payload.side,
        quantity=payload.quantity,
        price=round(payload.price, 2),
        status="accepted",
        created_at=time.time(),
    )
    _orders.setdefault(session.session_id, []).append(order)
    return {"order": asdict(order)}


@app.get("/api/orders")
def list_orders(session: Session = Depends(get_session)) -> dict:
    orders = _orders.get(session.session_id, [])
    return {"orders": [asdict(o) for o in sorted(orders, key=lambda o: o.id, reverse=True)]}


@app.delete("/api/order/{order_id}")
def cancel_order(order_id: int, session: Session = Depends(get_session)) -> dict:
    orders = _orders.get(session.session_id, [])
    for o in orders:
        if o.id == order_id:
            o.status = "cancelled"
            return {"order": asdict(o)}
    raise HTTPException(status_code=404, detail="Order not found")
