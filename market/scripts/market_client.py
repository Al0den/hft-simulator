#!/usr/bin/env python3
import json
import socket
import threading
import uuid
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

def rfc3339_ms(ts: Optional[float] = None) -> str:
    dt = datetime.now(timezone.utc) if ts is None else datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime('%Y-%m-%dT%H:%M:%S.') + f"{int(dt.microsecond/1000):03d}Z"

def gen_id() -> str:
    return str(uuid.uuid4())

class _LineSocket:
    def __init__(self, path: str, timeout: float = 2.0):
        self.path = path
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self._buf = bytearray()
        self._lock = threading.Lock()

    def send_line(self, line: str) -> None:
        if not line.endswith('\n'):
            line += '\n'
        data = line.encode('utf-8')
        with self._lock:
            self.sock.sendall(data)

    def recv_line_blocking(self) -> Optional[str]:
        while True:
            nl = self._buf.find(b'\n')
            if nl != -1:
                line = self._buf[:nl]
                del self._buf[:nl + 1]
                return line.decode('utf-8', errors='replace')
            data = self.sock.recv(4096)
            if not data:
                return None
            self._buf.extend(data)

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


class _Waiter:
    def __init__(self):
        self.evt = threading.Event()
        self.msg: Optional[Dict[str, Any]] = None

    def set(self, msg: Dict[str, Any]):
        self.msg = msg
        self.evt.set()

    def wait(self, timeout: Optional[float]) -> Optional[Dict[str, Any]]:
        ok = self.evt.wait(timeout)
        return self.msg if ok else None


