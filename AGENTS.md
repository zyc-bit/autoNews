# autoNews

Academic-first daily brief: a Python pipeline plus an intranet web app. Backend is FastAPI + local SQLite; frontend is Next.js App Router exported to static files and served by the same FastAPI process.

## Environment

- Use the project-local `.venv` for all Python work. Install and test with `uv`; do not rely on global site-packages.
- Install/sync deps with `uv sync --frozen`.
- Pipeline credentials come only from the repo-root `.env`. Inject them into SDK clients; do not mutate process-global `OPENAI_*` for concurrent runs.
- All model generation uses the Responses API (`POST /v1/responses`). A Chat Completions-only gateway is not compatible.
- Secret-bearing `.env` files should be `chmod 600`. Never print key/token values in replies, logs, or commits.

## Layout

- `src/autonews/` — Python package. `cli.py` stays at the root; FastAPI lives in `web/`, shared utilities in `core/`, SQLite in `db/`, agent SDK wrappers in `agents/`, and fetch/score/render in `pipeline/`. `webapi.py` is a thin shim for `uvicorn autonews.webapi:app`.
- `tests/` — pytest, nested to match those modules. `conftest.py` stays at `tests/`. `pythonpath` is `src`; asyncio mode is auto.
- `web/` — Next.js static frontend (`lib/api.ts` stays the browser access layer; other helpers live under `lib/{admin,auth,brief,shared}` and UI under `components/{admin,auth,board,brief,ui}`). Build output is `web/out`.
- `config/sources.yaml`, `config/topics.yaml` — public sources and topic taxonomy.
- `reports/` — generated daily artifacts. Do not hand-edit production reports unless asked.
- `.runtime/` — local SQLite, PIDs, and web logs. Not source.

## Commands

```bash
uv sync --frozen
uv run autonews sources validate --live
uv run autonews run --since 24h --limit 30
uv run autonews run --dry-run
uv run autonews cleanup
.venv/bin/python -m pytest
cd web && npm ci && npm run typecheck && npm run build
scripts/run_web.sh
```

After backend changes, restart the web process with `setsid -f scripts/run_web.sh` after stopping the old PID in `.runtime/web.pid`. After frontend changes, rebuild `web/out`; FastAPI reads the static files on request, but a hard refresh is needed if the browser cached old assets.

## Conventions

- Keep edits scoped to the request. Match existing comment and naming style.
- Python 3.11+; prefer `from __future__ import annotations`.
- `web/lib/api.ts` is the only browser access layer. Keep DTOs aligned with FastAPI contracts (camelCase on the wire).
- Do not add third-party analytics or other outbound browser beacons. Page views stay first-party via `/api/analytics/page-view`.
- Keep the existing intranet UI. Do not restyle pages unless the user asks for a visual change.
- UI/state changes need end-to-end verification, not just a screenshot. If a browser is unavailable, say what was verified another way.
- User-submitted URLs are untrusted: stay on the existing SSRF / no-app-proxy path.
- Prefer adding or updating tests in `tests/` for backend behavior you change.
