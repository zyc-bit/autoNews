# autoNews

`autoNews` builds an academic-first frontier brief for AI4S, AGI, scientific discovery, superintelligent computing, and frontier-lab/industry moves. It fetches public research/news sources (learned papers, official lab blogs, Chinese tech media / WeChat 公众号 via RSS bridges), soft-prescreens candidates, then runs a **multi-agent pipeline** that triages, de-duplicates across sources, reads the original full text, writes grounded Chinese deep-dives, fact-checks them, and composes a daily editor's note — before writing Markdown plus structured JSON history and (optionally) mirroring to Supabase.

## 多智能体管线

每天一轮 `run` 分为六个阶段（详见 `src/autonews/openai_agents.py`），每阶段都并行多个智能体、带超时与失败回退：

1. **triage** — 分块并行初筛：语义判断相关性/重要性，弥补纯关键词的不足。
2. **cluster** — 跨源聚合：把同一论文/事件的多源报道合并去重（如 arXiv 论文 + 中文媒体报道）。
3. **analyst** — 逐条精读：结合抓取的**原文全文**产出结构化中文摘要（标题/摘要/要点/分类/置信度）。
4. **writer** — 为高优先级条目撰写深度解读博客（强 grounding）。
5. **reviewer** — 逐条事实核查：对照原文核对，发现臆造则修订。
6. **editor** — 生成当日导读、主题与推荐阅读顺序。

关键行为可用 `.env` 调参：`AUTO_NEWS_TRIAGE_CAP`、`AUTO_NEWS_DEEP_DIVE_LIMIT`、`AUTO_NEWS_AGENT_CONCURRENCY`（见 `.env.example`）。`--no-ai` 跳过整条管线，走确定性关键词打分。

## Setup

Python commands in this repository should use the project-local `.venv` environment. Keep
dependency installation and test execution inside `.venv` so local runs do not depend on global
Python packages.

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

The latest `schema.sql` adds `runs.brief_zh` and `items.key_points` / `items.analysis_confidence`. These stay **unwritten** until you set `AUTO_NEWS_SUPABASE_EXTENDED=1` (after applying the migration), so an un-migrated database keeps syncing. Until then the daily 导读 still reaches the frontend via `runs.metadata->>'brief_zh'`.

## 信息源

源在 `config/sources.yaml`，字段 `source_type` / `language` / `weight` / `enabled`：学术论文（arXiv RSS+API、OpenAlex、Semantic Scholar、Hugging Face Daily Papers）、实验室官方博客、科学新闻、英文行业观察、中文科技媒体，以及**微信公众号（经 RSS 桥接）**。被墙的境外源默认 `enabled: false`，配置 `AUTO_NEWS_HTTP_PROXY` 后可启用。公众号接入见 **[docs/wechat-sources.md](docs/wechat-sources.md)**。

## Usage

```bash
uv run autonews sources validate --live   # 检查每个源的可达性
uv run autonews run --since 24h --limit 30
uv run autonews run --dry-run
uv run autonews report --date 2026-06-25
.venv/bin/python -m pytest               # 使用项目本地虚拟环境运行测试
```

`--dry-run` uses deterministic sample records and skips the pipeline plus external HTTP. `sources validate --live` performs live network checks for the **enabled** sources.