class Market:
    """Minimal client for the market IPC.

    - Connects to CMD and MD UDS sockets.
    - Sends request envelopes and waits for responses.
    - Receives broadcasts/unicast events and exposes callbacks.
    - Helper methods for common ops: login, symbols, book, order place/cancel/list.
    """

    def __init__(self, cmd_path: str = "/tmp/hft_cmd.sock", md_path: str = "/tmp/hft_md.sock"):
        self.cmd_path = cmd_path
        self.md_path = md_path
        self.cmd: Optional[_LineSocket] = None
        self.md: Optional[_LineSocket] = None
        self._cmd_thread: Optional[threading.Thread] = None
        self._md_thread: Optional[threading.Thread] = None
        self._running = False
        self._waiters: Dict[str, _Waiter] = {}
        self._waiters_lock = threading.Lock()
        self._state_lock = threading.RLock()

        # Local state
        # books[sym] = { 'snapshot_id': str, 'seq': int, 'bids': {price:str->qty:int}, 'asks': {...} }
        self.books: Dict[str, Dict[str, Any]] = {}
        # orders[order_id] = { 'order_id': str, 'sym': str, 'side': 'buy'|'sell', 'type': 'limit'|'market',
        #                      'price': str, 'qty': int, 'filled_qty': int, 'remain_qty': int, 'status': str,
        #                      'client_order_id': Optional[str] }
        self.orders: Dict[str, Dict[str, Any]] = {}

        # Callbacks (set by user)
        self.on_trade: Optional[Callable[[Dict[str, Any]], None]] = None
        self.on_trade_print: Optional[Callable[[Dict[str, Any]], None]] = None
        self.on_book_delta: Optional[Callable[[Dict[str, Any]], None]] = None
        self.on_symbols_update: Optional[Callable[[Dict[str, Any]], None]] = None
        self.on_order_update: Optional[Callable[[Dict[str, Any]], None]] = None

    # --- Lifecycle ---
    def connect(self, timeout: float = 2.0) -> None:
        self.cmd = _LineSocket(self.cmd_path, timeout=timeout)
        try:
            self.md = _LineSocket(self.md_path, timeout=timeout)
        except Exception:
            self.md = None
        self._running = True
        self._cmd_thread = threading.Thread(target=self._run_cmd_reader, name="cmd-reader", daemon=True)
        self._cmd_thread.start()
        if self.md is not None:
            self._md_thread = threading.Thread(target=self._run_md_reader, name="md-reader", daemon=True)
            self._md_thread.start()

    def close(self) -> None:
        self._running = False
        if self.cmd:
            self.cmd.close()
        if self.md:
            self.md.close()

    # --- Internal readers ---
    def _run_cmd_reader(self):
        assert self.cmd is not None
        while self._running:
            line = self.cmd.recv_line_blocking()
            if line is None:
                break
            self._handle_incoming(line, is_md=False)

    def _run_md_reader(self):
        assert self.md is not None
        while self._running:
            line = self.md.recv_line_blocking()
            if line is None:
                break
            self._handle_incoming(line, is_md=True)

    def _handle_incoming(self, line: str, is_md: bool):
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            return
        mtype = msg.get("type")
        if mtype == "response":
            corr = msg.get("corr_id")
            if corr:
                with self._waiters_lock:
                    w = self._waiters.pop(corr, None)
                if w:
                    w.set(msg)
            # Also process certain responses to seed state
            op = msg.get("op")
            if op == "book.get":
                payload = msg.get("payload", {})
                sym = payload.get("sym")
                if sym:
                    self._apply_book_snapshot(sym, payload)
            elif op == "order.place":
                # Ack contains order_id; ensure we have an order entry
                pl = msg.get("payload", {})
                oid = pl.get("order_id")
                if oid and oid not in self.orders:
                    # We cannot infer full details from ack alone; leave a stub
                    with self._state_lock:
                        self.orders[str(oid)] = {"order_id": str(oid), "status": "accepted"}
            return
        if mtype == "event":
            op = msg.get("op")
            payload = msg.get("payload", {})
            if op == "trade":
                if self.on_trade:
                    self.on_trade(payload)
            elif op == "trade.print":
                if self.on_trade_print:
                    self.on_trade_print(payload)
            elif op == "book.delta":
                self._apply_book_delta(payload)
                if self.on_book_delta:
                    self.on_book_delta(payload)
            elif op == "symbols.dir.update":
                if self.on_symbols_update:
                    self.on_symbols_update(payload)
            elif op == "order.update":
                self._apply_order_update(payload)
                if self.on_order_update:
                    self.on_order_update(payload)

    # --- Requests ---
    def _send_request(self, op: str, payload: Optional[Dict[str, Any]] = None, as_role: Optional[str] = None, timeout: float = 2.5) -> Dict[str, Any]:
        if self.cmd is None:
            raise RuntimeError("Not connected")
        mid = gen_id()
        req = {
            "ver": "1.0",
            "type": "request",
            "msg_id": mid,
            "ts": rfc3339_ms(),
            "op": op,
            "payload": payload or {},
        }
        if as_role:
            req["as"] = as_role
        w = _Waiter()
        with self._waiters_lock:
            self._waiters[mid] = w
        self.cmd.send_line(json.dumps(req, separators=(',', ':')))
        resp = w.wait(timeout)
        if resp is None:
            raise TimeoutError(f"Timeout waiting for response to {op}")
        # If server encodes errors inside payload.status == 'error'
        pl = resp.get('payload', {})
        if isinstance(pl, dict) and pl.get('status') == 'error':
            # return full response, caller may inspect error
            return resp
        return resp

    # --- State updaters ---
    def _apply_book_snapshot(self, sym: str, snap: Dict[str, Any]) -> None:
        bids = {str(px): int(qty) for (px, qty) in snap.get("bids", [])}
        asks = {str(px): int(qty) for (px, qty) in snap.get("asks", [])}
        with self._state_lock:
            self.books[sym] = {
                "snapshot_id": snap.get("snapshot_id"),
                "seq": int(snap.get("seq", 0)),
                "bids": bids,
                "asks": asks,
            }

    def _refresh_book(self, sym: str) -> None:
        try:
            resp = self.book_get(sym)
            payload = resp.get("payload", {})
            if payload.get("sym") == sym:
                self._apply_book_snapshot(sym, payload)
        except Exception:
            pass

    def _apply_book_delta(self, d: Dict[str, Any]) -> None:
        sym = d.get("sym")
        if not sym:
            return
        with self._state_lock:
            st = self.books.get(sym)
        if st is None or st.get("snapshot_id") != d.get("snapshot_id"):
            self._refresh_book(sym)
            return
        prev_seq = int(d.get("prev_seq", 0))
        cur_seq = int(d.get("seq", 0))
        last_seq = int(st.get("seq", 0))
        if prev_seq != last_seq:
            # Missed an update; resync
            self._refresh_book(sym)
            return
        # Apply deltas
        bids = dict(st["bids"])  # shallow copy
        asks = dict(st["asks"])  # shallow copy
        for px, qty in d.get("bids_upsert", []):
            bids[str(px)] = int(qty)
        for px, qty in d.get("asks_upsert", []):
            asks[str(px)] = int(qty)
        for px in d.get("bids_remove", []):
            bids.pop(str(px), None)
        for px in d.get("asks_remove", []):
            asks.pop(str(px), None)
        with self._state_lock:
            st["bids"] = bids
            st["asks"] = asks
            st["seq"] = cur_seq

    def _apply_order_update(self, u: Dict[str, Any]) -> None:
        oid = str(u.get("order_id", ""))
        if not oid:
            return
        with self._state_lock:
            o = self.orders.get(oid)
            if o is None:
                o = {"order_id": oid}
                self.orders[oid] = o
            # Merge known fields
            for k in ("sym", "status", "price", "side", "type", "client_order_id"):
                if k in u and u[k] is not None:
                    o[k] = u[k]
            if "qty" in u and u["qty"] is not None:
                try:
                    o["qty"] = int(u["qty"])
                except Exception:
                    pass
            for k in ("filled_qty", "remain_qty"):
                if k in u and u[k] is not None:
                    try:
                        o[k] = int(u[k])
                    except Exception:
                        pass

    # --- High-level API ---
    def login(self, api_key: str = "TEST", nonce: str = "1", sig: str = "NONE") -> Dict[str, Any]:
        return self._send_request("auth.login", {"api_key": api_key, "nonce": nonce, "sig": sig})

    def heartbeat(self) -> Dict[str, Any]:
        return self._send_request("auth.heartbeat", {})

    def subscribe(self) -> Dict[str, Any]:
        return self._send_request("subs.add", {"channels": ["trades", "book", "symbols"]})

    def symbols_list(self) -> Dict[str, Any]:
        return self._send_request("symbols.list", {})

    def book_get(self, sym: str, depth: int = 10, side: str = "both") -> Dict[str, Any]:
        return self._send_request("book.get", {"sym": sym, "depth": depth, "side": side})

    def order_place(self, sym: str, side: str, type_: str, price: str, qty: int, tif: str = "GTC", client_order_id: Optional[str] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "sym": sym,
            "side": side,
            "type": type_,
            "price": price,
            "qty": qty,
            "tif": tif,
        }
        if client_order_id:
            payload["client_order_id"] = client_order_id
        resp = self._send_request("order.place", payload)
        # Seed local order state with our intent
        try:
            oid = str(resp.get("payload", {}).get("order_id"))
            if oid:
                with self._state_lock:
                    self.orders[oid] = {
                        "order_id": oid,
                        "sym": sym,
                        "side": side,
                        "type": type_,
                        "price": price,
                        "qty": int(qty),
                        "filled_qty": 0,
                        "remain_qty": int(qty),
                        "status": "working",
                        "client_order_id": client_order_id,
                    }
        except Exception:
            pass
        return resp

    def order_cancel(self, order_id: Optional[str] = None, client_order_id: Optional[str] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {}
        if order_id:
            payload["order_id"] = order_id
        if client_order_id:
            payload["client_order_id"] = client_order_id
        return self._send_request("order.cancel", payload)

    def order_list(self) -> Dict[str, Any]:
        resp = self._send_request("order.list", {})
        # Reconcile local cache with authoritative list
        try:
            arr = resp.get("payload", {}).get("orders", [])
            with self._state_lock:
                for o in arr:
                    oid = str(o.get("order_id"))
                    if not oid:
                        continue
                    cur = self.orders.get(oid, {"order_id": oid})
                    cur.update(o)
                    # Ensure ints
                    for k in ("qty", "filled_qty", "remain_qty"):
                        if k in cur and cur[k] is not None:
                            try:
                                cur[k] = int(cur[k])
                            except Exception:
                                pass
                    self.orders[oid] = cur
        except Exception:
            pass
        return resp

    # --- Read helpers ---
    def get_book(self, sym: str) -> Dict[str, Any]:
        with self._state_lock:
            st = self.books.get(sym)
            if not st:
                return {"bids": [], "asks": [], "seq": 0}
            # Convert to sorted lists for presentation
            bids = sorted(((p, q) for p, q in st["bids"].items()), key=lambda x: (-float(x[0]),))
            asks = sorted(((p, q) for p, q in st["asks"].items()), key=lambda x: (float(x[0]),))
            return {"sym": sym, "seq": st["seq"], "bids": bids, "asks": asks}

    def get_orders(self) -> Dict[str, Dict[str, Any]]:
        with self._state_lock:
            return {k: dict(v) for k, v in self.orders.items()}

    # --- Convenience ---
    def start_default(self) -> None:
        """Connect and perform a minimal setup: login and subscribe."""
        self.connect()
        self.login()
        try:
            self.subscribe()
        except Exception:
            pass


# Small demo
if __name__ == "__main__":
    m = Market()
    m.on_trade_print = lambda p: print("[TRADE_PRINT]", p)
    m.on_book_delta = lambda p: print("[BOOK_DELTA]", p)
    m.on_order_update = lambda p: print("[ORDER_UPDATE]", p)
    m.start_default()
    # List symbols
    sl = m.symbols_list()
    print("symbols.list:", sl)
    # Choose default symbol if present
    syms = [s.get('sym') for s in sl.get('payload', {}).get('symbols', [])]
    sym = syms[0] if syms else 'AAPL'
    # Place a tiny order
    ack = m.order_place(sym=sym, side="buy", type_="limit", price="100", qty=1, tif="IOC")
    print("order.place ack:", ack)
    # Book snapshot
    snap = m.book_get(sym, depth=5)
    print("book.get:", snap)
    # Orders
    ol = m.order_list()
    print("order.list:", ol)
    # Keep alive a bit to receive events
    time.sleep(1.0)
    m.close()
