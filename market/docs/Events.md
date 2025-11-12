# Market-Data Events (MD Socket)

Events are JSON lines broadcast on the MD socket (`/tmp/hft_md.sock`). Clients should treat the stream as best-effort: detect gaps in `book.delta` and resync via `book.get`.

All events use the common envelope (see `IPC.md`) with `type:"event"` and `route:"broadcast"`.

## Event: book.delta
Incremental book updates per symbol. Deltas are computed by diffing the current price-levels against the last broadcast state.

Payload fields:
- `sym` (string)
- `snapshot_id` (string): tie-breaker for cache invalidation
- `seq` (uint64): current delta sequence for this symbol
- `prev_seq` (uint64): previous sequence. If it does not match your last seen `seq`, resync via `book.get`.
- `bids_upsert`: array of `[price_str, qty]` to set/replace
- `asks_upsert`: array of `[price_str, qty]` to set/replace
- `bids_remove`: array of `price_str` to delete
- `asks_remove`: array of `price_str` to delete

Notes:
- Prices are strings formatted per tick. Quantities are integers.
- Clients should maintain an in-memory map of price→qty per side and apply deltas in order.

## Event: trade.print
Compact trade print for UI display.

Payload fields:
- `sym` (string)
- `trade_id` (string) — monotonically increasing per process
- `price` (string)
- `qty` (uint)
- `ts_ns` (uint64) — ns since process start
- `side` (string): `"buyerAggressor"` | `"sellerAggressor"`

## Event: TRANSACTION
Rich transaction with maker/taker attribution. Useful for analytics.

Payload fields:
- `sym` (string)
- `ts_ns` (uint64)
- `trade_id` (string)
- `price` (string)
- `qty` (uint)
- `maker_is_buy` (bool)
- `taker_is_buy` (bool)
- `maker_order_id` (string)
- `taker_order_id` (string)

## Event: symbols.dir.update
Emitted when the symbol directory changes (admin operations).

Payload fields:
- `dir_seq` (uint64): directory sequence
- `change` (string): `"add"` | `"remove"` | `"update"`
- `symbol` (object): `{ sym, tick?, min_qty?, lot?, status?, tick_decimals?, cash_subunits_per_tick? }`, fields present depending on change
