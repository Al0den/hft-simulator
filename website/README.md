HFT Simulator — React Trading UI (Vite)

Overview
- React app that talks to the FastAPI gateway and streams market data.
- Dev server proxies HTTP `/api` and WS `/ws/*` to `http://51.15.127.230`.

Commands
- `npm run dev` — start Vite dev server at `http://localhost:5173`.
- `npm run build` — production build to `dist/` (Docker builds use this output and serve it via the FastAPI gateway).
- `npm run preview` — preview the production build locally.

Dev Setup
1) Start the gateway server on `51.15.127.230` (or adjust `vite.config.js`).
2) In this folder, run `npm run dev`.
3) Open `http://localhost:5173`.

Notes
- The UI uses relative URLs (`/api/request`, `/ws/...`), Vite proxies them to the gateway.
- If your gateway runs on a different host/port, edit `vite.config.js` proxy targets.
- Flow: Login -> Refresh Symbols -> Get Book -> Place/List/Cancel orders; MD trades show under Market Data.
- For candlesticks, install chart lib (already in package.json): `npm i` (ensures `lightweight-charts` is present). Trades from `trade.print` update candles live; `book.delta` keeps the order book live.

 
