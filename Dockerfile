# One process, one container (ARCHITECTURE), run on Fly.io as D20 records. See docs/RUNBOOK.md.
FROM python:3.12.12-slim-trixie

# zoneinfo reads the system's zone database for the screens' local time, Europe/Oslo.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv

ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev

EXPOSE 8080
# Fly's proxy ends TLS and is the only peer that reaches this port, so uvicorn trusts its
# X-Forwarded-Proto, and a player's link reads https. Exec form, so uvicorn gets the stop signal.
CMD ["uvicorn", "--factory", "league.web.app:create_app", "--host", "0.0.0.0", "--port", "8080", "--forwarded-allow-ips", "*"]
