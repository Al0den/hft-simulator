"""
Market Bridge Server (Python, FastAPI + asyncio)

Bridges the Market process' Unix Domain Sockets (CMD + MD) to HTTP + WebSocket
APIs for remote clients. Implements the JSON envelope and ops documented in the
uploaded IPC specs.

Endpoints (REST):
  POST /login                         -> auth.login
  GET  /symbols                       -> symbols.list
  GET  /book/{sym}                    -> book.get
  POST /order.place                   -> order.place
  POST /order.cancel                  -> order.cancel
  GET  /orders                        -> order.list
  GET  /order.history                 -> order.history (by order_id or client_order_id)
  GET  /portfolio                     -> portfolio.get
  GET  /candles                       -> candles.get

WebSockets:
  /ws/md?symbols=AAPL,MSFT           -> broadcast MD events; optional symbol filter
  /ws/unicast?session=s_123          -> unicast events from CMD (trade, order.update)

Run:
  uvicorn market_bridge_server:app --reload --port 8080

Env vars:
  CMD_SOCK=/tmp/hft_cmd.sock
  MD_SOCK=/tmp/hft_md.sock

Notes:
- Single shared CMD connection with request/response correlation.
- MD reader broadcasts to subscribed websockets with basic filtering.
- Minimal auth: the server simply passes through auth.login and returns the
  Market's session id; use it to subscribe to /ws/unicast.
- This is a reference implementation; harden for prod (timeouts, backpressure,
  multi-process scaling, auth, rate limits) as needed.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Callable, List, Set
from contextlib import asynccontextmanager
import base64
import hmac
import hashlib
import threading

# FastAPI 0.110 with Pydantic 1.x does not yet support Python 3.13+.
# Provide a clear error instead of the opaque Pydantic ConfigError raised during import.
if sys.version_info >= (3, 13):
    raise SystemExit(
        "Python 3.13+ is not supported by this gateway. "
        "Please run it with Python 3.11 or 3.12 (matching the packaged dependencies)."
    )

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Query
from fastapi import Body, Request, Response
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Tuple

from .config import get_settings

CMD_SOCK = os.environ.get("CMD_SOCK", "/tmp/hft_cmd.sock")
MD_SOCK = os.environ.get("MD_SOCK", "/tmp/hft_md.sock")
PROTOCOL_VERSION = "1.0"

# Settings need to be initialized before any module-level usage (e.g. AdminStore)
settings = get_settings()

# Verbose logging flag (can be toggled via env or --verbose when run as script)
def _env_truthy(name: str, default: bool = False) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    v = v.strip().lower()
    return v in {"1", "true", "yes", "on"}

VERBOSE: bool = (
    _env_truthy("GATEWAY_VERBOSE", False)
    or _env_truthy("VERBOSE", False)
)

def vlog(msg: str, data: dict | list | str | None = None) -> None:
    if not VERBOSE:
        return
    ts = time.strftime("%H:%M:%S", time.localtime()) + f".{int((time.time()%1)*1000):03d}"
    if data is None:
        print(f"[{ts}] {msg}")
    else:
        try:
            payload = json.dumps(data, separators=(",", ":"))
        except Exception:
            payload = str(data)
        print(f"[{ts}] {msg} {payload}")

# --------------------------------------------------------------------------------------
# Utilities
# --------------------------------------------------------------------------------------

def rfc3339_now_ms() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + f".{int((time.time()%1)*1000):03d}Z"


def new_msg_id() -> str:
    return uuid.uuid4().hex


# --------------------------------------------------------------------------------------
# CMD (request/response + unicast events) client
# --------------------------------------------------------------------------------------

class CmdClient:
    def __init__(self, path: str) -> None:
        self.path = path
        self._write_lock = asyncio.Lock()
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._pending: Dict[str, asyncio.Future] = {}
        self._unicast_handlers: List[Callable[[Dict[str, Any]], None]] = []
        self._rx_task: Optional[asyncio.Task] = None
        self._connect_task: Optional[asyncio.Task] = None
        self._connected_evt = asyncio.Event()

    async def start(self, wait_for_connection: bool = True) -> None:
        """Start background connection management.

        If ``wait_for_connection`` is False the caller will not block while the
        Unix socket is unavailable (e.g. when the market process has not
        started yet). Callers that need an active connection should pass
        ``wait_for_connection=True`` or await ``self._connected_evt``.
        """
        if not self._connect_task or self._connect_task.done():
            self._connect_task = asyncio.create_task(
                self._connection_loop(), name="cmd_connect_loop"
            )
        if wait_for_connection:
            await self._connected_evt.wait()

    async def _connection_loop(self) -> None:
        while True:
            try:
                self._reader, self._writer = await asyncio.open_unix_connection(
                    self.path
                )
                self._connected_evt.set()
                if not self._rx_task or self._rx_task.done():
                    self._rx_task = asyncio.create_task(
                        self._reader_loop(), name="cmd_reader"
                    )
                await self._rx_task
            except Exception:
                pass
            finally:
                self._connected_evt.clear()
                await asyncio.sleep(0.5)

    async def _reader_loop(self) -> None:
        assert self._reader is not None
        while True:
            try:
                line = await self._reader.readline()
                if not line:
                    break
                msg = json.loads(line.decode("utf-8"))
                # Route responses vs unicast events
                t = msg.get("type")
                if t == "response":
                    corr_id = msg.get("corr_id")
                    fut = self._pending.pop(corr_id, None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                elif t == "event" and msg.get("route") == "unicast":
                    for h in list(self._unicast_handlers):
                        try:
                            h(msg)
                        except Exception:
                            pass
            except Exception:
                await asyncio.sleep(0.2)
                break

    def add_unicast_handler(self, h: Callable[[Dict[str, Any]], None]) -> Callable[[], None]:
        self._unicast_handlers.append(h)
        def remove() -> None:
            try:
                self._unicast_handlers.remove(h)
            except ValueError:
                pass
        return remove

    async def request(self, op: str, payload: Dict[str, Any], as_ctx: Optional[str] = None) -> Dict[str, Any]:
        await self._connected_evt.wait()
        assert self._writer is not None
        msg_id = new_msg_id()
        req = {
            "type": "request",
            "ver": PROTOCOL_VERSION,
            "msg_id": msg_id,
            "op": op,
            "payload": payload or {},
        }
        if as_ctx:
            req["as"] = as_ctx
        data = (json.dumps(req, separators=(",", ":")) + "\n").encode("utf-8")
        vlog(f"=> CMD {op} id={msg_id}", req)
        fut: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending[msg_id] = fut
        async with self._write_lock:
            self._writer.write(data)
            await self._writer.drain()
        # Wait for response (consider adding timeout)
        resp = await fut
        vlog(f"<= CMD {op} id={msg_id}", resp)
        return resp


# --------------------------------------------------------------------------------------
# MD broadcast hub (fanout to many websockets)
# --------------------------------------------------------------------------------------

@dataclass(eq=False)
class _WSClient:
    ws: WebSocket
    symbol_filter: Optional[Set[str]] = None


class MdHub:
    def __init__(self, path: str) -> None:
        self.path = path
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._rx_task: Optional[asyncio.Task] = None
        self._connect_task: Optional[asyncio.Task] = None
        self._connected_evt = asyncio.Event()
        self._clients: Set[_WSClient] = set()
        self._clients_lock = asyncio.Lock()

    async def start(self, wait_for_connection: bool = True) -> None:
        if not self._connect_task or self._connect_task.done():
            self._connect_task = asyncio.create_task(
                self._connection_loop(), name="md_connect_loop"
            )
        if wait_for_connection:
            await self._connected_evt.wait()

    async def _connection_loop(self) -> None:
        while True:
            try:
                self._reader, self._writer = await asyncio.open_unix_connection(
                    self.path
                )
                self._connected_evt.set()
                if not self._rx_task or self._rx_task.done():
                    self._rx_task = asyncio.create_task(
                        self._reader_loop(), name="md_reader"
                    )
                await self._rx_task
            except Exception:
                pass
            finally:
                self._connected_evt.clear()
                await asyncio.sleep(0.5)

    async def _reader_loop(self) -> None:
        assert self._reader is not None
        while True:
            try:
                line = await self._reader.readline()
                if not line:
                    break
                msg = json.loads(line.decode("utf-8"))
                if msg.get("type") == "event" and msg.get("route") == "broadcast":
                    sym = msg.get("payload", {}).get("sym")
                    await self._broadcast(msg, sym)
            except Exception:
                await asyncio.sleep(0.1)
                break

    async def register(self, ws: WebSocket, symbols: Optional[Set[str]]) -> _WSClient:
        client = _WSClient(ws=ws, symbol_filter=(set(s.upper() for s in symbols) if symbols else None))
        async with self._clients_lock:
            self._clients.add(client)
        return client

    async def unregister(self, client: _WSClient) -> None:
        async with self._clients_lock:
            self._clients.discard(client)

    async def _broadcast(self, msg: Dict[str, Any], sym: Optional[str]) -> None:
        dead: List[_WSClient] = []
        async with self._clients_lock:
            for c in self._clients:
                try:
                    if c.symbol_filter and sym and sym.upper() not in c.symbol_filter:
                        continue
                    await c.ws.send_text(json.dumps(msg))
                except Exception:
                    dead.append(c)
            for d in dead:
                self._clients.discard(d)


# --------------------------------------------------------------------------------------
# Unicast hub (trade/order.update fanout based on session)
# --------------------------------------------------------------------------------------

class UnicastHub:
    def __init__(self) -> None:
        self._session_subs: Dict[str, Set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def add(self, session: str, ws: WebSocket) -> None:
        async with self._lock:
            self._session_subs.setdefault(session, set()).add(ws)

    async def remove(self, session: str, ws: WebSocket) -> None:
        async with self._lock:
            subs = self._session_subs.get(session)
            if subs:
                subs.discard(ws)
                if not subs:
                    self._session_subs.pop(session, None)

    async def fanout(self, evt: Dict[str, Any]) -> None:
        session = evt.get("user") or evt.get("session")
        if not session:
            return
        async with self._lock:
            targets = list(self._session_subs.get(session, set()))
        dead: List[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(json.dumps(evt))
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                subs = self._session_subs.get(session, set())
                for d in dead:
                    subs.discard(d)


# --------------------------------------------------------------------------------------
# FastAPI wiring
# --------------------------------------------------------------------------------------


# --------------------------------------------------------------------------------------
# Authentication & user registry
# --------------------------------------------------------------------------------------

class UserEntry(BaseModel):
    uid: str
    user: str
    session: str
    created_ts_ms: int
    last_seen_ts_ms: int


class UserRegistry:
    def __init__(self) -> None:
        self._by_uid: Dict[str, Tuple[UserEntry, CmdClient]] = {}
        self._lock = asyncio.Lock()

    async def get_or_create(self, uid: Optional[str]) -> Tuple[UserEntry, CmdClient, bool]:
        # returns (entry, client, created)
        now_ms = int(time.time() * 1000)
        if uid and uid in self._by_uid:
            entry, client = self._by_uid[uid]
            entry.last_seen_ts_ms = now_ms
            return entry, client, False

        # Create a new per-user CMD client and login to Market
        new_uid = uuid.uuid4().hex
        client = CmdClient(CMD_SOCK)
        await client.start()
        # Perform market login to obtain user/session
        rsp = await client.request("auth.login", {})
        pl = rsp.get("payload", {})
        if pl.get("status") != "ok":
            raise HTTPException(status_code=500, detail=pl)
        entry = UserEntry(
            uid=new_uid,
            user=str(pl.get("user")),
            session=str(pl.get("session")),
            created_ts_ms=now_ms,
            last_seen_ts_ms=now_ms,
        )

        # Route this user's unicast events to WebSocket subscribers
        def on_unicast(evt: Dict[str, Any]) -> None:
            asyncio.create_task(unicast_hub.fanout(evt))
        client.add_unicast_handler(on_unicast)

        async with self._lock:
            self._by_uid[new_uid] = (entry, client)
        vlog("AUTH new user", entry.dict())
        return entry, client, True

    async def require_user(self, request: Request) -> Tuple[UserEntry, CmdClient]:
        cookie_name = "gw_uid"
        uid = request.cookies.get(cookie_name)
        if not settings.enable_auth:
            # Fallback to shared client; ensure logged in once lazily
            if not hasattr(self, "_shared_logged_in"):
                try:
                    # Try a login to unlock Market commands
                    asyncio.create_task(self._ensure_shared_login())
                except Exception:
                    pass
            dummy = UserEntry(uid="shared", user="shared", session="shared", created_ts_ms=0, last_seen_ts_ms=0)
            return dummy, cmd
        # Enforce cookie presence
        if not uid or uid not in self._by_uid:
            raise HTTPException(status_code=401, detail="AUTH_REQUIRED: login first")
        entry, client = self._by_uid[uid]
        entry.last_seen_ts_ms = int(time.time() * 1000)
        return entry, client

    async def _ensure_shared_login(self) -> None:
        if getattr(self, "_shared_logged_in", False):
            return
        try:
            rsp = await cmd.request("auth.login", {})
            if rsp.get("payload", {}).get("status") == "ok":
                self._shared_logged_in = True  # type: ignore
                vlog("Shared CMD login ok", rsp.get("payload"))
        except Exception as e:
            vlog("Shared CMD login failed", {"error": str(e)})


user_registry = UserRegistry()


class AdminStore:
    def __init__(self, path: str) -> None:
        self.path = path
        self._admins: Set[str] = set()
        self._lock = threading.Lock()
        self.reload()

    def reload(self) -> None:
        admins: Set[str] = set()
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    admins.add(s)
        except FileNotFoundError:
            pass
        self._admins = admins

    def is_admin(self, user_id: str) -> bool:
        return user_id in self._admins

    def add(self, user_id: str) -> bool:
        user_id = user_id.strip()
        if not user_id:
            return False
        with self._lock:
            if user_id in self._admins:
                return False
            self._admins.add(user_id)
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(user_id + "\n")
            return True


admins = AdminStore(settings.admins_file)


class PasskeyChallengeManager:
    def __init__(self) -> None:
        self._challenges: Dict[str, tuple[str, float]] = {}
        self._lock = asyncio.Lock()

    async def create(self) -> tuple[str, str]:
        nonce = base64.b64encode(os.urandom(32)).decode("ascii")
        cid = uuid.uuid4().hex
        expires = time.time() + 60.0
        async with self._lock:
            self._prune_locked(time.time())
            self._challenges[cid] = (nonce, expires)
        return cid, nonce

    async def consume(self, challenge_id: str) -> Optional[str]:
        now = time.time()
        async with self._lock:
            self._prune_locked(now)
            entry = self._challenges.pop(challenge_id, None)
        if not entry:
            return None
        nonce, expires = entry
        if expires < now:
            return None
        return nonce

    def _prune_locked(self, now: float) -> None:
        expired = [cid for cid, (_, exp) in self._challenges.items() if exp < now]
        for cid in expired:
            self._challenges.pop(cid, None)


passkey_challenges = PasskeyChallengeManager()


def _passkey_expected_proof(passkey: str, nonce_b64: str) -> str:
    try:
        nonce = base64.b64decode(nonce_b64)
    except Exception:
        return ""
    digest = hmac.new(passkey.encode("utf-8"), nonce, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


@asynccontextmanager
async def lifespan(_: FastAPI):
    await cmd.start(wait_for_connection=False)
    await md.start(wait_for_connection=False)
    print(
        f"[startup] Auth enabled: {settings.enable_auth}"
        f" | cookie_secure={settings.cookie_secure}"
        f" | samesite={settings.cookie_samesite}"
        f" | verbose={VERBOSE}"
    )
    print(f"[startup] Admins loaded: {len(admins._admins)} from {settings.admins_file}")

    def on_unicast(evt: Dict[str, Any]) -> None:
        asyncio.create_task(unicast_hub.fanout(evt))

    remove_handler = cmd.add_unicast_handler(on_unicast)
    try:
        yield
    finally:
        remove_handler()


app = FastAPI(title="Market Bridge Server", version="0.1.0", lifespan=lifespan)

cors_origins = settings.allowed_origins or ["*"]
cors_allow_credentials = settings.enable_auth and cors_origins != ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=cors_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------- Pydantic models for requests -----------------------------

class BookGetQuery(BaseModel):
    depth: int = Field(10, ge=1, le=200)
    side: str = Field("both", pattern=r"^(both|bids|asks)$")

class OrderPlaceBody(BaseModel):
    sym: str
    side: str = Field(..., pattern=r"^(buy|sell)$")
    type: str = Field("limit", pattern=r"^(limit|ATP)$")
    price: Optional[str] = None
    qty: int
    tif: str = Field("GTC", pattern=r"^(IOC|FOK|GTC)$")
    client_order_id: Optional[str] = None

class OrderCancelBody(BaseModel):
    order_id: Optional[str] = None
    client_order_id: Optional[str] = None

class OrderHistoryQuery(BaseModel):
    order_id: Optional[str] = None
    client_order_id: Optional[str] = None

class CandlesQuery(BaseModel):
    sym: str
    interval_ms: int = Field(..., gt=0)
    since_ns: Optional[int] = None
    until_ns: Optional[int] = None
    limit: Optional[int] = Field(60, gt=0, le=5000)
    last_full_candle_seq: Optional[int] = None


class AdminPortfolioAddBody(BaseModel):
    user: str = Field(..., min_length=1)
    sym: str
    qty: int = Field(..., gt=0)

class AdminCashAddBody(BaseModel):
    user: str = Field(..., min_length=1)
    amount_subunits: str = Field(..., pattern=r"^-?\d+$")


class PasskeyVerifyBody(BaseModel):
    challenge_id: str = Field(..., min_length=4)
    proof: str = Field(..., min_length=8)


# ------------------------------------ REST APIs --------------------------------------

@app.post("/login")
async def login(request: Request) -> JSONResponse:
    vlog("HTTP POST /login")
    # If auth is disabled, still allow /login to prime the shared session
    if not settings.enable_auth:
        resp = await cmd.request("auth.login", {})
        payload = resp.get("payload", {})
        if payload.get("status") != "ok":
            raise HTTPException(status_code=500, detail=payload)
        user = str(payload.get("user", ""))
        payload["is_admin"] = admins.is_admin(user)
        payload["passkey_enabled"] = bool(settings.admin_passkey)
        out = JSONResponse(payload)
        vlog("HTTP RESP /login", payload)
        return out

    # Try to reuse existing user via cookie
    existing_uid = request.cookies.get("gw_uid")
    entry, _client, created = await user_registry.get_or_create(existing_uid)
    payload = {
        "status": "ok",
        "user": entry.user,
        "session": entry.session,
        "is_admin": admins.is_admin(entry.user),
        "passkey_enabled": bool(settings.admin_passkey),
    }
    out = JSONResponse(payload)
    # Set/refresh cookie
    out.set_cookie(
        key="gw_uid",
        value=entry.uid,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=60 * 60 * 24 * 30,
    )
    vlog("HTTP RESP /login", {**payload, "created": created})
    return out

@app.get("/symbols")
async def symbols_list(request: Request) -> JSONResponse:
    vlog("HTTP GET /symbols")
    _entry, client = await user_registry.require_user(request)
    resp = await client.request("symbols.list", {})
    out = resp.get("payload", {})
    vlog("HTTP RESP /symbols", out)
    return JSONResponse(out)

@app.get("/book/{sym}")
async def book_get(request: Request, sym: str, depth: int = 10, side: str = "both") -> JSONResponse:
    q = BookGetQuery(depth=depth, side=side)
    vlog("HTTP GET /book", {"sym": sym, "depth": q.depth, "side": q.side})
    _entry, client = await user_registry.require_user(request)
    resp = await client.request("book.get", {"sym": sym, "depth": q.depth, "side": q.side})
    out = resp.get("payload", {})
    vlog("HTTP RESP /book", out)
    return JSONResponse(out)

@app.post("/order.place")
async def order_place(request: Request, body: OrderPlaceBody = Body(...)) -> JSONResponse:
    p = body.dict(exclude_none=True)
    vlog("HTTP POST /order.place", p)
    if p["type"] == "limit" and not p.get("price"):
        raise HTTPException(status_code=400, detail="price is required for limit orders")
    entry, client = await user_registry.require_user(request)
    resp = await client.request("order.place", p)
    out = resp.get("payload", {})
    vlog("HTTP RESP /order.place", out)
    return JSONResponse(out)

@app.post("/order.cancel")
async def order_cancel(request: Request, body: OrderCancelBody = Body(...)) -> JSONResponse:
    p = body.dict(exclude_none=True)
    vlog("HTTP POST /order.cancel", p)
    if not p:
        raise HTTPException(status_code=400, detail="order_id or client_order_id required")
    entry, client = await user_registry.require_user(request)
    resp = await client.request("order.cancel", p)
    # order.cancel returns an unicast event; we still return the raw response
    out = resp.get("payload", {})
    vlog("HTTP RESP /order.cancel", out)
    return JSONResponse(out)

@app.get("/orders")
async def order_list(request: Request) -> JSONResponse:
    vlog("HTTP GET /orders")
    _entry, client = await user_registry.require_user(request)
    resp = await client.request("order.list", {})
    out = resp.get("payload", {})
    vlog("HTTP RESP /orders", out)
    return JSONResponse(out)

@app.get("/order.history")
async def order_history(request: Request, order_id: Optional[str] = None, client_order_id: Optional[str] = None) -> JSONResponse:
    if not order_id and not client_order_id:
        raise HTTPException(status_code=400, detail="order_id or client_order_id required")
    args = {"order_id": order_id, "client_order_id": client_order_id}
    vlog("HTTP GET /order.history", args)
    _entry, client = await user_registry.require_user(request)
    resp = await client.request("order.history", args)
    out = resp.get("payload", {})
    vlog("HTTP RESP /order.history", out)
    return JSONResponse(out)

@app.get("/portfolio")
async def portfolio_get(request: Request) -> JSONResponse:
    vlog("HTTP GET /portfolio")
    _entry, client = await user_registry.require_user(request)
    resp = await client.request("portfolio.get", {})
    out = resp.get("payload", {})
    vlog("HTTP RESP /portfolio", out)
    return JSONResponse(out)

@app.get("/candles")
async def candles_get(request: Request, sym: str, interval_ms: int, since_ns: Optional[int] = None, until_ns: Optional[int] = None, limit: int = 60, last_full_candle_seq: Optional[int] = None) -> JSONResponse:
    q = CandlesQuery(sym=sym, interval_ms=interval_ms, since_ns=since_ns, until_ns=until_ns, limit=limit, last_full_candle_seq=last_full_candle_seq)
    args = q.dict(exclude_none=True)
    vlog("HTTP GET /candles", args)
    _entry, client = await user_registry.require_user(request)
    resp = await client.request("candles.get", args)
    out = resp.get("payload", {})
    vlog("HTTP RESP /candles", out)
    return JSONResponse(out)


# ---------------------------------- WebSockets ---------------------------------------

@app.websocket("/ws/md")
async def ws_md(ws: WebSocket, symbols: Optional[str] = Query(default=None, description="Comma-separated list of symbols to filter")):
    await ws.accept()
    syms: Optional[Set[str]] = set(s.strip() for s in symbols.split(",") if s.strip()) if symbols else None
    client = await md.register(ws, syms)
    try:
        while True:
            # We don't expect incoming messages; keep-alive pings if desired
            await ws.receive_text()
    except WebSocketDisconnect:
        await md.unregister(client)
    except Exception:
        await md.unregister(client)
        try:
            await ws.close()
        except Exception:
            pass

@app.websocket("/ws/unicast")
async def ws_unicast(ws: WebSocket, user: Optional[str] = Query(default=None, description="User id from auth.login payload"), session: Optional[str] = Query(default=None, description="Deprecated: session id")):
    await ws.accept()
    keys: List[str] = []
    if user:
        keys.append(user)
    if session:
        keys.append(session)
    if not keys:
        await ws.close()
        return
    for k in keys:
        await unicast_hub.add(k, ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        for k in keys:
            await unicast_hub.remove(k, ws)
    except Exception:
        for k in keys:
            await unicast_hub.remove(k, ws)
        try:
            await ws.close()
        except Exception:
            pass


# ------------------------------------ Admin APIs --------------------------------------

def _require_admin(user_id: str) -> None:
    if not admins.is_admin(user_id):
        raise HTTPException(status_code=403, detail="ADMIN_REQUIRED")


def _require_passkey_enabled() -> None:
    if not settings.admin_passkey:
        raise HTTPException(status_code=404, detail="PASSKEY_UNAVAILABLE")


@app.post("/admin/passkey.challenge")
async def admin_passkey_challenge(request: Request) -> JSONResponse:
    if not settings.enable_auth:
        raise HTTPException(status_code=403, detail="AUTH_DISABLED")
    _require_passkey_enabled()
    await user_registry.require_user(request)
    cid, nonce = await passkey_challenges.create()
    return JSONResponse({"challenge_id": cid, "nonce": nonce})


@app.post("/admin/passkey.verify")
async def admin_passkey_verify(request: Request, body: PasskeyVerifyBody = Body(...)) -> JSONResponse:
    if not settings.enable_auth:
        raise HTTPException(status_code=403, detail="AUTH_DISABLED")
    _require_passkey_enabled()
    entry, _client = await user_registry.require_user(request)
    nonce = await passkey_challenges.consume(body.challenge_id)
    if not nonce:
        raise HTTPException(status_code=400, detail="challenge_invalid")
    expected = _passkey_expected_proof(settings.admin_passkey, nonce)
    if not expected or not hmac.compare_digest(expected, body.proof):
        raise HTTPException(status_code=403, detail="passkey_invalid")
    added = admins.add(entry.user)
    return JSONResponse({"status": "ok", "user": entry.user, "is_admin": True, "already_admin": not added})


@app.post("/admin/cash.add")
async def admin_cash_add(request: Request, body: AdminCashAddBody = Body(...)) -> JSONResponse:
    vlog("HTTP POST /admin/cash.add", body.dict())
    if not settings.enable_auth:
        raise HTTPException(status_code=403, detail="AUTH_DISABLED")
    entry, client = await user_registry.require_user(request)
    _require_admin(entry.user)
    payload = body.dict()
    resp = await client.request("admin.cash.add", payload, as_ctx="admin")
    out = resp.get("payload", {})
    vlog("HTTP RESP /admin/cash.add", out)
    return JSONResponse(out)


@app.post("/admin/portfolio.add")
async def admin_portfolio_add(request: Request, body: AdminPortfolioAddBody = Body(...)) -> JSONResponse:
    vlog("HTTP POST /admin/portfolio.add", body.dict())
    if not settings.enable_auth:
        raise HTTPException(status_code=403, detail="AUTH_DISABLED")
    entry, client = await user_registry.require_user(request)
    _require_admin(entry.user)
    payload = body.dict()
    resp = await client.request("portfolio.add", payload, as_ctx="admin")
    out = resp.get("payload", {})
    vlog("HTTP RESP /admin/portfolio.add", out)
    return JSONResponse(out)


@app.post("/admin/symbols.add")
async def admin_symbols_add(request: Request, body: Dict[str, Any] = Body(...)) -> JSONResponse:
    vlog("HTTP POST /admin/symbols.add", body)
    if not settings.enable_auth:
        raise HTTPException(status_code=403, detail="AUTH_DISABLED")
    entry, client = await user_registry.require_user(request)
    _require_admin(entry.user)
    resp = await client.request("admin.symbols.add", body, as_ctx="admin")
    out = resp.get("payload", {})
    vlog("HTTP RESP /admin/symbols.add", out)
    return JSONResponse(out)


@app.post("/admin/symbols.remove")
async def admin_symbols_remove(request: Request, body: Dict[str, Any] = Body(...)) -> JSONResponse:
    vlog("HTTP POST /admin/symbols.remove", body)
    if not settings.enable_auth:
        raise HTTPException(status_code=403, detail="AUTH_DISABLED")
    entry, client = await user_registry.require_user(request)
    _require_admin(entry.user)
    resp = await client.request("admin.symbols.remove", body, as_ctx="admin")
    out = resp.get("payload", {})
    vlog("HTTP RESP /admin/symbols.remove", out)
    return JSONResponse(out)


@app.post("/admin/symbols.update")
async def admin_symbols_update(request: Request, body: Dict[str, Any] = Body(...)) -> JSONResponse:
    vlog("HTTP POST /admin/symbols.update", body)
    if not settings.enable_auth:
        raise HTTPException(status_code=403, detail="AUTH_DISABLED")
    entry, client = await user_registry.require_user(request)
    _require_admin(entry.user)
    resp = await client.request("admin.symbols.update", body, as_ctx="admin")
    out = resp.get("payload", {})
    vlog("HTTP RESP /admin/symbols.update", out)
    return JSONResponse(out)


# --------------------------------- Error handling ------------------------------------

@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


# ------------------------------------ Main -------------------------------------------

if __name__ == "__main__":
    import uvicorn
    import argparse

    parser = argparse.ArgumentParser(description="Market Bridge Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host")
    parser.add_argument("--port", type=int, default=8080, help="Bind port")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload")
    parser.add_argument("--verbose", action="store_true", help="Log requests and responses")
    args = parser.parse_args()

    if args.verbose:
        VERBOSE = True  # type: ignore
        vlog("Verbose logging enabled")

    uvicorn.run("market_bridge_server:app", host=args.host, port=args.port, reload=args.reload)

cmd = CmdClient(CMD_SOCK)
md = MdHub(MD_SOCK)
unicast_hub = UnicastHub()
