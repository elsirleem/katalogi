# The transform job: `dbt build` against BigQuery. Its own image, because dbt's dependencies
# conflict with the app's (see pyproject.toml). Auth: the job's service account, via ADC.

FROM python:3.12-slim AS build

RUN pip install --no-cache-dir uv==0.13.15

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

FROM python:3.12-slim

# dbt writes target/ and logs/ next to the project, so the project dir belongs to the app user.
RUN useradd --create-home --uid 1000 app \
    && mkdir /dbt \
    && chown app /dbt

COPY --from=build /app/.venv /app/.venv

WORKDIR /dbt
COPY --chown=app dbt_project.yml profiles.yml ./
COPY --chown=app macros ./macros
COPY --chown=app models ./models
COPY --chown=app tests ./tests
COPY --chown=app analyses ./analyses

USER app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DBT_PROFILES_DIR=/dbt \
    DBT_LOG_FORMAT=json \
    DBT_USE_COLORS=false \
    DBT_SEND_ANONYMOUS_USAGE_STATS=false

CMD ["dbt", "build"]
