# hft-simulator

A slimmed-down demo for trading workflows. The current build ships a lightweight FastAPI server with synthetic symbols and an in-memory order book, plus a minimal React UI that keeps users signed in via cookies so a refresh preserves their session.

## Quick start
1. **Install Python deps** (Python 3.11+):
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. **Start the server**:
   ```bash
   uvicorn server.market_bridge_server:app --host 0.0.0.0 --port 8080
   ```
3. **Run the web UI** (Node.js 18+ recommended):
   ```bash
   cd website
   npm install
   VITE_API_BASE=http://localhost:8080 npm run dev
   ```
4. Open the Vite output (default `http://localhost:5173`) and log in with any username. Trades and sessions are stored in memory; refreshing the page keeps you signed in via the `session_id` cookie.

## Server API
The FastAPI app exposes the endpoints the UI relies on:
- `POST /api/login` — create a session and set the `session_id` cookie.
- `GET /api/session` — restore the active session (used on page refresh).
- `GET /api/symbols` — list demo symbols.
- `GET /api/quotes` — synthetic bid/ask data.
- `POST /api/order` — place a buy/sell order.
- `GET /api/orders` — list your orders.
- `DELETE /api/order/{id}` — cancel an order.

CORS is enabled for `http://localhost:5173` by default and can be adjusted via the `ALLOWED_ORIGINS` environment variable.

## Notes
- Orders and sessions are in-memory and reset when the server restarts.
- Quotes are generated from static seeds with a small time-based drift.
- The legacy gateway/market socket bridge has been removed in favor of this simpler demo stack.
