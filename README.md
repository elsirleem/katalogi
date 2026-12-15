# Katalogi

Unified movie and series metadata platform. Katalogi ingests TMDB, IMDb and Wikidata, matches the same title across all three into one golden record, and serves it through a REST API. It starts as a local Docker stack and is then migrated to GCP with Terraform.

> **Status:** Phase 0 (project setup). The full brief and build phases are in [CLAUDE.md](CLAUDE.md).

## Local development

Requires [uv](https://docs.astral.sh/uv/) and Docker.

```bash
make install            # install Python 3.12 deps and the pre-commit hooks
make lint test          # ruff, mypy, pytest

cp .env.example .env    # then set the passwords
make up                 # start MariaDB and MongoDB
make down               # stop them (data is kept in Docker volumes)
```

Run `make` on its own to list every target.
