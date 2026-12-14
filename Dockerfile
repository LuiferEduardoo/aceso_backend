# ---- builder: resolve and install dependencies with uv ----
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app
# dependencies first so this layer is cached across code changes
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# ---- runner: final image ----
FROM python:3.12-slim-bookworm AS runner
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PORT=8000
WORKDIR /app
RUN useradd --create-home --uid 1000 app
COPY --from=builder /app/.venv ./.venv
# alembic needs its config and migration scripts at runtime
COPY alembic.ini ./
COPY migrations ./migrations
COPY docker-entrypoint.sh ./
RUN chmod +x docker-entrypoint.sh && mkdir -p uploads && chown app:app uploads
USER app
EXPOSE 8000
# applies pending migrations, then starts the API
ENTRYPOINT ["./docker-entrypoint.sh"]
