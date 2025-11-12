# Build the C++ market simulator and package it in a minimal runtime image
FROM ubuntu:22.04 AS build

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        cmake \
        ninja-build \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src

COPY CMakeLists.txt ./
COPY market ./market

RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
    && cmake --build build -j

FROM ubuntu:22.04

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /src/build/market/market /usr/local/bin/market

RUN useradd --system --create-home --shell /usr/sbin/nologin hft \
    && mkdir -p /ipc /data/logs \
    && chown -R hft:hft /ipc /data/logs

USER hft

ENV HFT_CMD_SOCK=/ipc/hft_cmd.sock
ENV HFT_MD_SOCK=/ipc/hft_md.sock

VOLUME ["/ipc", "/data/logs"]

CMD ["market", "--log-dir", "/data/logs", "--autofill"]
