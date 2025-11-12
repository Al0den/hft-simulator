# Market IPC Documentation

This folder documents the Market process IPC in detail: sockets, framing, JSON envelope, request/response operations, and market‑data (MD) events. It is the authoritative reference for integrating a client directly with the Market over Unix Domain Sockets or indirectly via the Node/Browser gateway.

Contents
- `IPC.md`: transport, framing, envelope, error model, sequencing, units.
- `API.md`: command channel operations (`auth.*`, `symbols.*`, `book.get`, `order.*`, `candles.get`).
- `Events.md`: broadcast MD events (`book.delta`, `trade.print`, `TRANSACTION`, directory updates).
- `Candles.md`: candle aggregation rules and parameters.
- `Examples.md`: copy‑pasteable example transcripts for common flows.

Source of truth
- Implementation lives under `src/ipc/` and is wired in `src/ipc/communications_manager.cpp` and helpers in `src/ipc/json_codec.cpp`.

