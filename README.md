# autoNews

`autoNews` builds an academic-first frontier brief for AI4S, AGI, scientific discovery, Earth system models (ESM), AI-HPC convergence, quantum computing, and frontier-lab/industry moves. It fetches public research/news sources (learned papers, official lab blogs, Chinese tech media / WeChat 公众号 via RSS bridges), soft-prescreens candidates, then runs a **multi-agent pipeline** that triages, de-duplicates across sources, reads the original full text, writes grounded Chinese deep-dives, fact-checks them, and composes a daily editor's note — before writing Markdown plus structured JSON history and mirroring into the local SQLite business database that backs the intranet web app (see 内网部署 below).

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
OPENAI_MODEL=kimi-k3
AUTO_NEWS_AGENT_REASONING_EFFORT=max
```

The workflow only reads OpenAI credentials from the project root `.env` and injects them directly into each SDK provider, so concurrent runs do not mutate process-global `OPENAI_*` variables. `OPENAI_BASE_URL` is normalized to end with `/v1`. HTTPS is recommended, but trusted internal gateways may use plain HTTP; the workflow emits a warning without blocking the run. On POSIX systems, secret-bearing `.env` files with group/other access produce a warning by default; run `chmod 600 .env`, or set `AUTO_NEWS_ENV_PERMISSION_POLICY=strict` to make unsafe permissions fatal.

For `kimi-k3`, the pipeline explicitly sends the Chat Completions top-level field
`reasoning_effort: "max"`; if the environment setting is omitted, `kimi-k3` still defaults to
`max` in the pipeline. Kimi's API itself also defaults K3 to `max`, so making it explicit locks the
quality setting rather than changing the provider's current default. Use
`AUTO_NEWS_AGENT_REASONING_EFFORT=low|high|max` to override it. The completion budget defaults to
16,000 tokens (including reasoning tokens) and can be changed with
`AUTO_NEWS_AGENT_MAX_TOKENS`. See Kimi's [Thinking Effort documentation](https://platform.kimi.com/docs/guide/use-thinking-effort).

### 内网部署（SQLite + FastAPI，推荐）

内网版本以**本地 SQLite 业务库**为唯一数据底座（默认 `.runtime/autonews_web.sqlite3`，可用 `AUTO_NEWS_LOCAL_WEB_DB` 覆盖，WAL 模式），日报、用户、反馈、画像都存这一个文件。每个非 dry-run 的 `run` 在本地落盘后自动写入该库（幂等：同日重跑整体替换当日 edition），无需任何额外配置。

Web 服务由 FastAPI 提供（`uvicorn autonews.webapi:app`，`0.0.0.0:8000`）：`/api/*` 输出日报/条目/登录/反馈/收藏/评论/画像 JSON（昵称登录、cookie 记住身份），其余路径托管 `web/out` 的 Next.js 静态产物（SPA fallback，`/_next/` 长缓存；目录可用 `AUTO_NEWS_WEB_STATIC_DIR` 覆盖）。同事们直接访问 `http://<内网 IP>:8000`。

```bash
# 构建前端静态产物（Node 环境准备好之后，在 web/ 下执行一次）
cd web && npm ci && npm run build && cd ..

# 启动 web 服务（已在运行则跳过；日志 .runtime/logs/web-YYYYMMDD.log）
scripts/run_web.sh

# 重启后自动拉起：执行一次 `crontab -e` 粘贴下面这行
# @reboot /home/autonews/autonews/scripts/run_web.sh
```

反馈闭环：用户的 👍/👎/点击写入 `feedback` 表后按条目 topic 做 EMA 归因（`user_topic_weights`，λ=0.2，like=+1.0 / click=+0.3 / dislike=−1.0），网页端「为我推荐」按 `0.6·全局分 + 0.4·画像分` 重排最新日报（冷启动按反馈数向全局分收缩）；每日 run 聚合全员 like/dislike 生成信源健康摘要（随当日报告 metadata 的 `source_health` 字段持久化，含 Wilson 下界与降权提示，仅供开发者参考，不再自动回流打分），开发者据此人工调整 sources.yaml 的 weight；并为积累 ≥20 条新反馈的用户生成 LLM 画像文本。每日报告末尾还会随机追加 `AUTO_NEWS_WEB_EXPLORE_SLOTS` 条「探索」条目（低于常规入选线，防止反馈收敛死，0 关闭）。

用户主动订阅：网页端「＋ 添加信息源」是引导式表单（公众号 / 网站·博客 / 会议·期刊 / 其他方向，可选长期或临时 7 天），后端 agent 即时分析并回复用户——网站类链接立即校验可达性后激活，公众号类需 RSS 桥接待接入（pending），会议/方向类则一次性提升该用户相关主题权重。个人信息源只影响本人的「为我推荐」（带「我的订阅」角标），不进全局日报：每日 run 为每个用户抓取其个人源（仅 AI 管线、非 dry-run），上限由 `AUTO_NEWS_PERSONAL_SOURCES_PER_USER`（默认 10）与 `AUTO_NEWS_PERSONAL_ITEMS_PER_USER`（默认 3）控制，个人条目走 analyst 中文摘要但不进 writer 深度解读。定位上，全局日报是开发者维护的基线（初始状态），个人反馈与个人订阅都只作用于个人视图。

### 飞书多维表格（可选）

配置 Base token 和目标数据表 ID 后，每次非 dry-run 的日报会在本地 Markdown、JSON 与 SQLite 保存成功，并且 Wiki 子文档发布成功后，通过 `lark-cli` 幂等同步到飞书。同步以 `autonews:YYYY-MM-DD` 为业务键：当天没有记录时创建，已有一条时按 `record_id` 更新，发现重复记录时停止并报错。Base 只保存子文档链接，不再保存体积庞大的 Markdown 正文；Wiki 发布失败时会跳过 Base，避免生成缺少链接却标记为已同步的记录。

```bash
lark-cli auth login --scope "base:app:read base:record:read base:record:create base:record:update"
```

在 `.env` 中配置：

```bash
AUTO_NEWS_LARK_BASE_TOKEN=<base token>
AUTO_NEWS_LARK_TABLE_ID=<tbl...>
AUTO_NEWS_LARK_CLI_BIN=/absolute/path/to/lark-cli
AUTO_NEWS_LARK_IDENTITY=user
AUTO_NEWS_LARK_TIMEZONE=Asia/Singapore
```

目标表应包含：`文本`、`同步键`、`报告日期`、`生成时间`、`Run ID`、`条目数`、`今日导读`、URL 样式的 `文档链接`、`同步状态`。`今日导读` 以适合飞书消息的 Markdown 写入，依次包含总综述、全部关注领域的当日速览，以及前 5 篇精选文章；每个领域保留全局排名靠前的 2 条，当日没有入选信息时会明确标注。飞书子进程会单独移除 HTTP/HTTPS/ALL proxy 环境变量，不影响抓取流程继续使用 `AUTO_NEWS_HTTP_PROXY`。失败后可直接从本地 JSON 补同步，无需重新抓取或调用 AI；若本地报告尚无 Wiki URL，先补发布 Wiki，再补同步 Base：

```bash
uv run autonews sync-lark-wiki --date 2026-07-10
uv run autonews sync-lark --date 2026-07-10
```

### 飞书知识库日报（可选）

配置一个父 Wiki 文档后，每次非 dry-run 日报会把最终 `NewsRun.markdown`
发布为它的直接子文档，标题固定为 `每日前沿速递 - YYYY-MM-DD`。同一天重跑时
会精确查找并覆盖原子文档，不会重复创建。父文档会自动补充一次飞书原生的
“子页面列表”块，之后每天新增的子文档标题会自动成为可点击导航。

先为当前用户授权创建、读取 Wiki 子节点及读写文档：

```bash
lark-cli auth login --scope "wiki:node:create wiki:node:retrieve docx:document:readonly docx:document:write_only"
```

在 `.env` 中配置完整父文档 URL；该功能可以不依赖 Base 单独启用：

```bash
AUTO_NEWS_LARK_WIKI_PARENT_URL=https://tenant.feishu.cn/wiki/<parent-node-token>
AUTO_NEWS_LARK_CLI_BIN=/absolute/path/to/lark-cli
AUTO_NEWS_LARK_IDENTITY=user
AUTO_NEWS_LARK_TIMEOUT=300
```

Wiki 发布发生在本地文件落盘之后、Base 同步之前。任一外部 sink
失败不会阻止其余 sink 尝试，但任务最终会返回非零状态并把错误写入本地 JSON。
失败后可以从本地历史幂等补发布，无需重新抓取或调用 AI：

```bash
uv run autonews sync-lark-wiki --date 2026-07-10
```

## 信息源

源在 `config/sources.yaml`，字段 `source_type` / `language` / `weight` / `enabled`：学术论文（arXiv RSS+API、OpenAlex、Semantic Scholar、Hugging Face Daily Papers）、实验室官方博客、科学新闻、英文行业观察、中文科技媒体，以及**微信公众号（经 RSS 桥接）**。被墙的境外源默认 `enabled: false`，配置 `AUTO_NEWS_HTTP_PROXY` 后可让信源抓取与原文 enrichment 共用代理。公众号接入见 **[docs/wechat-sources.md](docs/wechat-sources.md)**。

## Usage

```bash
uv run autonews sources validate --live   # 检查每个源的可达性
uv run autonews run --since 24h --limit 30
uv run autonews run --dry-run
uv run autonews report --date 2026-06-25
uv run autonews sync-lark --date 2026-07-10
uv run autonews sync-lark-wiki --date 2026-07-10
scripts/run_web.sh                          # 启动内网 web 服务（FastAPI :8000）
.venv/bin/python -m pytest               # 使用项目本地虚拟环境运行测试
```

`--dry-run` uses deterministic sample records and skips the pipeline plus external HTTP. `sources validate --live` performs live network checks for the **enabled** sources.

Timeouts are deliberately generous for slow models, proxies, and large daily editions. The
defaults are: source requests 45s, full-text extraction 60s, AI calls 360-600s (a 4x multiplier
over each stage's baseline), each Lark command 300s, and the cron wrapper 12h.
They can be adjusted independently with `AUTO_NEWS_FETCH_TIMEOUT`,
`AUTO_NEWS_ENRICH_TIMEOUT`, `AUTO_NEWS_AGENT_TIMEOUT_MULTIPLIER`,
and `AUTO_NEWS_LARK_TIMEOUT` in `.env`.
`AUTONEWS_TIMEOUT` belongs to the shell/cron environment rather than `.env`; the wrapper defaults
to 43200 seconds and force-kills a process that ignores `TERM` for another 60 seconds.

Production runs stop before writing or syncing when they collect fewer than `AUTO_NEWS_MIN_RECORDS` records or when the successful-source ratio falls below `AUTO_NEWS_MIN_SOURCE_SUCCESS_RATIO`.
