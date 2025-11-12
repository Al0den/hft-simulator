# Command API (CMD Socket)

This document specifies all supported operations on the CMD socket, including request payloads, responses, and semantics. All requests use the common envelope (see `IPC.md`).

## Conventions
- Prices are strings formatted per symbol tick.
- Missing optional fields can be omitted or set to `null`.
- Example transcripts omit envelope boilerplate; only `payload` is shown unless needed.

## auth.login
- Request: `{}`
- Response payload:
  - `status`: `"ok"`
  - `user`: string user id (e.g., `"u_1001"`)
  - `session`: string session id (e.g., `"s_1001"`)
  - `expires_in_ms`: integer

## auth.heartbeat → auth.pong
- Request: `{}`
- Response op: `auth.pong`
- Response payload: `{ "server_time": "YYYY-MM-DDTHH:MM:SS.mmmZ" }`

## symbols.list
- Request: `{}`
- Response payload:
  - `dir_seq` (optional): directory sequence number
  - `symbols`: array of objects per symbol
    - `sym` (string)
    - `tick` (string decimal; e.g., "0.01")
    - `min_qty` (uint)
    - `lot` (uint)
    - `status` (string; e.g., `"open"`, `"halted"`)
    - `tick_decimals` (int): number of decimals for price formatting
    - `cash_subunits_per_tick` (int): fixed-point USD subunits per engine tick

## book.get
- Request payload:
  - `sym` (string): symbol name (required)
  - `depth` (int): number of levels per side (default 10; min 1)
  - `side` (string): `"both"` | `"bids"` | `"asks"` (currently informational)
- Response payload:
  - `sym` (string)
  - `seq` (uint64): last book delta sequence for this symbol
  - `snapshot_id` (string): identifier; if it changes, clients should full‑resync
  - `bids`: array of `[price_str, qty]` sorted best→worst
  - `asks`: array of `[price_str, qty]` sorted best→worst

## order.place
- Request payload:
  - `sym` (string): symbol name
  - `side` (string): `"buy"` | `"sell"`
  - `type` (string): `"limit"` | `"ATP"` (default `"limit"`).
    - `ATP` (At‑The‑Price): executes at the current opposite best price (top‑of‑book) only; does not sweep beyond the top level.
      Residual handling follows `tif`: with `IOC` the remainder cancels; with `GTC` the remainder rests as a limit order at that price (MTL‑like behavior).
  - `price` (string): price formatted per tick. Required for `limit`. Ignored for `ATP`.
  - `qty` (uint)
  - `tif` (string): `"IOC"` | `"FOK"` | `"GTC"` (IOC/FOK behave as IOC; default GTC). For `ATP`, `tif` controls whether residue cancels (`IOC/FOK`) or rests (`GTC`).
  - `client_order_id` (string, optional)
- Response payload (immediate ack):
  - `status`: `"accepted"`
  - `order_id` (string)
  - `received_ts` (RFC3339 ms)
- Follow‑up unicast events on the same CMD connection:
  - `trade` (when the order participates in a trade)
  - `order.update` (status transitions: `working`, `partially_filled`, `filled`, `cancelled`)

### Unicast event: trade (order perspective)
- Event op: `trade` with `route:"unicast"`
- Payload: `{ sym, order_id, trade_id, price, qty, side }` where `side` is `"maker"` or `"taker"` from the order’s POV.

### Unicast event: order.update
- Event op: `order.update` with `route:"unicast"`
- Payload: `{ order_id, status, filled, remain }`

## order.cancel
- Request payload:
  - `order_id` (string) or `client_order_id` (string)
- Response: unicast `order.update` event with status `"cancelled"` if successful.

## order.list
- Request: `{}`
- Response payload: `{ orders: [ { order_id, sym, side, price, qty, filled, status } ... ] }`

## order.history
- Request payload:
  - `order_id` (string) or `client_order_id` (string)
- Response payload:
  - `{ order_id, sym, side, type, price, qty, filled_qty, remain_qty, status }`
- Notes:
  - Returns either live or completed/cancelled orders retained in server memory.
  - `type` is `"limit"` or `"ATP"`. `price` is a tick string aligned to symbol tick settings.

## portfolio.get
- Request: `{}`
- Response payload:
  - `cash_subunits` (int): current cash balance in fixed USD subunits
  - `reserved_cash_subunits` (int): notional currently reserved for resting buy orders
  - `positions`: array of `{ sym, qty, reserved_qty }`

## Admin: admin.cash.add
- Request: `{ user?: string, tid?: uint64, amount_subunits: string }`
  - Provide either `user` (e.g., "u_1001") or `tid`.
  - `amount_subunits`: signed integer string in fixed USD subunits to add (can be negative).
- Response: `{ status:"ok" }`

## candles.get
- Request payload:
  - `sym` (string): symbol name
  - `interval_ms` (uint): candle size in milliseconds (required; >0)
  - `since_ns` (uint, optional): nanoseconds; first candle start will be the first bucket >= this timestamp
  - `until_ns` (uint, optional): nanoseconds; if omitted, uses last trade timestamp
  - `limit` (uint, optional): maximum number of candles to return. Default 60. If `since_ns` is provided, the number of buckets between aligned `since` and `last` is used, capped by `limit`.
  - `last_full_candle_seq` (uint64, optional): hint to skip recomputation of already‑known completed candles (see `Candles.md`).
- Response payload:
  - `sym` (string)
  - `interval_ms` (uint)
  - `candles`: array of objects, last element may be partial
    - `start_ns` (uint64)
    - `end_ns` (uint64)
    - `seq` (uint64)
    - `completed` (bool)
    - `open`/`high`/`low`/`close` (strings per tick)
    - `volume` (uint)

## subs.add
- Request payload: `{ ... }` (reserved)
- Response payload: `{ "status":"ok" }` (placeholder; no server‑side subscription needed for UDS clients)

## Admin: admin.symbols.add/remove/update
- `admin.symbols.add`:
  - Request: `{ sym, tick, min_qty, lot, status, force? }` with all values as strings
  - Response: `{ status:"ok" }` and directory update event broadcast
- `admin.symbols.remove`:
  - Request: `{ sym, reason }`
  - Response: `{ status:"ok" }`
- `admin.symbols.update`:
  - Request: `{ sym, set: { status?, tick?, min_qty?, lot? } }`
  - Response: `{ status:"ok" }`

Notes
- Admin ops require `as:"admin"` in the envelope; otherwise 403.
- Upon directory changes, a `symbols.dir.update` broadcast is emitted (see `Events.md`).
