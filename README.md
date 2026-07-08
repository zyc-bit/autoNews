# autoNews

`autoNews` builds an academic-first frontier brief for AI4S, AGI, scientific discovery, and superintelligent computing. It fetches public research/news sources, deduplicates and scores candidates, optionally verifies and synthesizes them, then writes Markdown plus structured JSON history.

## Setup

```bash
uv sync
cp .env.example .env
```

Fill `.env` with the OpenAI-compatible credentials for this project:

```bash
OPENAI_API_KEY=...
OPENAI_BASE_URL=https://...
OPENAI_MODEL=gpt-5.5
```

The workflow only reads OpenAI credentials from the project root `.env`. It temporarily isolates inherited `OPENAI_*` shell variables so runs use the project-local configuration. `OPENAI_BASE_URL` is normalized to end with `/v1` when passed to the OpenAI Agents SDK.

### Supabase (optional)

To mirror each day's brief into Supabase for the website, apply `supabase/schema.sql` once in the Supabase SQL Editor, then add to `.env`:

```bash
SUPABASE_URL=https://<project>.supabase.co
SUPABASE_SERVICE_ROLE_KEY=...
```

When both are set, every non-dry `run` upserts the run plus its items into the `runs` and `items` tables. The `service_role` key bypasses RLS and must stay server-side only. Without these variables the workflow behaves exactly as before.

## Usage

```bash
uv run autonews sources validate
uv run autonews run --since 24h --limit 30
uv run autonews run --dry-run
uv run autonews report --date 2026-06-25
```

`--dry-run` uses deterministic sample records and skips synthesis plus external HTTP. `sources validate --live` performs live network checks for configured sources.
