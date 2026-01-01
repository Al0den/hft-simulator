import asyncio
import os
import time
import uuid
from typing import Dict, Optional, Set

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, root_validator

from .clients import CmdClient, MdHub


def _socket_path(primary: str, fallback: str, default: str) -> str:
    return os.getenv(primary) or os.getenv(fallback) or default


CMD_SOCKET = _socket_path("CMD_SOCK", "HFT_CMD_SOCK", "/tmp/hft_cmd.sock")
MD_SOCKET = _socket_path("MD_SOCK", "HFT_MD_SOCK", "/tmp/hft_md.sock")


class SessionEntry(BaseModel):
    token: str
    user: str
    session: str
    created_at: float
    client: CmdClient

    class Config:
        arbitrary_types_allowed = True


class SessionManager:
    def __init__(self, cmd_sock: str) -> None:
        self.cmd_sock = cmd_sock
        self._sessions: Dict[str, SessionEntry] = {}
        self._unicast_subscribers: Dict[str, Set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def create(self) -> SessionEntry:
        client = CmdClient(self.cmd_sock)
        await client.start()
        resp = await client.request("auth.login", {})
        payload = _unwrap_payload(resp)
        if payload.get("status") == "error":
            raise HTTPException(status_code=502, detail=payload)

        token = uuid.uuid4().hex
        entry = SessionEntry(
            token=token,
            user=str(payload.get("user")),
            session=str(payload.get("session")),
            created_at=time.time(),
            client=client,
        )

        def _forward(evt: Dict) -> None:
            asyncio.create_task(self._fanout(token, evt))

        client.add_unicast_handler(_forward)

        async with self._lock:
            self._sessions[token] = entry
        return entry

    async def get(self, token: Optional[str]) -> SessionEntry:
        if not token:
            raise HTTPException(status_code=401, detail="missing session token")
        async with self._lock:
            entry = self._sessions.get(token)
        if not entry:
            raise HTTPException(status_code=401, detail="unknown session token; call /login")
        return entry

    async def add_ws(self, token: str, ws: WebSocket) -> None:
        async with self._lock:
            self._unicast_subscribers.setdefault(token, set()).add(ws)

    async def remove_ws(self, token: str, ws: WebSocket) -> None:
        async with self._lock:
            subs = self._unicast_subscribers.get(token)
            if subs and ws in subs:
                subs.remove(ws)
            if subs and len(subs) == 0:
                self._unicast_subscribers.pop(token, None)

    async def _fanout(self, token: str, evt: Dict) -> None:
        async with self._lock:
            targets = list(self._unicast_subscribers.get(token, set()))
        for ws in targets:
            try:
                await ws.send_json(evt)
            except Exception:
                await self.remove_ws(token, ws)

    async def close(self) -> None:
        async with self._lock:
            sessions = list(self._sessions.values())
        for entry in sessions:
            try:
                await entry.client.close()
            except Exception:
                pass
        self._sessions.clear()
        self._unicast_subscribers.clear()


class OrderRequest(BaseModel):
    sym: str = Field(..., description="Symbol name")
    side: str = Field(..., description="buy|sell")
    qty: int = Field(..., ge=1)
    type: str = Field("limit", description="limit|ATP")
    price: Optional[str] = Field(None, description="Required for limit orders")
    tif: str = Field("GTC", description="IOC|FOK|GTC")
    client_order_id: Optional[str] = None


class CancelRequest(BaseModel):
    order_id: Optional[str] = None
    client_order_id: Optional[str] = None

    @root_validator
    def _require_target(cls, values: Dict) -> Dict:
        if not values.get("order_id") and not values.get("client_order_id"):
            raise ValueError("order_id or client_order_id is required")
        return values


app = FastAPI(title="HFT Simulator Gateway", version="1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

sessions = SessionManager(CMD_SOCKET)
md_hub = MdHub(MD_SOCKET)


@app.on_event("startup")
async def _startup() -> None:
    # Start MD stream in the background; it will retry until the market is up.
    asyncio.create_task(md_hub.start())


@app.on_event("shutdown")
async def _shutdown() -> None:
    await sessions.close()
    await md_hub.close()


async def require_session(request: Request) -> SessionEntry:
    token = request.headers.get("X-Session") or request.cookies.get("hft_session")
    return await sessions.get(token)


@app.get("/health")
async def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/login")
async def login(request: Request, response: Response) -> Dict[str, str]:
    cookie_token = request.cookies.get("hft_session")
    entry: SessionEntry
    try:
        entry = await sessions.get(cookie_token)
    except HTTPException:
        entry = await sessions.create()

    response.set_cookie(
        "hft_session",
        entry.token,
        max_age=24 * 3600,
        httponly=False,
        samesite="lax",
    )
    return {"session": entry.token, "market_session": entry.session, "user": entry.user}


@app.get("/symbols")
async def list_symbols(session: SessionEntry = Depends(require_session)) -> Dict:
    resp = await session.client.request("symbols.list", {})
    return _unwrap_payload(resp)


@app.get("/book/{symbol}")
async def get_book(symbol: str, depth: int = Query(10, ge=1, le=100), session: SessionEntry = Depends(require_session)) -> Dict:
    resp = await session.client.request("book.get", {"sym": symbol, "depth": depth})
    return _unwrap_payload(resp)


@app.get("/orders")
async def list_orders(session: SessionEntry = Depends(require_session)) -> Dict:
    resp = await session.client.request("order.list", {})
    return _unwrap_payload(resp)


@app.post("/orders")
async def place_order(body: OrderRequest, session: SessionEntry = Depends(require_session)) -> Dict:
    payload = body.dict(exclude_none=True)
    resp = await session.client.request("order.place", payload)
    return _unwrap_payload(resp)


@app.post("/orders/cancel")
async def cancel_order(body: CancelRequest, session: SessionEntry = Depends(require_session)) -> Dict:
    resp = await session.client.request("order.cancel", body.dict(exclude_none=True))
    return _unwrap_payload(resp)


@app.get("/portfolio")
async def portfolio(session: SessionEntry = Depends(require_session)) -> Dict:
    resp = await session.client.request("portfolio.get", {})
    return _unwrap_payload(resp)


@app.get("/candles")
async def candles(
    sym: str = Query(..., description="Symbol name"),
    interval_ms: int = Query(..., gt=0),
    since_ns: Optional[int] = Query(None),
    until_ns: Optional[int] = Query(None),
    limit: Optional[int] = Query(None, gt=0),
    last_full_candle_seq: Optional[int] = Query(None),
    session: SessionEntry = Depends(require_session),
) -> Dict:
    payload = {
        "sym": sym,
        "interval_ms": interval_ms,
    }
    if since_ns is not None:
        payload["since_ns"] = since_ns
    if until_ns is not None:
        payload["until_ns"] = until_ns
    if limit is not None:
        payload["limit"] = limit
    if last_full_candle_seq is not None:
        payload["last_full_candle_seq"] = last_full_candle_seq
    resp = await session.client.request("candles.get", payload)
    return _unwrap_payload(resp)


@app.websocket("/ws/md")
async def ws_md(ws: WebSocket, symbols: Optional[str] = Query(default=None, description="Comma-separated symbols")) -> None:
    await ws.accept()
    symbol_set = None
    if symbols:
        symbol_set = {s.strip() for s in symbols.split(",") if s.strip()}
    subscriber = await md_hub.add(ws, symbol_set)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await md_hub.remove(subscriber)


@app.websocket("/ws/unicast")
async def ws_unicast(ws: WebSocket, session: str = Query(..., description="Session token from /login")) -> None:
    await sessions.get(session)
    await ws.accept()
    await sessions.add_ws(session, ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await sessions.remove_ws(session, ws)


def _unwrap_payload(resp: Dict) -> Dict:
    if not isinstance(resp, dict) or resp.get("type") != "response":
        raise HTTPException(status_code=502, detail="Invalid response from market")
    payload = resp.get("payload") if isinstance(resp, dict) else None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="Invalid response from market")
    if payload.get("status") == "error":
        raise HTTPException(status_code=400, detail=payload)
    return payload


__all__ = ["app"]
