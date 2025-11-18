#!/bin/bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
MARKET_DIR="$ROOT_DIR/market"
SERVER_DIR="$ROOT_DIR/server"
WEBSITE_DIR="$ROOT_DIR/website"

log() {
  printf '[dev.sh] %s\n' "$*"
}

SERVER_PID=""
MARKET_PID=""
WEBSITE_PID=""
WATCH_PIDS=()

cleanup() {
  trap - INT TERM EXIT
  stop_process "website" WEBSITE_PID
  stop_process "python server" SERVER_PID
  stop_process "market" MARKET_PID
  for pid in "${WATCH_PIDS[@]}"; do
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
    fi
  done
}

trap cleanup INT TERM EXIT

stop_process() {
  local label="$1"
  local var_name="$2"
  local pid=""
  eval "pid=\"\${$var_name:-}\""
  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    log "Stopping $label (pid $pid)"
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  fi
  eval "$var_name=''"
}

hash_dir() {
  python3 - "$1" <<'PY'
import hashlib, os, sys

root = os.path.abspath(sys.argv[1])
ignore = {'.git', '__pycache__', 'build', 'node_modules', '.venv', '.mypy_cache'}
digest = hashlib.sha256()

for base, dirs, files in os.walk(root):
    dirs[:] = [d for d in dirs if d not in ignore]
    files.sort()
    for name in files:
        path = os.path.join(base, name)
        rel = os.path.relpath(path, root)
        try:
            stat = os.stat(path)
        except FileNotFoundError:
            continue
        digest.update(rel.encode('utf-8', errors='ignore'))
        digest.update(str(int(stat.st_mtime_ns)).encode())
        digest.update(str(int(stat.st_size)).encode())

print(digest.hexdigest())
PY
}

# Kill any process listening on the given port, then wait until the port is free.
wait_for_port() {
  local port="$1"

  # First, kill processes bound to this port if possible.
  if command -v lsof >/dev/null 2>&1; then
    local pids
    pids=$(lsof -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)
    if [[ -n "$pids" ]]; then
      log "Killing existing processes on port $port: $pids"
      kill $pids 2>/dev/null || true

      # Give them a moment to exit.
      for _ in {1..10}; do
        sleep 0.2
        if ! lsof -t -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
          break
        fi
      done

      # If still there, force kill.
      if lsof -t -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
        log "Forcing kill -9 on stubborn processes on port $port"
        kill -9 $pids 2>/dev/null || true
      fi
    fi
  elif command -v fuser >/dev/null 2>&1; then
    if fuser "$port"/tcp >/dev/null 2>&1; then
      log "Killing existing processes on port $port via fuser"
      fuser -k "$port"/tcp >/dev/null 2>&1 || true
    fi
  else
    log "Neither lsof nor fuser available; cannot proactively kill processes on port $port"
  fi

  # Now wait until the port is really free (i.e., we can bind to it).
  python3 - "$port" <<'PY'
import socket, sys, time

port = int(sys.argv[1])
deadline = time.time() + 5.0

while time.time() < deadline:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
    except OSError:
        time.sleep(0.2)
    else:
        s.close()
        sys.exit(0)
    finally:
        s.close()

print(f"port {port} still busy", file=sys.stderr)
sys.exit(1)
PY
}

build_market() {
  log "Building market via CMake"
  if (cd "$ROOT_DIR" && cmake -S "$MARKET_DIR" -B "$MARKET_DIR/build" >/dev/null && cmake --build "$MARKET_DIR/build" --target market -j >/dev/null); then
    log "Market build finished"
    return 0
  fi
  log "Market build failed"
  return 1
}

start_market() {
  stop_process "market" MARKET_PID
  log "Starting market executable"
  (cd "$MARKET_DIR" && ./build/market) &
  MARKET_PID=$!
}

start_server() {
  stop_process "python server" SERVER_PID
  wait_for_port 8000 || log "Port 8000 still busy; retrying anyway"
  log "Starting Python bridge server"
  (cd "$SERVER_DIR" && python3 market_bridge_server.py) &
  SERVER_PID=$!
}

start_website() {
  stop_process "website" WEBSITE_PID
  log "Starting website dev server"
  (cd "$WEBSITE_DIR" && npm run dev) &
  WEBSITE_PID=$!
}

restart_server() {
  log "Restarting Python server"
  start_server
}

restart_market() {
  log "Restarting market"
  start_market
}

watch_market_changes() {
  local prev_src="" prev_inc="" hash_src hash_inc
  if [[ -d "$MARKET_DIR/src" ]]; then
    prev_src=$(hash_dir "$MARKET_DIR/src" 2>/dev/null || echo "")
  fi
  if [[ -d "$MARKET_DIR/include" ]]; then
    prev_inc=$(hash_dir "$MARKET_DIR/include" 2>/dev/null || echo "")
  fi
  while true; do
    sleep 1
    hash_src=""
    hash_inc=""
    if [[ -d "$MARKET_DIR/src" ]]; then
      hash_src=$(hash_dir "$MARKET_DIR/src" 2>/dev/null || echo "")
    fi
    if [[ -d "$MARKET_DIR/include" ]]; then
      hash_inc=$(hash_dir "$MARKET_DIR/include" 2>/dev/null || echo "")
    fi
    if [[ "$hash_src" != "$prev_src" || "$hash_inc" != "$prev_inc" ]]; then
      prev_src="$hash_src"
      prev_inc="$hash_inc"
      log "Detected changes in market/. Rebuilding..."
      if build_market; then
        restart_market
        restart_server
      fi
    fi
  done
}

watch_server_changes() {
  local prev hash
  if ! prev=$(hash_dir "$SERVER_DIR" 2>/dev/null); then
    prev=""
  fi
  while true; do
    sleep 1
    if ! hash=$(hash_dir "$SERVER_DIR" 2>/dev/null); then
      continue
    fi
    if [[ "$hash" != "$prev" ]]; then
      prev="$hash"
      log "Detected changes in server/. Restarting Python server..."
      restart_server
    fi
  done
}

build_market
start_market
start_server
start_website

watch_market_changes &
WATCH_PIDS+=($!)
watch_server_changes &
WATCH_PIDS+=($!)

log "All processes launched with file watchers. Press Ctrl+C to stop."

wait "$SERVER_PID" "$MARKET_PID" "$WEBSITE_PID"
