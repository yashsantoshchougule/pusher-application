FROM python:3.12-slim-bookworm AS backend
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8000 PUSHER_MODE=production
WORKDIR /app
COPY backend/requirements.txt /tmp/pusher-requirements.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates fonts-noto-core fonts-wqy-microhei \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir --no-deps -r /tmp/pusher-requirements.txt \
    && useradd --system --create-home pusher
COPY backend ./backend
COPY migrations ./migrations
USER pusher
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=30s CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/readyz', timeout=3).close()"
CMD ["python", "-m", "backend.main"]

FROM node:24-alpine AS frontend-build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/*.config.js ./
COPY frontend/src ./src
COPY frontend/public ./public
ARG VITE_SUPABASE_URL
ARG VITE_SUPABASE_ANON_KEY
ENV VITE_SUPABASE_URL=$VITE_SUPABASE_URL VITE_SUPABASE_ANON_KEY=$VITE_SUPABASE_ANON_KEY
RUN npm run build

FROM caddy:2-alpine AS console
RUN addgroup -S pusher && adduser -S -G pusher pusher \
    && mkdir -p /srv /data /config \
    && chown -R pusher:pusher /srv /data /config
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=frontend-build /app/frontend/dist /srv
USER pusher
EXPOSE 8080 8443 8443/udp
ENTRYPOINT ["caddy"]
CMD ["run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
