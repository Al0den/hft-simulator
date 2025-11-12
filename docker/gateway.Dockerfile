# Build the React front-end and FastAPI gateway into a single image
FROM node:20-alpine AS frontend

WORKDIR /src/website
COPY website/package.json website/package-lock.json ./
RUN npm ci
COPY website ./
RUN npm run build

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app/server

COPY server/requirements.txt /app/server/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY server /app/server
COPY --from=frontend /src/website/dist /app/static

ENV GATEWAY_STATIC_DIR=/app/static \
    CMD_SOCK=/ipc/hft_cmd.sock \
    MD_SOCK=/ipc/hft_md.sock \
    HFT_CMD_SOCK=/ipc/hft_cmd.sock \
    HFT_MD_SOCK=/ipc/hft_md.sock

VOLUME ["/ipc"]

EXPOSE 8080

CMD ["uvicorn", "market_bridge_server:app", "--host", "0.0.0.0", "--port", "8080"]
