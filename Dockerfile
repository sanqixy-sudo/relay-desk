# syntax=docker/dockerfile:1
FROM --platform=$BUILDPLATFORM node:24-slim AS web
WORKDIR /src
COPY web/package*.json ./
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca; fi; \
    npm ci --no-fund --no-audit --fetch-retry-mintimeout=2000 --fetch-retry-maxtimeout=10000
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/app/data
WORKDIR /app/server
COPY server/requirements.lock ./
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then export PIP_CERT=/run/secrets/proxy_ca; fi; \
    pip install --no-cache-dir --disable-pip-version-check -r requirements.lock && pip check
RUN groupadd -g 10001 relay && useradd -u 10001 -g relay -M relay && \
    mkdir -p /app/data /app/secrets && chown relay:relay /app/data /app/secrets
COPY --chown=10001:10001 server/*.py ./
COPY --chown=10001:10001 --from=web /src/dist /app/web/dist
USER 10001:10001
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/health',timeout=3)"]
CMD ["uvicorn","main:app","--host","0.0.0.0","--port","8090","--no-access-log","--no-proxy-headers"]
