#!/usr/bin/env python3
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone


CMD_SOCK = "/tmp/hft_cmd.sock"
MD_SOCK = "/tmp/hft_md.sock"


def rfc3339_ms(ts=None):
    dt = datetime.now(timezone.utc) if ts is None else datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime('%Y-%m-%dT%H:%M:%S.') + f"{int(dt.microsecond/1000):03d}Z"


def gen_id():
    return f"{int(time.time()*1e9):x}-{os.getpid()}-{int.from_bytes(os.urandom(3), 'big'):06x}"


class UdsLineClient:
    def __init__(self, path, timeout=2.0):
        self.path = path
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self.buf = bytearray()

    def send_line(self, line: str):
        if not line.endswith('\n'):
            line += '\n'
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

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def send_request(cli: UdsLineClient, op: str, payload=None, as_role=None, timeout=3.0):
    payload = payload or {}
    mid = gen_id()
    req = {
        "ver": "1.0",
        "type": "request",
        "msg_id": mid,
        "ts": rfc3339_ms(),
        "op": op,
        "payload": payload,
    }
    if as_role:
        req["as"] = as_role
    cli.send_line(json.dumps(req, separators=(',', ':')))
    end = time.time() + timeout
    while time.time() < end:
        line = cli.recv_line(timeout=0.5)
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("type") == "response" and msg.get("op") == op and msg.get("corr_id") == mid:
            # Check error
            pl = msg.get("payload", {})
            if isinstance(pl, dict) and pl.get("status") == "error":
                err = pl.get("error", {})
                raise RuntimeError(f"{op} error: {err.get('name')} {err.get('message')}")
            return msg
        # else: ignore events or other responses
    raise TimeoutError(f"Timeout waiting for response to {op}")


def wait_for_sock(path, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            cli = UdsLineClient(path, timeout=0.5)
            return cli
        except Exception:
            time.sleep(0.1)
    raise TimeoutError(f"Socket not ready: {path}")


def main():
    # Start market process
    market_path = os.path.join(os.path.dirname(__file__), "..", "build", "market")
    market_path = os.path.abspath(market_path)
    if not os.path.exists(market_path):
        print("Build binary not found at", market_path, file=sys.stderr)
        return 2
    env = os.environ.copy()
    proc = subprocess.Popen([market_path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    try:
        # Connect two clients (distinct sessions) to avoid SMP self-match
        cli1 = wait_for_sock(CMD_SOCK, timeout=5.0)
        cli2 = wait_for_sock(CMD_SOCK, timeout=5.0)

        # Login both
        r1 = send_request(cli1, "auth.login", {"api_key": "TEST", "nonce": "1", "sig": "NONE"})
        r2 = send_request(cli2, "auth.login", {"api_key": "TEST", "nonce": "2", "sig": "NONE"})
        print("login1:", r1.get("payload"))
        print("login2:", r2.get("payload"))

        # Place some crossing orders (maker from cli1, taker from cli2)
        sym = "AAPL"
        trades = [
            ("sell", "100", 10),
            ("buy",  "100", 10),
            ("sell", "101", 6),
            ("buy",  "101", 6),
            ("buy",  "99",  7),
            ("sell", "99",  7),
        ]

        def place(cli, side, px, qty):
            return send_request(cli, "order.place", {"sym": sym, "side": side, "type": "limit", "price": str(px), "qty": int(qty), "tif": "GTC"})

        # Sequentially place maker then taker for each pair
        for i in range(0, len(trades), 2):
            side1, px1, qty1 = trades[i]
            side2, px2, qty2 = trades[i+1]
            # Maker from cli1
            a = place(cli1, side1, px1, qty1)
            # Taker from cli2
            b = place(cli2, side2, px2, qty2)
            print("orders:", a.get("payload"), b.get("payload"))
            # small pause to let scheduler process (candles.get also drains)
            time.sleep(0.02)

        # Query candles
        rsp = send_request(cli1, "candles.get", {"sym": sym, "interval_ms": 1000, "limit": 50})
        pl = rsp.get("payload", {})
        candles = pl.get("candles", []) if isinstance(pl, dict) else []
        print("candles_count:", len(candles))
        print(json.dumps(pl, indent=2))

        # Basic assertion
        if not candles:
            print("ERROR: candles list is empty", file=sys.stderr)
            return 1
        return 0
    finally:
        try:
            cli1.close()
            cli2.close()
        except Exception:
            pass
        # Shut down market
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())

