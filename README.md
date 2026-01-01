# hft-simulator

A simple high-frequency trading market simulator with a C++ exchange engine and a Python FastAPI gateway that exposes REST and WebSocket endpoints over Unix domain sockets. All trading, portfolio, and market-data operations are executed inside the C++ market service; the Python server only proxies requests and events over the configured sockets.

## Local build and run
1. **Build the C++ binaries**
   ```bash
   cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
   cmake --build build -j
   ```

2. **Run the market engine** (defaults to `/tmp/hft_cmd.sock` and `/tmp/hft_md.sock`):
   ```bash
   HFT_CMD_SOCK=/tmp/hft_cmd.sock \
   HFT_MD_SOCK=/tmp/hft_md.sock \
   ./build/market/market --autofill
   ```

3. **Start the FastAPI gateway** in a virtual environment (Python 3.11 or 3.12; Python 3.13+ is not supported by FastAPI/Pydantic 1.x yet):
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt

   CMD_SOCK=/tmp/hft_cmd.sock MD_SOCK=/tmp/hft_md.sock \
   uvicorn server.market_bridge_server:app --host 0.0.0.0 --port 8080

   # The gateway also honors HFT_CMD_SOCK/HFT_MD_SOCK, matching the C++ market defaults.
   ```

## Container image (multi-stage)
The included `Dockerfile` builds the C++ market binary and bundles a Python virtualenv for the gateway.

Build locally:
```bash
docker build -t hft-simulator .
```

Run the gateway (expects sockets in `/tmp` by default):
```bash
docker run --rm -p 8080:8080 \
  -v /tmp/hft-ipc:/tmp \
  hft-simulator
```

## Orchestrated deployment (recommended)
Use Docker Compose to run the market engine and gateway as separate containers that share a volume for the Unix sockets:

```bash
docker compose up --build
```

- The `market` service starts `/opt/hft/bin/market --autofill` and writes sockets to `/ipc` (mapped volume) with logs in `logs` volume.
- The `gateway` service runs `uvicorn` on port `8080`, connecting to the same `/ipc` sockets and persisting user/admin files to the `data` volume.

Key environment variables exposed for tuning:
- `HFT_CMD_SOCK` / `HFT_MD_SOCK`: socket paths used by the market process (gateway uses `CMD_SOCK` / `MD_SOCK`).
- `HFT_LOG_DIR`: where the market writes CSV logs.
- `GATEWAY_ADMINS_FILE` / `GATEWAY_USERS_FILE`: persistence paths for admin and user stores.

Adjust commands, ports, or volumes in `docker-compose.yml` to fit your deployment targets or to swap Unix sockets for TCP if desired.

## Run the web interface locally
The React UI in [`website/`](website/) can proxy to your local FastAPI gateway (default `http://localhost:8080`).

1. Start the market engine and gateway as described above (or set `VITE_API_BASE` to another gateway URL).
2. In a separate terminal, install UI dependencies (Node.js 18+ recommended) and start the dev server:
   ```bash
   cd website
   npm install
   VITE_API_BASE=http://localhost:8080 npm run dev
   ```
3. Open the Vite dev server output (default `http://localhost:5173`). All HTTP and WebSocket calls are proxied to the gateway.

For a production build of the UI, run `npm run build` in `website/` and serve the contents of `website/dist/` behind your preferred web server.
