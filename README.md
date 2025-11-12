# HFT Simulator Deployment

This repository contains three pieces that normally run together:

- **`market/`** — the matching engine that exposes Unix domain sockets for CMD and market-data streams.
- **`server/`** — a FastAPI bridge that turns those sockets into HTTP/WebSocket APIs and, optionally, serves the web UI.
- **`website/`** — the React UI for operators and demo trading.

The default workflow required compiling the C++ market, starting the Python gateway, and then running the React dev server by hand.  The project now ships with Docker images and a `docker-compose.yml` that wire everything together for local testing or production deployments.

## One-command stack (Docker)

Prerequisites: Docker Engine 20.10+ and Docker Compose v2.

```bash
# Build images and start the market + gateway (serves the React SPA on :8080)
./scripts/dev-up.sh
```

The command is a thin wrapper around `docker compose up --build`.  It produces two images:

- `hft-simulator/market:latest` — builds the C++ simulator and exposes `/ipc/hft_cmd.sock` and `/ipc/hft_md.sock` via a shared volume.
- `hft-simulator/gateway:latest` — installs the FastAPI bridge, compiles the React UI, and serves everything from `http://localhost:8080`.

The shared `ipc-sockets` volume keeps both containers on the same set of Unix sockets, and the gateway automatically serves the compiled SPA.  Logs from the market land in the named `market-logs` volume.

To stop the stack:

```bash
docker compose down
```

### Configuration knobs

Environment variables can override defaults:

| Variable | Default | Description |
| --- | --- | --- |
| `HFT_CMD_SOCK` | `/ipc/hft_cmd.sock` | Socket location for the market simulator (both containers use it). |
| `HFT_MD_SOCK` | `/ipc/hft_md.sock` | Market-data socket path. |
| `GATEWAY_ENABLE_AUTH` | `false` | Toggle authentication in the bridge. |
| `GATEWAY_STATIC_DIR` | `/app/static` (inside the gateway image) | Static assets directory; override to point at a custom build. |
| `GATEWAY_ALLOWED_ORIGINS` | (all) | Configure CORS when serving the API separately from the UI. |

For production pushes you can re-tag the generated images or publish them to a registry:

```bash
# Example: publish images after docker compose build
docker compose build
docker tag hft-simulator/market:latest registry.example.com/hft/market:2024-01-01
docker push registry.example.com/hft/market:2024-01-01
```

## Manual workflow (without Docker)

The legacy commands still work if you prefer a manual setup:

1. **Build the market simulator**
   ```bash
   cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
   cmake --build build -j
   ./build/market/market --log-dir ./logs --autofill
   ```
2. **Start the FastAPI gateway**
   ```bash
   cd server
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   uvicorn market_bridge_server:app --host 0.0.0.0 --port 8080
   ```
3. **Run the React dev server (optional during development)**
   ```bash
   cd website
   npm install
   npm run dev
   ```

Set `HFT_CMD_SOCK`/`HFT_MD_SOCK` before launching either process if you want the sockets to live somewhere other than `/tmp`.

## Repository map

- `docker/` — Dockerfiles for the simulator and the combined gateway + web UI image.
- `docker-compose.yml` — brings the entire stack up with shared Unix sockets.
- `scripts/dev-up.sh` — convenience wrapper for `docker compose up`.
- `market/docs/` — IPC specs and example transcripts for lower-level debugging.

