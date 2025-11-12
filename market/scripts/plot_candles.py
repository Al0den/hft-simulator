#!/usr/bin/env python3
"""
Fetch current candles from the market over UDS and plot them with matplotlib.

Usage examples:
  python3 scripts/plot_candles.py                 # pick first symbol, 5s candles, last 50
  python3 scripts/plot_candles.py -s AAPL -t 1    # 1-second candles for AAPL
  python3 scripts/plot_candles.py -s AAPL -t 5 -n 100 --save out.png

Requires: matplotlib
  pip install matplotlib
"""

import argparse
import sys
from typing import Any, Dict, List
from datetime import datetime

try:
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    from matplotlib.patches import Rectangle
except Exception as e:
    print("[ERROR] matplotlib is required: pip install matplotlib", file=sys.stderr)
    raise

from market_client import Market  # relative import within scripts folder


def fetch_default_symbol(m: Market) -> str:
    try:
        r = m.symbols_list()
        arr = r.get("payload", {}).get("symbols", [])
        if arr:
            return str(arr[0].get("sym"))
    except Exception:
        pass
    return "AAPL"


def fetch_candles(m: Market, sym: str, interval_ms: int, limit: int) -> List[Dict[str, Any]]:
    resp = m._send_request("candles.get", {"sym": sym, "interval_ms": int(interval_ms), "limit": int(limit)})
    pl = resp.get("payload", {}) if isinstance(resp, dict) else {}
    if isinstance(pl, dict) and pl.get("status") == "error":
        err = pl.get("error", {})
        code = err.get("code", "")
        name = err.get("name", "")
        msg = err.get("message", "")
        raise RuntimeError(f"candles.get error {code} {name}: {msg}")
    arr = pl.get("candles") or []
    out: List[Dict[str, Any]] = []
    for c in arr:
        try:
            start_ns = int(c.get("start_ns", 0))
            # Prices come as strings; parse to float
            o = float(c.get("open"))
            h = float(c.get("high"))
            l = float(c.get("low"))
            cl = float(c.get("close"))
            out.append({
                "ts_sec": start_ns // 1_000_000_000,
                "open": o,
                "high": h,
                "low": l,
                "close": cl,
                "volume": int(c.get("volume", 0) or 0),
            })
        except Exception:
            continue
    return out


def plot_candles(sym: str, candles: List[Dict[str, Any]], title: str = "") -> None:
    if not candles:
        print("No candles to plot.", file=sys.stderr)
        return

    # Convert unix seconds to matplotlib date numbers (days)
    xs = [mdates.date2num(datetime.utcfromtimestamp(int(c["ts_sec"])) ) for c in candles]
    opens = [c["open"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    closes = [c["close"] for c in candles]

    fig, ax = plt.subplots(figsize=(10, 5))

    # Wick lines
    for x, hi, lo in zip(xs, highs, lows):
        ax.vlines(x, lo, hi, colors="#7f8c8d", linewidth=1)

    # Candle bodies
    # Determine candle width as ~60% of median step
    if len(xs) > 1:
        steps = [xs[i+1] - xs[i] for i in range(len(xs)-1)]
        steps_sorted = sorted(steps)
        mid = len(steps_sorted)//2
        step = steps_sorted[mid] if len(steps_sorted) % 2 == 1 else 0.5*(steps_sorted[mid-1] + steps_sorted[mid])
        width = max(1e-6, step * 0.6)
    else:
        # default ~1 second in days, scaled
        width = (1.0/86400.0) * 0.6
    for x, o, c in zip(xs, opens, closes):
        color = "#2ecc71" if c >= o else "#e74c3c"
        y = min(o, c)
        h = max(abs(c - o), 1e-9)  # avoid zero-height
        rect = Rectangle((x - width / 2, y), width, h, facecolor=color, edgecolor=color, linewidth=1)
        ax.add_patch(rect)

    # Formatting
    ax.set_title(title or f"{sym} Candles")
    ax.set_ylabel("Price")
    ax.grid(True, which="both", linestyle=":", alpha=0.4)
    ax.xaxis_date()
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M:%S'))
    fig.autofmt_xdate()
    plt.tight_layout()


def main() -> None:
    ap = argparse.ArgumentParser(description="Plot market candles using matplotlib")
    ap.add_argument("-s", "--symbol", dest="sym", help="Symbol (default: first from symbols.list)")
    ap.add_argument("-t", "--tf", dest="tf", type=float, default=5.0, help="Timeframe in seconds per candle (default: 5)")
    ap.add_argument("-n", "--limit", dest="limit", type=int, default=50, help="Number of candles to fetch (default: 50)")
    ap.add_argument("--cmd", dest="cmd_path", default="/tmp/hft_cmd.sock", help="CMD UDS path (default: /tmp/hft_cmd.sock)")
    ap.add_argument("--save", dest="save_path", default=None, help="Save plot to file instead of showing")
    args = ap.parse_args()

    m = Market(cmd_path=args.cmd_path)
    try:
        m.connect()
        # Login to authorize candles.get
        m.login()
    except Exception as e:
        print(f"[ERROR] Failed to connect/login to market: {e}", file=sys.stderr)
        sys.exit(2)

    sym = args.sym or fetch_default_symbol(m)
    try:
        candles = fetch_candles(m, sym, interval_ms=max(1, int(args.tf * 1000)), limit=max(1, int(args.limit)))
    except Exception as e:
        print(f"[ERROR] Failed to fetch candles for {sym}: {e}", file=sys.stderr)
        sys.exit(3)
    finally:
        try:
            m.close()
        except Exception:
            pass

    plot_candles(sym, candles, title=f"{sym} - tf={args.tf}s, n={len(candles)}")
    if args.save_path:
        try:
            plt.savefig(args.save_path, dpi=150)
            print(f"Saved to {args.save_path}")
        except Exception as e:
            print(f"[WARN] Failed to save figure: {e}", file=sys.stderr)
    else:
        plt.show()


if __name__ == "__main__":
    main()
