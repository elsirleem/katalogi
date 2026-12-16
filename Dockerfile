# One image for the API and the pipeline jobs.

# --- Build stage: resolve and install dependencies with uv ---
FROM python:3.12-slim AS build

RUN pip install --no-cache-dir uv==0.13.15

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Dependencies first, so a code change doesn't reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# --- Runtime stage: just Python and the virtualenv, running as a non-root user ---
FROM python:3.12-slim

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/data \
    && chown app /app/data

COPY --from=build /app/.venv /app/.venv

USER app
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    LOG_FORMAT=json

EXPOSE 8000
CMD ["uvicorn", "katalogi.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
