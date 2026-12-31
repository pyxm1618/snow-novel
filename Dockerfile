FROM python:3.14-slim-bookworm AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN python -m pip install --no-cache-dir uv==0.14.0 && \
    uv sync --locked --no-dev --no-install-project --no-cache --python /usr/local/bin/python
COPY backend/app app/
COPY backend/migrations migrations/
COPY backend/alembic.ini ops/entrypoint.sh ./
ENV PATH=/app/.venv/bin:$PATH
USER 999:999
ENTRYPOINT ["sh", "/app/entrypoint.sh"]

FROM node:24-bookworm-slim AS assets
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/index.html web/tsconfig.json web/vite.config.ts ./
COPY web/src src/
RUN npm run build

FROM nginx:stable AS web
COPY --from=assets /web/dist/ /usr/share/nginx/html/
COPY ops/nginx.conf /etc/nginx/nginx.conf
COPY ops/site.conf.template /etc/nginx/templates/default.conf.template
ENV NGINX_ENVSUBST_FILTER=^SNOW_HOST

FROM postgres:16-bookworm AS database
COPY --chmod=0755 ops/init.sh /docker-entrypoint-initdb.d/10-snow.sh
COPY ops/archive.sh /ops/archive.sh

FROM postgres:16-bookworm AS vault
RUN apt-get update && apt-get install --no-install-recommends -y python3 && \
    rm -rf /var/lib/apt/lists/*
COPY ops/vault.py ops/state.sql /ops/
USER postgres
ENTRYPOINT ["python3", "/ops/vault.py", "--password-file", "/run/secrets/snow_admin"]
