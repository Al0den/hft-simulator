#!/usr/bin/env python3
import json
import socket
import select
import threading
import time
import uuid
import tkinter as tk
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText
from datetime import datetime, timezone
from queue import Queue, Empty


def rfc3339_ms(ts=None):
    dt = datetime.now(timezone.utc) if ts is None else datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime('%Y-%m-%dT%H:%M:%S.') + f"{int(dt.microsecond/1000):03d}Z"


def gen_id():
    return str(uuid.uuid4())


class UdsLineClient:
    def __init__(self, path, timeout=2.0):
        self.path = path
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self.buf = bytearray()
        self.lock = threading.Lock()

    def send_line(self, line: str):
        if not line.endswith('\n'):
            line += '\n'
        with self.lock:
            self.sock.sendall(line.encode('utf-8'))

    def recv_line(self, timeout=None):
        if timeout is not None:
            self.sock.settimeout(timeout)
        while True:
            nl = self.buf.find(b'\n')
            if nl != -1:
                line = self.buf[:nl]
                del self.buf[:nl+1]
                return line.decode('utf-8')
            data = self.sock.recv(4096)
            if not data:
                return None
            self.buf.extend(data)

    def poll_line(self, timeout=0.0):
        r, _, _ = select.select([self.sock], [], [], timeout)
        if not r:
            return None
        return self.recv_line(timeout=0.0)

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


class MarketClient:
    def __init__(self):
        self.cmd = None
        self.md = None
        self.user = None
        self.session = None
        self.recv_q = Queue()
        self.stop_event = threading.Event()
        self.cmd_reader_th = None
        self.md_reader_th = None
        self.heartbeat_th = None
        self.heartbeat_sec = 5.0

    def connect(self, cmd_path, md_path, timeout=2.0):
        self.cmd = UdsLineClient(cmd_path, timeout=timeout)
        try:
            self.md = UdsLineClient(md_path, timeout=0.2)
        except Exception as e:
            self.md = None
            self.recv_q.put(("[SYS]", {"op": "notice", "payload": {"text": f"MD socket unavailable: {e}"}}))
        self._start_threads()

    def _start_threads(self):
        self.stop_event.clear()
        self.cmd_reader_th = threading.Thread(target=self._reader_thread, daemon=True)
        self.cmd_reader_th.start()
        self.md_reader_th = threading.Thread(target=self._md_reader_thread, daemon=True)
        self.md_reader_th.start()
        self.heartbeat_th = threading.Thread(target=self._heartbeat_thread, daemon=True)
        self.heartbeat_th.start()

    def close(self):
        self.stop_event.set()
        if self.cmd:
            self.cmd.close()
        if self.md:
            self.md.close()

    def _reader_thread(self):
        while not self.stop_event.is_set():
            try:
                line = self.cmd.recv_line(timeout=0.5)
            except socket.timeout:
                continue
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self.recv_q.put(("[CMD_RAW]", line))
                continue
            self.recv_q.put(("[CMD]", msg))

    def _md_reader_thread(self):
        if not self.md:
            return
        while not self.stop_event.is_set():
            try:
                line = self.md.poll_line(timeout=0.5)
            except socket.timeout:
                continue
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self.recv_q.put(("[MD_RAW]", line))
                continue
            self.recv_q.put(("[MD]", msg))

    def _heartbeat_thread(self):
        while not self.stop_event.is_set():
            time.sleep(self.heartbeat_sec)
            try:
                self.send_request("auth.heartbeat", {}, expect_op="auth.pong", timeout=2.0)
            except Exception:
                self.recv_q.put(("[SYS]", {"op": "warn", "payload": {"text": "Heartbeat failed"}}))

    def send_request(self, op, payload=None, as_role=None, timeout=3.0, expect_op=None):
        payload = payload or {}
        if self.cmd is None:
            raise RuntimeError("Not connected to CMD socket. Use 'Connect & Login' first.")
        mid = gen_id()
        req = {
            "ver": "1.0",
            "type": "request",
            "msg_id": mid,
            "ts": rfc3339_ms(),
            "op": op,
            "payload": payload
        }
        if as_role:
            req["as"] = as_role
        self.cmd.send_line(json.dumps(req, separators=(',', ':')))
        wanted_op = expect_op or op
        end = time.time() + timeout
        buf = []
        while time.time() < end:
            try:
                tag, msg = self.recv_q.get(timeout=0.5)
            except Empty:
                continue
            if isinstance(msg, dict) and msg.get("type") == "response" and msg.get("op") == wanted_op and msg.get("corr_id") == mid:
                if msg.get("payload", {}).get("status") == "error":
                    err = msg["payload"]["error"]
                    raise RuntimeError(f"{op} error: {err.get('name')} {err.get('message')}")
                for it in buf:
                    self.recv_q.put(it)
                return msg
            else:
                buf.append((tag, msg))
        for it in buf:
            self.recv_q.put(it)
        raise TimeoutError(f"Timeout waiting for response to {op}")

    def login(self, api_key="TEST", nonce="1", sig="NONE"):
        rsp = self.send_request("auth.login", {"api_key": api_key, "nonce": nonce, "sig": sig})
        pl = rsp.get("payload", {})
        self.user = pl.get("user")
        self.session = pl.get("session")
        return self.user, self.session


class TradingGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("HFT Simulator - Trading Interface")
        self.geometry("1100x720")
        self.client = MarketClient()
        self.after_id = None
        self.selected_symbol = tk.StringVar(value="AAPL")
        # order_id -> {sym, side, type, price, qty}
        self.order_meta = {}
        self._build_ui()
        self._pump_incoming()
        # Try auto-connect to defaults on startup
        self.after(100, self._auto_connect)

    def _auto_connect(self):
        try:
            self.on_connect_login()
        except Exception as e:
            # Non-fatal: user can click the button later
            self.append_log("System", f"Auto-connect failed: {e}")

    def _build_ui(self):
        # Connection & Login
        conn = ttk.LabelFrame(self, text="Connection")
        conn.pack(fill="x", padx=8, pady=6)
        ttk.Label(conn, text="CMD UDS:").grid(row=0, column=0, sticky="w")
        self.cmd_entry = ttk.Entry(conn, width=40)
        self.cmd_entry.insert(0, "/tmp/hft_cmd.sock")
        self.cmd_entry.grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(conn, text="MD UDS:").grid(row=0, column=2, sticky="w")
        self.md_entry = ttk.Entry(conn, width=40)
        self.md_entry.insert(0, "/tmp/hft_md.sock")
        self.md_entry.grid(row=0, column=3, sticky="w", padx=4)
        self.btn_connect = ttk.Button(conn, text="Connect & Login", command=self.on_connect_login)
        self.btn_connect.grid(row=0, column=4, padx=6)
        self.user_label = ttk.Label(conn, text="User: -")
        self.user_label.grid(row=0, column=5, padx=8)
        conn.grid_columnconfigure(5, weight=1)

        # Split main area
        main = ttk.Frame(self)
        main.pack(fill="both", expand=True, padx=8, pady=4)

        left = ttk.Frame(main)
        left.pack(side="left", fill="y", padx=(0, 8))
        center = ttk.Frame(main)
        center.pack(side="left", fill="y", expand=False)
        right = ttk.Frame(main)
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))

        # Symbols panel
        symf = ttk.LabelFrame(left, text="Symbols")
        symf.pack(fill="y", padx=2, pady=2)
        self.symlist = tk.Listbox(symf, height=14)
        self.symlist.pack(fill="both", padx=4, pady=4)
        self.symlist.bind("<<ListboxSelect>>", self.on_symbol_select)
        ttk.Button(symf, text="Refresh", command=self.refresh_symbols).pack(pady=(0, 6))

        # Admin panel
        admin = ttk.LabelFrame(left, text="Admin")
        admin.pack(fill="y", padx=2, pady=2)
        self.add_sym = ttk.Entry(admin, width=12)
        self.add_sym.insert(0, "MSFT")
        self.add_tick = ttk.Entry(admin, width=8)
        self.add_tick.insert(0, "0.01")
        self.add_min = ttk.Entry(admin, width=6)
        self.add_min.insert(0, "1")
        self.add_lot = ttk.Entry(admin, width=6)
        self.add_lot.insert(0, "1")
        self.add_status = ttk.Combobox(admin, values=["open", "halted"], width=7)
        self.add_status.set("open")
        for i, (lbl, w) in enumerate([("Sym", self.add_sym), ("Tick", self.add_tick), ("Min", self.add_min), ("Lot", self.add_lot), ("Status", self.add_status)]):
            ttk.Label(admin, text=lbl).grid(row=i, column=0, sticky="w")
            w.grid(row=i, column=1, sticky="w", pady=1)
        ttk.Button(admin, text="Add/Upsert", command=self.admin_add).grid(row=5, column=0, columnspan=2, pady=4)
        self.rm_sym = ttk.Entry(admin, width=12)
        self.rm_sym.insert(0, "MSFT")
        ttk.Label(admin, text="Remove Sym").grid(row=6, column=0, sticky="w")
        self.rm_sym.grid(row=6, column=1, sticky="w")
        ttk.Button(admin, text="Remove", command=self.admin_remove).grid(row=7, column=0, columnspan=2, pady=4)

        # Book & Order Entry
        bookf = ttk.LabelFrame(center, text="Order Book")
        bookf.pack(fill="both", expand=True, padx=2, pady=2)
        topbar = ttk.Frame(bookf)
        topbar.pack(fill="x")
        self.book_title = ttk.Label(topbar, text="SYM: -   seq: -   snap: -")
        self.book_title.pack(side="left")
        ttk.Button(topbar, text="Get Book", command=self.refresh_book).pack(side="right")
        body = ttk.Frame(bookf)
        body.pack(fill="both", expand=True)
        # Order book trees with compact columns so UI fits on screen
        self.bids = ttk.Treeview(body, columns=("price", "qty"), show="headings", height=12)
        self.bids.heading("price", text="Bid Price")
        self.bids.heading("qty", text="Qty")
        # Keep columns compact and avoid stretching to fill extra space
        self.bids.column("price", width=80, minwidth=60, anchor="e", stretch=False)
        self.bids.column("qty", width=60, minwidth=50, anchor="e", stretch=False)
        self.asks = ttk.Treeview(body, columns=("price", "qty"), show="headings", height=12)
        self.asks.heading("price", text="Ask Price")
        self.asks.heading("qty", text="Qty")
        self.asks.column("price", width=80, minwidth=60, anchor="e", stretch=False)
        self.asks.column("qty", width=60, minwidth=50, anchor="e", stretch=False)
        # Highlight tags
        self.bids.tag_configure("inc", background="#e8ffe8")
        self.bids.tag_configure("dec", background="#ffecec")
        self.asks.tag_configure("inc", background="#e8ffe8")
        self.asks.tag_configure("dec", background="#ffecec")
        self.bids.pack(side="left", fill="y", padx=(0, 4))
        self.asks.pack(side="left", fill="y", padx=(4, 0))

        entry = ttk.LabelFrame(center, text="Order Entry")
        entry.pack(fill="x", padx=2, pady=2)
        self.side = tk.StringVar(value="buy")
        ttk.Radiobutton(entry, text="Buy", value="buy", variable=self.side).grid(row=0, column=0)
        ttk.Radiobutton(entry, text="Sell", value="sell", variable=self.side).grid(row=0, column=1)
        ttk.Label(entry, text="Sym").grid(row=0, column=2)
        self.sym_entry = ttk.Entry(entry, width=8)
        self.sym_entry.grid(row=0, column=3)
        ttk.Label(entry, text="Qty").grid(row=0, column=4)
        self.qty_entry = ttk.Entry(entry, width=8)
        self.qty_entry.insert(0, "10")
        self.qty_entry.grid(row=0, column=5)
        ttk.Label(entry, text="Price").grid(row=0, column=6)
        self.px_entry = ttk.Entry(entry, width=10)
        self.px_entry.insert(0, "100")
        self.px_entry.grid(row=0, column=7)
        ttk.Label(entry, text="TIF").grid(row=0, column=8)
        self.tif = ttk.Combobox(entry, values=["GTC", "IOC", "FOK"], width=6)
        self.tif.set("GTC")
        self.tif.grid(row=0, column=9)
        ttk.Button(entry, text="Place", command=self.place_order).grid(row=0, column=10, padx=6)

        # Orders & Actions
        ords = ttk.LabelFrame(right, text="My Orders")
        ords.pack(fill="both", padx=2, pady=2, expand=True)
        self.orders = ttk.Treeview(
            ords,
            columns=("oid", "sym", "side", "type", "price", "qty", "filled", "remain", "status"),
            show="headings",
            height=16,
        )
        for c, t in [
            ("oid", "Order ID"),
            ("sym", "Sym"),
            ("side", "Side"),
            ("type", "Type"),
            ("price", "Price"),
            ("qty", "Qty"),
            ("filled", "Filled"),
            ("remain", "Remain"),
            ("status", "Status"),
        ]:
            self.orders.heading(c, text=t)
        self.orders.pack(fill="both", expand=True, padx=2, pady=2)
        a = ttk.Frame(ords)
        a.pack(fill="x")
        ttk.Button(a, text="Refresh", command=self.refresh_orders).pack(side="left")
        ttk.Button(a, text="Cancel Selected", command=self.cancel_selected).pack(side="right")

        # Events panel
        ev = ttk.LabelFrame(self, text="Events")
        ev.pack(fill="both", padx=8, pady=(0, 8), expand=True)
        self.log = ScrolledText(ev, height=10, state="disabled")
        self.log.pack(fill="both", expand=True)

    def on_connect_login(self):
        try:
            self.client.connect(self.cmd_entry.get().strip(), self.md_entry.get().strip())
            user, session = self.client.login()
            self.user_label.config(text=f"User: {user}")
            self.append_log("System", f"Logged in as {user}, session {session}")
            self.refresh_symbols()
            # Seed initial book snapshot for selected symbol to avoid manual refresh
            self.after(150, self.refresh_book)
        except Exception as e:
            messagebox.showerror("Connect/Login failed", str(e))

    def on_symbol_select(self, _evt):
        sel = self.symlist.curselection()
        if not sel:
            return
        sym = self.symlist.get(sel[0]).split()[0]
        self.selected_symbol.set(sym)
        self.sym_entry.delete(0, tk.END)
        self.sym_entry.insert(0, sym)
        self.refresh_book()

    def refresh_symbols(self):
        try:
            rsp = self.client.send_request("symbols.list", {})
            pl = rsp.get("payload", {})
            self.symlist.delete(0, tk.END)
            for s in pl.get("symbols", []):
                self.symlist.insert(
                    tk.END, f"{s['sym']}   tick={s['tick']}  min={s['min_qty']}  lot={s['lot']}  {s['status']}"
                )
            # Auto-select first symbol if nothing selected
            if self.symlist.size() > 0 and not self.symlist.curselection():
                self.symlist.selection_set(0)
                sym = self.symlist.get(0).split()[0]
                self.selected_symbol.set(sym)
                self.sym_entry.delete(0, tk.END)
                self.sym_entry.insert(0, sym)
        except Exception as e:
            self.append_log("Error", f"symbols.list: {e}")

    def refresh_book(self):
        sym = self.selected_symbol.get() or self.sym_entry.get().strip()
        if not sym:
            return
        try:
            rsp = self.client.send_request("book.get", {"sym": sym, "depth": 10, "side": "both"})
            pl = rsp.get("payload", {})
            self.book_title.config(text=f"SYM: {pl.get('sym')}   seq: {pl.get('seq')}   snap: {pl.get('snapshot_id')}")
            self._fill_book(self.bids, pl.get("bids", []))
            self._fill_book(self.asks, pl.get("asks", []))
        except Exception as e:
            self.append_log("Error", f"book.get: {e}")

    def _fill_book(self, tv, rows, highlight_inc=None, highlight_dec=None):
        highlight_inc = highlight_inc or set()
        highlight_dec = highlight_dec or set()
        for i in tv.get_children():
            tv.delete(i)
        for p, q in rows:
            tag = None
            if p in highlight_inc:
                tag = "inc"
            elif p in highlight_dec:
                tag = "dec"
            tv.insert("", "end", values=(p, q), tags=(tag,) if tag else ())

    def place_order(self):
        side = self.side.get()
        sym = self.sym_entry.get().strip() or self.selected_symbol.get()
        qty = self.qty_entry.get().strip()
        px = self.px_entry.get().strip()
        tif = self.tif.get().strip() or "GTC"
        if not (sym and qty and px):
            messagebox.showwarning("Input", "Please provide symbol, qty, and price")
            return
        try:
            payload = {"sym": sym, "side": side, "type": "limit", "price": str(px), "qty": int(qty), "tif": tif}
            rsp = self.client.send_request("order.place", payload)
            self.append_log("Order", f"Placed {side} {qty}@{px} {sym}. Ack: {rsp.get('payload')}")
            # Insert immediately into My Orders for instant feedback
            try:
                oid = json.loads(rsp.get("payload_json", json.dumps(rsp.get("payload", {})))) .get("order_id")
            except Exception:
                oid = rsp.get("payload", {}).get("order_id")
            # Fallback: parse string payload if needed
            if isinstance(oid, (int, str)):
                oid_str = str(oid)
                # cache meta for live updates
                self.order_meta[oid_str] = {"sym": sym, "side": side, "type": "limit", "price": str(px), "qty": int(qty)}
                # add row if not already present
                exists = any(str(self.orders.item(iid)["values"][0]) == oid_str for iid in self.orders.get_children())
                if not exists:
                    self.orders.insert(
                        "",
                        "end",
                        values=(
                            oid_str,
                            sym,
                            side,
                            "limit",
                            str(px),
                            int(qty),
                            0,
                            int(qty),
                            "working",
                        ),
                    )
            # Keep book fresh too
            self.after(150, self.refresh_book)
        except Exception as e:
            messagebox.showerror("order.place", str(e))

    def refresh_orders(self):
        try:
            rsp = self.client.send_request("order.list", {})
            for i in self.orders.get_children():
                self.orders.delete(i)
            for o in rsp.get("payload", {}).get("orders", []):
                self.orders.insert(
                    "",
                    "end",
                    values=(
                        o["order_id"],
                        o["sym"],
                        o["side"],
                        o["type"],
                        o["price"],
                        o["qty"],
                        o["filled_qty"],
                        o["remain_qty"],
                        o["status"],
                    ),
                )
        except Exception as e:
            self.append_log("Error", f"order.list: {e}")

    def cancel_selected(self):
        sel = self.orders.selection()
        if not sel:
            messagebox.showinfo("Cancel", "Select an order row")
            return
        oid = self.orders.item(sel[0])["values"][0]
        try:
            rsp = self.client.send_request("order.cancel", {"order_id": str(oid)})
            self.append_log("Cancel", f"{rsp.get('payload')}")
        except Exception as e:
            messagebox.showerror("order.cancel", str(e))

    def admin_add(self):
        sym = self.add_sym.get().strip()
        tick = self.add_tick.get().strip()
        minq = self.add_min.get().strip()
        lot = self.add_lot.get().strip()
        status = self.add_status.get().strip()
        try:
            rsp = self.client.send_request(
                "admin.symbols.add",
                {"sym": sym, "tick": tick, "min_qty": minq, "lot": lot, "status": status},
                as_role="admin",
            )
            self.append_log("Admin", f"add {sym}: {rsp.get('payload')}")
            self.refresh_symbols()
        except Exception as e:
            messagebox.showerror("admin.symbols.add", str(e))

    def admin_remove(self):
        sym = self.rm_sym.get().strip()
        if not sym:
            return
        try:
            rsp = self.client.send_request("admin.symbols.remove", {"sym": sym, "reason": "ui"}, as_role="admin")
            self.append_log("Admin", f"remove {sym}: {rsp.get('payload')}")
            self.refresh_symbols()
        except Exception as e:
            messagebox.showerror("admin.symbols.remove", str(e))

    def append_log(self, tag, text):
        self.log.config(state="normal")
        self.log.insert(tk.END, f"[{tag}] {text}\n")
        self.log.see(tk.END)
        self.log.config(state="disabled")

    def _render_event(self, src_tag, msg):
        if not isinstance(msg, dict):
            self.append_log(src_tag, str(msg))
            return
        t = msg.get("type")
        op = msg.get("op", "")
        pl = msg.get("payload", {})
        if t == "event":
            if op == "order.update":
                self.append_log(
                    "EV",
                    f"order.update id={pl.get('order_id')} sym={pl.get('sym')} status={pl.get('status')} filled={pl.get('filled_qty')} remain={pl.get('remain_qty')} reason={pl.get('reason')}",
                )
                # Update orders table live
                self._apply_order_update(pl)
            elif op == "trade":
                self.append_log(
                    "EV",
                    f"trade sym={pl.get('sym')} oid={pl.get('order_id')} trade_id={pl.get('trade_id')} px={pl.get('price')} qty={pl.get('qty')} liq={pl.get('liquidity')}",
                )
            elif op == "trade.print":
                self.append_log("MD", f"print {pl.get('sym')} px={pl.get('price')} qty={pl.get('qty')} side={pl.get('side')}")
            elif op == "book.delta":
                self.append_log(
                    "MD",
                    f"book.delta {pl.get('sym')} seq={pl.get('seq')} prev={pl.get('prev_seq')} bids_up={pl.get('bids_upsert')} asks_up={pl.get('asks_upsert')}",
                )
                self._apply_book_delta(pl)
            elif op == "symbols.dir.update":
                self.append_log("MD", f"dir.update seq={pl.get('dir_seq')} change={pl.get('change')} symbol={pl.get('symbol')}")
            elif op == "broadcast.notice":
                self.append_log("MD", f"notice {pl.get('level')}: {pl.get('text')}")
            else:
                self.append_log("EV", f"{op}: {json.dumps(pl)}")
        elif t == "response" and op in (
            "auth.login",
            "auth.pong",
            "symbols.list",
            "book.get",
            "order.place",
            "order.cancel",
            "order.list",
        ):
            # Optional: echo responses
            pass

    def _pump_incoming(self):
        try:
            while True:
                tag, msg = self.client.recv_q.get_nowait()
                self._render_event(tag, msg)
        except Empty:
            pass
        self.after_id = self.after(100, self._pump_incoming)

    # --- Live state maintenance ---
    book_state = {}  # sym -> {"seq":int, "bids":{price->qty}, "asks":{price->qty}}

    def _apply_book_delta(self, pl):
        sym = pl.get("sym")
        if not sym:
            return
        st = self.book_state.get(sym)
        seq = pl.get("seq")
        prev = pl.get("prev_seq")
        if st is None or st.get("seq") is None:
            # First time; ask for snapshot
            try:
                rsp = self.client.send_request("book.get", {"sym": sym, "depth": 50, "side": "both"})
                snap = rsp.get("payload", {})
                bids = {p: q for p, q in snap.get("bids", [])}
                asks = {p: q for p, q in snap.get("asks", [])}
                self.book_state[sym] = {"seq": snap.get("seq", 0), "bids": bids, "asks": asks}
            except Exception as e:
                self.append_log("Error", f"resync {sym}: {e}")
                return
        else:
            # Check gap
            if prev != st.get("seq"):
                # resync
                try:
                    rsp = self.client.send_request("book.get", {"sym": sym, "depth": 50, "side": "both"})
                    snap = rsp.get("payload", {})
                    bids = {p: q for p, q in snap.get("bids", [])}
                    asks = {p: q for p, q in snap.get("asks", [])}
                    self.book_state[sym] = {"seq": snap.get("seq", 0), "bids": bids, "asks": asks}
                except Exception as e:
                    self.append_log("Error", f"gap resync {sym}: {e}")
                    return
        # Apply delta
        st = self.book_state[sym]
        for p, q in pl.get("bids_upsert", []) or []:
            st["bids"][p] = q
        for p, q in pl.get("asks_upsert", []) or []:
            st["asks"][p] = q
        for p in pl.get("bids_remove", []) or []:
            st["bids"].pop(p, None)
        for p in pl.get("asks_remove", []) or []:
            st["asks"].pop(p, None)
        st["seq"] = seq
        # If this symbol is selected, update UI
        if self.selected_symbol.get() == sym:
            # Sort bids desc, asks asc
            bids = sorted(((p, q) for p, q in st["bids"].items()), key=lambda x: float(x[0]), reverse=True)[:20]
            asks = sorted(((p, q) for p, q in st["asks"].items()), key=lambda x: float(x[0]))[:20]
            self._fill_book(self.bids, bids)
            self._fill_book(self.asks, asks)

    def _apply_order_update(self, pl):
        oid = pl.get("order_id")
        status = pl.get("status")
        remain = pl.get("remain_qty")
        # Find row by order_id
        found = None
        for iid in self.orders.get_children():
            vals = self.orders.item(iid)["values"]
            if str(vals[0]) == str(oid):
                found = iid
                # Update remain and status; filled if present
                newvals = list(vals)
                if "filled_qty" in pl:
                    newvals[6] = pl.get("filled_qty")
                if remain is not None:
                    newvals[7] = remain
                if status:
                    newvals[8] = status
                self.orders.item(iid, values=newvals)
                break
        # If not found, try to add using cached meta
        if not found and oid is not None:
            meta = self.order_meta.get(str(oid))
            if meta:
                self.orders.insert(
                    "",
                    "end",
                    values=(
                        str(oid),
                        meta.get("sym", ""),
                        meta.get("side", ""),
                        meta.get("type", "limit"),
                        meta.get("price", ""),
                        meta.get("qty", 0),
                        pl.get("filled_qty", 0),
                        remain if remain is not None else max(0, int(meta.get("qty", 0)) - int(pl.get("filled_qty", 0))),
                        status or "working",
                    ),
                )
        # If cancelled/filled and remain 0, remove row
        if (status in ("cancelled", "filled") or (status == "partially_filled" and remain == 0)) and found:
            self.orders.delete(found)

    def refresh_orders(self):
        try:
            rsp = self.client.send_request("order.list", {})
            for i in self.orders.get_children():
                self.orders.delete(i)
            for o in rsp.get("payload", {}).get("orders", []):
                self.orders.insert(
                    "",
                    "end",
                    values=(
                        o["order_id"],
                        o["sym"],
                        o["side"],
                        o["type"],
                        o["price"],
                        o["qty"],
                        o["filled_qty"],
                        o["remain_qty"],
                        o["status"],
                    ),
                )
        except Exception as e:
            self.append_log("Error", f"order.list: {e}")

    def cancel_selected(self):
        sel = self.orders.selection()
        if not sel:
            messagebox.showinfo("Cancel", "Select an order row")
            return
        oid = self.orders.item(sel[0])["values"][0]
        try:
            rsp = self.client.send_request("order.cancel", {"order_id": str(oid)})
            self.append_log("Cancel", f"{rsp.get('payload')}")
        except Exception as e:
            messagebox.showerror("order.cancel", str(e))

    def place_order(self):
        side = self.side.get()
        sym = self.sym_entry.get().strip() or self.selected_symbol.get()
        qty = self.qty_entry.get().strip()
        px = self.px_entry.get().strip()
        tif = self.tif.get().strip() or "GTC"
        if not (sym and qty and px):
            messagebox.showwarning("Input", "Please provide symbol, qty, and price")
            return
        try:
            payload = {"sym": sym, "side": side, "type": "limit", "price": str(px), "qty": int(qty), "tif": tif}
            rsp = self.client.send_request("order.place", payload)
            self.append_log("Order", f"Placed {side} {qty}@{px} {sym}. Ack: {rsp.get('payload')}")
        except Exception as e:
            messagebox.showerror("order.place", str(e))

    def refresh_book(self):
        sym = self.selected_symbol.get() or self.sym_entry.get().strip()
        if not sym:
            return
        try:
            rsp = self.client.send_request("book.get", {"sym": sym, "depth": 10, "side": "both"})
            pl = rsp.get("payload", {})
            self.book_title.config(text=f"SYM: {pl.get('sym')}   seq: {pl.get('seq')}   snap: {pl.get('snapshot_id')}")
            self._fill_book(self.bids, pl.get("bids", []))
            self._fill_book(self.asks, pl.get("asks", []))
        except Exception as e:
            self.append_log("Error", f"book.get: {e}")

    def admin_add(self):
        sym = self.add_sym.get().strip()
        tick = self.add_tick.get().strip()
        minq = self.add_min.get().strip()
        lot = self.add_lot.get().strip()
        status = self.add_status.get().strip()
        try:
            rsp = self.client.send_request(
                "admin.symbols.add",
                {"sym": sym, "tick": tick, "min_qty": minq, "lot": lot, "status": status},
                as_role="admin",
            )
            self.append_log("Admin", f"add {sym}: {rsp.get('payload')}")
            self.refresh_symbols()
        except Exception as e:
            messagebox.showerror("admin.symbols.add", str(e))

    def admin_remove(self):
        sym = self.rm_sym.get().strip()
        if not sym:
            return
        try:
            rsp = self.client.send_request("admin.symbols.remove", {"sym": sym, "reason": "ui"}, as_role="admin")
            self.append_log("Admin", f"remove {sym}: {rsp.get('payload')}")
            self.refresh_symbols()
        except Exception as e:
            messagebox.showerror("admin.symbols.remove", str(e))

    def append_log(self, tag, text):
        self.log.config(state="normal")
        self.log.insert(tk.END, f"[{tag}] {text}\n")
        self.log.see(tk.END)
        self.log.config(state="disabled")

    def _render_event(self, src_tag, msg):
        if not isinstance(msg, dict):
            self.append_log(src_tag, str(msg))
            return
        t = msg.get("type")
        op = msg.get("op", "")
        pl = msg.get("payload", {})
        if t == "event":
            if op == "order.update":
                self.append_log(
                    "EV",
                    f"order.update id={pl.get('order_id')} sym={pl.get('sym')} status={pl.get('status')} filled={pl.get('filled_qty')} remain={pl.get('remain_qty')} reason={pl.get('reason')}",
                )
                self._apply_order_update(pl)
            elif op == "trade":
                self.append_log(
                    "EV",
                    f"trade sym={pl.get('sym')} oid={pl.get('order_id')} trade_id={pl.get('trade_id')} px={pl.get('price')} qty={pl.get('qty')} liq={pl.get('liquidity')}",
                )
            elif op == "trade.print":
                self.append_log("MD", f"print {pl.get('sym')} px={pl.get('price')} qty={pl.get('qty')} side={pl.get('side')}")
            elif op == "book.delta":
                self.append_log(
                    "MD",
                    f"book.delta {pl.get('sym')} seq={pl.get('seq')} prev={pl.get('prev_seq')} bids_up={pl.get('bids_upsert')} asks_up={pl.get('asks_upsert')}",
                )
                self._apply_book_delta(pl)
            elif op == "symbols.dir.update":
                self.append_log("MD", f"dir.update seq={pl.get('dir_seq')} change={pl.get('change')} symbol={pl.get('symbol')}")
            elif op == "broadcast.notice":
                self.append_log("MD", f"notice {pl.get('level')}: {pl.get('text')}")
            else:
                self.append_log("EV", f"{op}: {json.dumps(pl)}")
        elif t == "response" and op in (
            "auth.login",
            "auth.pong",
            "symbols.list",
            "book.get",
            "order.place",
            "order.cancel",
            "order.list",
        ):
            pass

    def _pump_incoming(self):
        try:
            while True:
                tag, msg = self.client.recv_q.get_nowait()
                self._render_event(tag, msg)
        except Empty:
            pass
        self.after_id = self.after(100, self._pump_incoming)

    # --- Live state maintenance ---
    book_state = {}  # sym -> {"seq":int, "bids":{price->qty}, "asks":{price->qty}}

    def _apply_book_delta(self, pl):
        sym = pl.get("sym")
        if not sym:
            return
        st = self.book_state.get(sym)
        seq = pl.get("seq")
        prev = pl.get("prev_seq")
        if st is None or st.get("seq") is None:
            # First time; ask for snapshot
            try:
                rsp = self.client.send_request("book.get", {"sym": sym, "depth": 50, "side": "both"})
                snap = rsp.get("payload", {})
                bids = {p: q for p, q in snap.get("bids", [])}
                asks = {p: q for p, q in snap.get("asks", [])}
                self.book_state[sym] = {"seq": snap.get("seq", 0), "bids": bids, "asks": asks}
            except Exception as e:
                self.append_log("Error", f"resync {sym}: {e}")
                return
        else:
            # Check gap
            if prev != st.get("seq"):
                try:
                    rsp = self.client.send_request("book.get", {"sym": sym, "depth": 50, "side": "both"})
                    snap = rsp.get("payload", {})
                    bids = {p: q for p, q in snap.get("bids", [])}
                    asks = {p: q for p, q in snap.get("asks", [])}
                    self.book_state[sym] = {"seq": snap.get("seq", 0), "bids": bids, "asks": asks}
                except Exception as e:
                    self.append_log("Error", f"gap resync {sym}: {e}")
                    return
        # Apply delta with highlighting sets
        st = self.book_state[sym]
        inc_bids, dec_bids, inc_asks, dec_asks = set(), set(), set(), set()
        for p, q in pl.get("bids_upsert", []) or []:
            prev_q = st["bids"].get(p)
            st["bids"][p] = q
            if prev_q is not None:
                if q > prev_q: inc_bids.add(p)
                elif q < prev_q: dec_bids.add(p)
            else:
                inc_bids.add(p)
        for p, q in pl.get("asks_upsert", []) or []:
            prev_q = st["asks"].get(p)
            st["asks"][p] = q
            if prev_q is not None:
                if q > prev_q: inc_asks.add(p)
                elif q < prev_q: dec_asks.add(p)
            else:
                inc_asks.add(p)
        for p in pl.get("bids_remove", []) or []:
            st["bids"].pop(p, None)
        for p in pl.get("asks_remove", []) or []:
            st["asks"].pop(p, None)
        st["seq"] = seq
        if self.selected_symbol.get() == sym:
            bids = sorted(((p, q) for p, q in st["bids"].items()), key=lambda x: float(x[0]), reverse=True)[:20]
            asks = sorted(((p, q) for p, q in st["asks"].items()), key=lambda x: float(x[0]))[:20]
            self._fill_book(self.bids, bids, highlight_inc=inc_bids, highlight_dec=dec_bids)
            self._fill_book(self.asks, asks, highlight_inc=inc_asks, highlight_dec=dec_asks)

    def _apply_order_update(self, pl):
        oid = pl.get("order_id")
        status = pl.get("status")
        remain = pl.get("remain_qty")
        found = None
        for iid in self.orders.get_children():
            vals = self.orders.item(iid)["values"]
            if str(vals[0]) == str(oid):
                found = iid
                newvals = list(vals)
                if "filled_qty" in pl: newvals[6] = pl.get("filled_qty")
                if remain is not None: newvals[7] = remain
                if status: newvals[8] = status
                self.orders.item(iid, values=newvals)
                break
        if (status in ("cancelled", "filled") or (status == "partially_filled" and remain == 0)) and found:
            self.orders.delete(found)

    def on_closing(self):
        try:
            if self.after_id:
                self.after_cancel(self.after_id)
        except Exception:
            pass
        self.client.close()
        self.destroy()


if __name__ == "__main__":
    app = TradingGUI()
    app.protocol("WM_DELETE_WINDOW", app.on_closing)
    app.mainloop()
