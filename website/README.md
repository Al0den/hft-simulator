HFT Simulator — React Trading UI (Vite)

Overview
- React app that talks to the FastAPI gateway and streams market data.
- Dev server proxies HTTP `/api` and WS `/ws/*` to `http://51.15.127.230`.

Commands
- `npm run dev` — start Vite dev server at `http://localhost:5173`.
- `npm run build` — production build to `dist/`.
- `npm run preview` — preview the production build locally.

Dev Setup (local gateway)
1) Start the FastAPI gateway (e.g., `uvicorn server.market_bridge_server:app --host 0.0.0.0 --port 8080`).
2) In this folder, install deps and start Vite with the gateway URL:
   ```bash
   npm install
   VITE_API_BASE=http://localhost:8080 npm run dev
   ```
3) Open `http://localhost:5173` and log in; HTTP and WS traffic proxy to the gateway.

Connecting to a remote gateway
- Use `npm run dev:remote` to proxy to the hosted demo (`http://51.15.127.230`).
- For a different target, set `VITE_API_BASE=<http://your-gateway:port>` (Vite will derive the WS URL automatically) or edit `vite.config.js`.

Notes
- The UI uses relative URLs (`/api/request`, `/ws/...`), Vite proxies them to the gateway.
- If your gateway runs on a different host/port, edit `vite.config.js` proxy targets.
- Flow: Login -> Refresh Symbols -> Get Book -> Place/List/Cancel orders; MD trades show under Market Data.
- For candlesticks, install the chart libs (already in package.json): `npm i` (ensures `react-financial-charts` and peers are present). Trades from `trade.print` update candles live; `book.delta` keeps the order book live.

 
