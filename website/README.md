# HFT Simulator — Minimal Trading UI

A simplified React front-end for placing demo trades against the FastAPI server in `server/market_bridge_server.py`. The UI focuses on two flows:

1. Sign in with a username (session cookie is set so you stay logged in on refresh).
2. Place buy/sell orders against synthetic symbols and review/cancel them.

## Running the UI

```bash
cd website
npm install
VITE_API_BASE=http://localhost:8080 npm run dev
```

The dev server runs on http://localhost:5173 and calls the API at `VITE_API_BASE`.

## Available Scripts
- `npm run dev` — start the Vite dev server (defaults API base to http://localhost:8080).
- `npm run build` — production build to `dist/`.
- `npm run preview` — preview the production build locally.

## API Assumptions
The UI expects the server to provide the following endpoints with cookie-based sessions:
- `POST /api/login` — returns a session and sets `session_id` cookie.
- `GET /api/session` — restore the current session.
- `GET /api/symbols` — list supported symbols.
- `GET /api/quotes` — simple bid/ask data.
- `POST /api/order` and `GET /api/orders` — place and review trades.
- `DELETE /api/order/{id}` — cancel an order.
