# autoNews

`autoNews` builds an academic-first frontier brief for AI4S, AGI, scientific discovery, superintelligent computing, and frontier-lab/industry moves. It fetches public research/news sources (learned papers, official lab blogs, Chinese tech media / WeChat 公众号 via RSS bridges), soft-prescreens candidates, then runs a **multi-agent pipeline** that triages, de-duplicates across sources, reads the original full text, writes grounded Chinese deep-dives, fact-checks them, and composes a daily editor's note — before writing Markdown plus structured JSON history and (optionally) mirroring to Supabase.

## 多智能体管线

每天一轮 `run` 分为六个阶段（详见 `src/autonews/openai_agents.py`），每阶段都并行多个智能体、带超时与失败回退：

1. **triage** — 分块并行初筛：语义判断相关性/重要性，弥补纯关键词的不足。
2. **cluster** — 跨源聚合：把同一论文/事件的多源报道合并去重（如 arXiv 论文 + 中文媒体报道）。
3. **analyst** — 逐条精读：结合抓取的**原文全文**产出结构化中文摘要（标题/摘要/要点/分类/置信度）。
4. **writer** — 为每条最终入选内容撰写深度解读博客（强 grounding）。
5. **reviewer** — 逐条事实核查：对照原文核对，发现臆造则修订。
6. **editor** — 生成当日导读、主题与推荐阅读顺序。

关键行为可用 `.env` 调参：`AUTO_NEWS_TRIAGE_CAP`、`AUTO_NEWS_AGENT_CONCURRENCY`、`AUTO_NEWS_MAX_ARXIV_RATIO`（见 `.env.example`）。后者默认 `0.4`，对直接 arXiv 来源实施软比例上限：优先保留排序靠前的高价值论文，有足够其他来源时提升多样性，其他来源不足时仍用 arXiv 回填满日报；HF Daily Papers 等独立精选源不计入该比例。最终入选网站的每条内容都会进入 writer/reviewer；`--no-ai` 跳过整条管线，走确定性关键词打分并应用同一来源多样性策略。

## Setup

Python commands in this repository should use the project-local `.venv` environment. Keep
dependency installation and test execution inside `.venv` so local runs do not depend on global
Python packages.

```bash
uv sync --frozen
cp .env.example .env
```

Fill `.env` with the OpenAI-compatible credentials for this project:

```bash
OPENAI_API_KEY=...
OPENAI_BASE_URL=https://...
OPENAI_MODEL=gpt-5.5
```

The workflow only reads OpenAI credentials from the project root `.env` and injects them directly into each SDK provider, so concurrent runs do not mutate process-global `OPENAI_*` variables. `OPENAI_BASE_URL` is normalized to end with `/v1`. HTTPS is recommended, but trusted internal gateways may use plain HTTP; the workflow emits a warning without blocking the run. On POSIX systems, secret-bearing `.env` files with group/other access produce a warning by default; run `chmod 600 .env`, or set `AUTO_NEWS_ENV_PERMISSION_POLICY=strict` to make unsafe permissions fatal.

### Supabase (optional)

To mirror each day's brief into Supabase for the website, apply `supabase/schema.sql` once in the Supabase SQL Editor, then add to `.env`:

```bash
SUPABASE_URL=https://<project>.supabase.co
SUPABASE_SERVICE_ROLE_KEY=...
```

When both are set, every non-dry `run` calls the `replace_daily_edition` RPC once. The database transaction upserts the dated `runs` row and canonical `items`, then replaces that day's `edition_items` membership and rank list. This preserves an item appearing on multiple days and removes stale membership after same-day reruns. Existing installations must re-apply the idempotent `schema.sql` before deploying this writer. The `service_role` key must stay server-side only. Without these variables the workflow behaves exactly as before.

The upgrade backfills the one date still present in each legacy `items` row. To reconstruct older cross-day membership that the legacy schema already overwrote, re-run `autonews sync --date YYYY-MM-DD` for each retained local report.

The latest `schema.sql` adds `runs.brief_zh` and `items.key_points` / `items.analysis_confidence`. These stay **unwritten** until you set `AUTO_NEWS_SUPABASE_EXTENDED=1` (after applying the migration), so an un-migrated database keeps syncing. Until then the daily 导读 still reaches the frontend via `runs.metadata->>'brief_zh'`.

## 信息源

源在 `config/sources.yaml`，字段 `source_type` / `language` / `weight` / `enabled`：学术论文（arXiv RSS+API、OpenAlex、Semantic Scholar、Hugging Face Daily Papers）、实验室官方博客、科学新闻、英文行业观察、中文科技媒体，以及**微信公众号（经 RSS 桥接）**。被墙的境外源默认 `enabled: false`，配置 `AUTO_NEWS_HTTP_PROXY` 后可让信源抓取与原文 enrichment 共用代理。公众号接入见 **[docs/wechat-sources.md](docs/wechat-sources.md)**。

## Usage

```bash
uv run autonews sources validate --live   # 检查每个源的可达性
uv run autonews run --since 24h --limit 30
uv run autonews run --dry-run
uv run autonews report --date 2026-06-25
.venv/bin/python -m pytest               # 使用项目本地虚拟环境运行测试
```

`--dry-run` uses deterministic sample records and skips the pipeline plus external HTTP. `sources validate --live` performs live network checks for the **enabled** sources.

Production runs stop before writing or syncing when they collect fewer than `AUTO_NEWS_MIN_RECORDS` records or when the successful-source ratio falls below `AUTO_NEWS_MIN_SOURCE_SUCCESS_RATIO`. Supabase sync failures are persisted locally and return a non-zero exit status so cron/CI can alert instead of reporting a false success.
