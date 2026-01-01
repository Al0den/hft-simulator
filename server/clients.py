import asyncio
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Set

PROTOCOL_VERSION = "1.0"


def _rfc3339_ms() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(now.microsecond / 1000):03d}Z"


class CmdClient:
    """Lightweight client for the Market CMD Unix socket.

    The client keeps a persistent connection, correlates responses by ``msg_id``,
    and dispatches unicast events (trade/order updates) to registered handlers.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self._write_lock = asyncio.Lock()
        self._pending: Dict[str, asyncio.Future] = {}
        self._unicast_handlers: Set[Callable[[Dict[str, Any]], None]] = set()
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._connect_task: Optional[asyncio.Task] = None
        self._rx_task: Optional[asyncio.Task] = None
        self._connected = asyncio.Event()
        self._stopped = asyncio.Event()

    async def start(self) -> None:
        if not self._connect_task or self._connect_task.done():
            self._connect_task = asyncio.create_task(self._connection_loop())
        await self._connected.wait()

    async def close(self) -> None:
        self._stopped.set()
        if self._writer:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
        if self._connect_task:
            await asyncio.wait([self._connect_task], timeout=0.1)

    async def _connection_loop(self) -> None:
        while not self._stopped.is_set():
            try:
                self._reader, self._writer = await asyncio.open_unix_connection(self.path)
                self._connected.set()
                self._rx_task = asyncio.create_task(self._reader_loop())
                await self._rx_task
            except Exception:
                await asyncio.sleep(0.25)
            finally:
                self._connected.clear()

    async def _reader_loop(self) -> None:
        assert self._reader is not None
        while not self._stopped.is_set():
            line = await self._reader.readline()
            if not line:
                break
            try:
                msg = json.loads(line.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(msg, dict):
                continue
            msg_type = msg.get("type")
            if msg_type == "response":
                corr_id = msg.get("corr_id")
                fut = self._pending.pop(corr_id, None)
                if fut and not fut.done():
                    fut.set_result(msg)
            elif msg_type == "event" and msg.get("route") == "unicast":
                for handler in list(self._unicast_handlers):
                    try:
                        handler(msg)
                    except Exception:
                        pass
        self._fail_pending()

    def _fail_pending(self) -> None:
        for corr_id, fut in list(self._pending.items()):
            if fut.done():
                continue
            fut.set_exception(RuntimeError("CMD socket disconnected"))
            self._pending.pop(corr_id, None)

    def add_unicast_handler(self, handler: Callable[[Dict[str, Any]], None]) -> Callable[[], None]:
        self._unicast_handlers.add(handler)

        def remove() -> None:
            try:
                self._unicast_handlers.remove(handler)
            except KeyError:
                pass

        return remove

    async def request(self, op: str, payload: Optional[Dict[str, Any]] = None, *, timeout: float = 5.0) -> Dict[str, Any]:
        await self._connected.wait()
        if self._writer is None:
            raise RuntimeError("CMD socket not connected")
        msg_id = uuid.uuid4().hex
        req = {
            "type": "request",
            "ver": PROTOCOL_VERSION,
            "msg_id": msg_id,
            "ts": _rfc3339_ms(),
            "op": op,
            "payload": payload or {},
        }
        data = (json.dumps(req, separators=(",", ":")) + "\n").encode("utf-8")
        fut: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending[msg_id] = fut
        async with self._write_lock:
            self._writer.write(data)
            await self._writer.drain()
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(msg_id, None)


@dataclass
class MdSubscriber:
    ws: Any
    symbols: Optional[Set[str]] = None
    active: bool = field(default=True)


class MdHub:
    """Fan out broadcast MD events from the Market MD socket to websockets."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._connect_task: Optional[asyncio.Task] = None
        self._rx_task: Optional[asyncio.Task] = None
        self._connected = asyncio.Event()
        self._subscribers: Set[MdSubscriber] = set()
        self._lock = asyncio.Lock()
        self._stopped = asyncio.Event()

    async def start(self) -> None:
        if not self._connect_task or self._connect_task.done():
            self._connect_task = asyncio.create_task(self._connection_loop())
        await self._connected.wait()

    async def close(self) -> None:
        self._stopped.set()
        if self._writer:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
        if self._connect_task:
            await asyncio.wait([self._connect_task], timeout=0.1)

    async def _connection_loop(self) -> None:
        while not self._stopped.is_set():
            try:
                self._reader, self._writer = await asyncio.open_unix_connection(self.path)
                self._connected.set()
                self._rx_task = asyncio.create_task(self._reader_loop())
                await self._rx_task
            except Exception:
                await asyncio.sleep(0.25)
            finally:
                self._connected.clear()

    async def _reader_loop(self) -> None:
        assert self._reader is not None
        while not self._stopped.is_set():
            line = await self._reader.readline()
            if not line:
                break
            try:
                msg = json.loads(line.decode("utf-8"))
            except Exception:
                continue
            await self._fanout(msg)

    async def add(self, ws: Any, symbols: Optional[Set[str]]) -> MdSubscriber:
        sub = MdSubscriber(ws=ws, symbols=symbols)
        async with self._lock:
            self._subscribers.add(sub)
        return sub

    async def remove(self, sub: MdSubscriber) -> None:
        sub.active = False
        async with self._lock:
            self._subscribers.discard(sub)

    async def _fanout(self, msg: Dict[str, Any]) -> None:
        payload = msg.get("payload") or {}
        sym = payload.get("sym") or payload.get("symbol")
        async with self._lock:
            targets = list(self._subscribers)
        for sub in targets:
            if not sub.active:
                continue
            if sub.symbols and sym and sym not in sub.symbols:
                continue
            try:
                await sub.ws.send_json(msg)
            except Exception:
                sub.active = False
