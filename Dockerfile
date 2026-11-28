# syntax=docker/dockerfile:1.7

FROM node:22-alpine AS frontend
WORKDIR /build
RUN corepack enable && corepack prepare pnpm@10.33.0 --activate
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm run build

FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    STUDIO_WORKSPACE_ROOT=/app \
    STUDIO_HOST=0.0.0.0 \
    STUDIO_PORT=8088
WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.11.2 /uv /uvx /bin/
COPY pyproject.toml uv.lock .python-version ./
COPY server/ ./server/
COPY studio_core/ ./studio_core/
COPY scripts/ ./scripts/
RUN uv sync --frozen --no-dev --python 3.13

COPY references/ ./references/
COPY migrations/ ./migrations/
COPY alembic.ini ./
COPY docker/entrypoint.sh /app/docker/entrypoint.sh
COPY --from=frontend /build/dist ./frontend/dist

RUN chmod +x /app/docker/entrypoint.sh \
    && mkdir -p /app/.studio /app/projects
EXPOSE 8088
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8088/api/health', timeout=3).read()"]
ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["/app/.venv/bin/python", "-m", "uvicorn", "server.app:app", "--host", "0.0.0.0", "--port", "8088"]
