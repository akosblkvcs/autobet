# Base
FROM python:3.14-slim AS base
FROM ghcr.io/astral-sh/uv:0.13.13 AS uv

# Build
FROM base AS build
COPY --from=uv /uv /bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --locked --no-dev

# Run
FROM base
RUN apt-get update \
    && apt-get install --yes --no-install-recommends wget \
    && rm -rf /var/lib/apt/lists/*
RUN addgroup --system --gid 101 appgroup \
    && adduser --system --uid 100 --ingroup appgroup appuser \
    && mkdir /data \
    && chown appuser:appgroup /data
WORKDIR /app
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1
COPY --from=build /app/.venv .venv
COPY autobet autobet
USER appuser
RUN python -c "import autobet.cli"
EXPOSE 8000
CMD ["python", "-m", "autobet", "run"]
