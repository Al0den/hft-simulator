# Multi-stage build for market simulator and FastAPI gateway
FROM python:3.11-slim AS build

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential cmake ninja-build git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/build

# Build the C++ market binaries
COPY CMakeLists.txt CMakeLists.txt
COPY market market
RUN cmake -S . -B /tmp/build -DCMAKE_BUILD_TYPE=Release \
    && cmake --build /tmp/build -j

# Install Python dependencies into a virtualenv for copy-once usage
COPY requirements.txt requirements.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt


FROM python:3.11-slim AS runtime
ENV PATH="/opt/venv/bin:$PATH" \
    CMD_SOCK="/tmp/hft_cmd.sock" \
    MD_SOCK="/tmp/hft_md.sock"

RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/hft

COPY --from=build /opt/venv /opt/venv
COPY server ./server
COPY requirements.txt ./requirements.txt
COPY --from=build /tmp/build/market/market ./bin/market
COPY --from=build /tmp/build/market/main_sim ./bin/main_sim
COPY --from=build /tmp/build/market/candles_test ./bin/candles_test

EXPOSE 8080
CMD ["uvicorn", "server.market_bridge_server:app", "--host", "0.0.0.0", "--port", "8080"]
