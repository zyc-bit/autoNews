# autoNews

`autoNews` builds an academic-first frontier brief for AI4S, AGI, scientific discovery, and superintelligent computing. It fetches public research/news sources, deduplicates and scores candidates, optionally asks Claude Agent SDK to verify and synthesize, then writes Markdown plus structured JSON history.

## Setup

```bash
uv sync
cp .env.example .env
```

Fill `.env` with the Anthropic-compatible credentials for this project:

```bash
ANTHROPIC_API_KEY=...
ANTHROPIC_BASE_URL=https://...
ANTHROPIC_MODEL=sonnet
```

The workflow only reads Claude credentials from the project root `.env`. It creates an isolated `.runtime/claude-config` directory and passes that as `CLAUDE_CONFIG_DIR` to the Claude subprocess.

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

`--dry-run` uses deterministic sample records and skips Claude plus external HTTP. `sources validate --live` performs live network checks for configured RSS feeds.
