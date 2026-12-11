# webserver

Her finner du en enkel webserver som generer html sider basert på innhold fra backend tjenester event-service, user-service, competition-format-service, race-service og photo-service.

## Architecture

Layers:
- templates: presentation layer, in html and javascript
- views: routing functions, maps representations to/from model
- services: enforce validation, calls adapter-layer for storing/retrieving objects
- models: model-classes
- adapters: adapters to external services

## Slik går du fram for å kjøre dette lokalt

## Environment variables

To run the service locally, you need to supply a set of environment variables. A simple way to solve this is to supply a .env file in the root directory.

A minimal .env:

```Zsh
JWT_SECRET=secret
ADMIN_USERNAME=admin
ADMIN_PASSWORD=password
COMPETITION_FORMAT_HOST_PORT=8094
COMPETITION_FORMAT_HOST_SERVER=localhost
DB_USER=event-service
DB_PASSWORD=secret
EVENTS_HOST_SERVER=localhost
EVENTS_HOST_PORT=8082
ERROR_FILE=error.log
FERNET_KEY=<generate, see below>
JWT_EXP_DELTA_SECONDS=3600
LOGGING_LEVEL=INFO
PHOTOS_HOST_SERVER=localhost
PHOTOS_HOST_PORT=8092
RACE_HOST_SERVER=localhost
RACE_HOST_PORT=8088
USERS_HOST_SERVER=localhost
USERS_HOST_PORT=8086
INSTANCE_ROLE=test # `production`, `standby` or `test`.
SYSTEM_STATUS_FILE=system.json
```

`FERNET_KEY` encrypts the session cookie and is required: the app does not start if it is missing or invalid. Generate one per environment and never reuse a key from an example:

```Zsh
echo "FERNET_KEY=$(python3 -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')" >> .env
```

The tests use their own key, set in `[tool.pytest.ini_options]` in `pyproject.toml`.

Optional session cookie settings:

| Variable | Description |
| --- | --- |
| `JWT_MAX_SESSION_SECONDS` | `max_age` of the session cookie, so the session survives a browser restart. Same value as the maximum session length in user-service. Default `86400` (24 hours) |
| `SESSION_COOKIE_SECURE` | `true` to only send the session cookie over https. Set this when the GUI runs behind https. Default `false` |

When the token in the session has expired, pages that need login send the user to `/login?next=<page>`, and back to that page after login. `next` must be a relative path on this site.

An active user stays logged in: when half the token's lifetime has passed, the next request renews it with `POST /token/renew` in user-service. A session without activity still expires with the token (`JWT_EXP_DELTA_SECONDS` in user-service), and renewal is refused after `JWT_MAX_SESSION_SECONDS`, which logs the user out. Static files, `/ping`, `/ready`, `/login` and `/logout` do not renew the token.

Optional instance information, normally set by the [deploy](https://github.com/langrenn-sprint/deploy) repo:

| Variable | Description |
| --- | --- |
| `INSTANCE_NAME` | Name of the instance, e.g. `UpCloud prod` |
| `INSTANCE_ROLE` | `production`, `standby` or `test`. A banner is shown on all pages unless the role is `production` (not set = `unknown`, which also shows the banner) |
| `SYSTEM_STATUS_FILE` | Path to `system.json` with backup, restore, database, service, disk and memory status (typically `/app/status/system.json`). Shown on the admin-only page `/system`. If missing or invalid, the page says there is no status information |
| `BACKUP_CONTROL_FILE` | Path to `backup.json` in a **writable** folder (typically `/app/control/backup.json`). Admin can pause and resume backups on `/system`, which writes this file (atomically) for the deploy scripts, see langrenn-sprint/deploy#23. While backups are paused, a banner is shown on all pages. If not set, or the folder is not writable, the page hides the buttons and says why |

The system page updates itself every 15 seconds from `GET /system/status` (JSON, admin only, `401` otherwise), without reloading. On each update the GUI server also pings the backend services (`/ping`, and `/ready` where it exists) with a 2 second timeout. Only services with `*_HOST_SERVER` set are checked: `COMPETITION_FORMAT`, `EVENTS`, `PHOTOS`, `RACE` and `USERS`.

## Requirement for development

Install [uv](https://docs.astral.sh/uv/), e.g.:

```Zsh
% curl -LsSf https://astral.sh/uv/install.sh | sh
```

## Then install the dependencies and activate virtual env:

```Zsh
uv sync
source .venv/bin/activate
```

## Start the server locally

```Zsh
set -a
source .env
set +a
uv run adev runserver -p 8080 event_service_gui
```

## Running the service in Docker

```Zsh
% docker build -t ghcr.io/langrenn-sprint/event-service-gui:test .
% docker run --env-file .env -p 8080:8080 -d ghcr.io/langrenn-sprint/event-service-gui:test
```

To run the whole stack (GUIs, backend services and MongoDB) on fixed ports, use the [deploy](https://github.com/langrenn-sprint/deploy) repo.

The `docker-compose.yml` in this repo is for the contract tests. It publishes no fixed ports on the host, so the tests can run while the deploy stack is running. If you start it yourself, Docker picks a free port for the GUI:

```Zsh
docker compose up --build -d
docker compose port event-service-gui 8080   # e.g. 0.0.0.0:55012
```

## Running tests

We use [pytest](https://docs.pytest.org/en/latest/) for contract testing.

To run linters, checkers and tests:

```Zsh
% uv run poe release
```

To run tests with logging, do:

```Zsh
% uv run pytest -m integration -- --log-cli-level=DEBUG
```
