# HFT Simulator (Market Generator + Replayer)

This repository contains a minimal, deterministic market simulator and a Python replayer that generates plots from standardized CSV logs.

## How to Generate a Session

```
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
./build/simulate_market \
  --duration_ns 50000 \
  --seed 42 \
  --symbol AAPL --sym_id 1 --tick_size 1 \
  --mm_half_spread_ticks 2 --mm_levels 2 --mm_base_qty 50 --mm_timer_ns 1000 \
  --nt_aggressive_rate_per_ms 4 --nt_passive_rate_per_ms 3 \
  --nt_order_size_min 5 --nt_order_size_max 40 \
  --c2e_ns 200 --e2md_ns 100 --e2c_ns 250 --jitter_ns 50 \
  --output_dir out
```

This produces four CSVs in `out/`:
- `quotes.csv`
- `execs.csv`
- `orders.csv`
- `pnl.csv`

### Runtime configuration

- `HFT_CMD_SOCK` — override the CMD Unix-domain socket path (default `/tmp/hft_cmd.sock`).
- `HFT_MD_SOCK` — override the market-data socket path (default `/tmp/hft_md.sock`).

## How to Replay and Produce Visuals

Requires Python 3 with `pandas`, `numpy`, and `matplotlib`.

```
python3 scripts/replayer.py --input_dir out
```

Outputs written alongside CSVs:
- `price_trades.png`
- `spread_over_time.png`
- `pnl_position.png` (if pnl.csv populated)
- `session_summary.json`

## CSV Schemas (canonical)

- `quotes.csv`: `ts,sym,bid_px,bid_sz,ask_px,ask_sz,mid_px`
- `execs.csv`: `ts,sym,px,qty,maker_oid,taker_oid,maker_tid,taker_tid,maker_is_buy,taker_is_buy`
- `orders.csv`: `ts,event,oid,tid,sym,side,px,qty,flags`
- `pnl.csv`: `ts,tid,pos,cash,mtm_pnl,realized_pnl,total_pnl`

All timestamps (`ts`) are unsigned nanoseconds from session start. Prices are integer ticks; sizes are unsigned integers. CSVs include headers, comma-delimited, UTF-8, no thousands separators.

## Architecture

```mermaid
flowchart LR
    subgraph Agents
      MM[Market Maker]
      NT[Noise Trader]
    end
    MM -->|orders| GW[OuchGateway]
    NT -->|orders| GW
    GW -->|post| NET(NetModel: c2e)
    NET -->|payloads| SCHED[Scheduler]
    SCHED -->|dispatch| ENG[Engine]
    ENG --> BOOK[Book]
    ENG -->|exec/quotes| NETMD(NetModel: e2md)
    NETMD -->|payloads| SCHED
    SCHED -->|deliver| MDP[MdPublisher]
    MDP --> LOG[CSV Logger]
```

- Deterministic: single `--seed` used to derive per-agent sub-seeds. Scheduler orders events by time then sequence.
- Tick correctness: engine enforces tick and min/max bands.
- SMP: self-match prevention configurable (`CancelAggressive`, `CancelPassive`, `DecrementAndCancel`).
- No hot-path blocking: logger buffers and flushes in chunks and at end of run.
- Separation of concerns: market-gen is in strategies; matching is in Book/Engine.

## Defaults

- Duration: 5s; seed 42
- Tick: 1 (integer prices). Externally, prices are formatted with no decimals (e.g., 10000). Internally, prices are integer ticks; 1 tick = 1 price unit.
- Reference price context: examples and sims center around 10,000.
- MM: half-spread 2 ticks, 2 levels, qty 50, re-quote every 1,000 ns
- NT: modest passive/aggressive flow; size range [5, 40]
- Net latencies (ns): c2e 200, e2md 100, e2c 250; jitter 0–50 ns with rare spikes

## Notes

- Re-running with the same seed reproduces the same CSV and figures (bit-for-bit).
- To stress test, increase `--duration_ns` and confirm invariants hold (no asserts).
