# Cloudray FinOps

FastAPI + SQLite multi-tenant FinOps platform: cloud cost analytics
(AWS / Azure / GCP), an AI token cost calculator, and an LLM gateway with
proxying, caching, and observability. Clients self-onboard; each tenant's data
is fully isolated.

## Run with Docker (recommended)

```bash
docker compose up --build
```

Then open http://localhost:8800.

The app boots with an **empty database** (schema created on first start). Create
the first organization via sign-up. To reset to an empty schema at any time:

```bash
python -m scripts.reset_db
```

### Configuration

Environment variables (see `docker-compose.yml`):

| Variable                   | Default                          | Notes                                  |
| -------------------------- | -------------------------------- | -------------------------------------- |
| `CLOUDRAY_SESSION_SECRET`  | in-code demo key                 | **Override in production.**            |
| `DATABASE_URL`             | `sqlite:///./data/app.db`        | SQLAlchemy URL.                        |
| `PORT`                     | `8800`                           | Port uvicorn binds inside the container. |

The database is created empty inside the container on first boot. To persist
tenant data across rebuilds, uncomment the `volumes` block in
`docker-compose.yml`.

## Local development

```bash
./run.sh          # creates .venv, installs deps, runs uvicorn with --reload on :8800
```

The `setup_local_domain.sh` / `teardown_local_domain.sh` scripts and `certs/`
are an optional convenience for serving the app over HTTPS at
`https://cloudray.ai` locally (self-signed cert + `/etc/hosts` + `pfctl`
redirects). They are not needed for Docker or plain local runs.
