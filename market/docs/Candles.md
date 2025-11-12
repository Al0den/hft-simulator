# Candlestick Aggregation

The Market aggregates executed trades into OHLCV candles per symbol and resolution using `candles.get`. This document defines alignment, sequencing, partials, and request semantics.

## Time Alignment and Sequences
- Origin: the timestamp of the first transaction for a symbol defines `origin_ms`.
- Bucket start: `start = origin_ms + floor((ts_ms - origin_ms)/res_ms) * res_ms`.
- Sequence: the first bucket after origin is `seq = 1`. In general, `seq = ((start - origin_ms)/res_ms) + 1`.

## Completed vs Partial
- Completed candles: all buckets strictly before the open bucket at `current_ts`.
- Partial candle: the currently open bucket `[start, current_ts]`. Marked with `completed:false` and `end_ns = current_ts_ns`.
- Each `candles.get` returns up to `limit` entries: the most recent completed candles (max `limit-1`) plus the current partial if available.

## OHLCV Filling Rules
- For buckets with trades, compute OHLC as usual; `volume` is the sum of quantities.
- For buckets without trades:
  - Use previous close for `open`=`high`=`low`=`close`; set `volume=0`.
  - If there is no previous close (very first bucket before any trade), the bucket is omitted.

## Request Parameters
- `interval_ms` (required, >0): resolution in milliseconds.
- `since_ns` (optional): if provided, aligns to the first bucket start ≥ `since_ns`.
- `until_ns` (optional): last timestamp to consider; if omitted, uses the last trade timestamp.
- `limit` (optional): maximum number of candles to return; default 60.
- `last_full_candle_seq` (optional): optimization hint. If provided, the server assumes the client already has all completed candles up to that sequence and skips recomputation when possible.

## Response Shape
- `candles`: array of candle objects with fields:
  - `start_ns`, `end_ns` (uint64 nanoseconds)
  - `seq` (uint64)
  - `completed` (bool)
  - `open`, `high`, `low`, `close` (strings per tick)
  - `volume` (uint)

## Examples
Request the latest 50 one‑second candles for `AAPL`:
```
{ "type":"request", "ver":"1.0", "msg_id":"1", "op":"candles.get",
  "payload": { "sym":"AAPL", "interval_ms":1000, "limit":50 } }
```

Typical response payload:
```
{
  "sym":"AAPL",
  "interval_ms":1000,
  "candles":[
    {"start_ns":1000000000,"end_ns":2000000000,"seq":1,"completed":true,"open":"100","high":"102","low":"99","close":"101","volume":120},
    ...,
    {"start_ns":15100000000,"end_ns":15600000000,"seq":16,"completed":false,"open":"105","high":"106","low":"104","close":"105","volume":35}
  ]
}
```

## Client Hints and Refresh Strategies
- After rendering initial history, retain the last completed `seq` and pass it as `last_full_candle_seq` in subsequent calls to reduce payload churn.
- On each `trade.print` (or `TRANSACTION`) whose timestamp ≥ the last partial’s `end_ns`, refresh with the hint to roll the window cleanly.
- If no trades occur for a while, poll `candles.get` periodically with the hint; the server will backfill completed empty buckets.

