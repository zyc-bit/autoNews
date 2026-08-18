# autoNews 工作流可视化

一天一轮 `autonews run`,从抓取到落库的端到端流程。下面三张 Mermaid 图分别描述:
**① 端到端主流程(含三条分支路径)**、**② 六阶段多智能体管线的数据流**、**③ 信源抓取拓扑**。

> 预览方式:GitHub / GitLab 直接渲染;VS Code 装 "Markdown Preview Mermaid Support" 插件即可。

## 图例

| 形状 | 含义 |
|------|------|
| `[ 矩形 ]` | 处理节点(函数 / 阶段) |
| `[[ 双框 ]]` | 信息载体(在节点间传递的数据结构) |
| `{ 菱形 }` | 分支判断 |
| `subgraph` | 阶段分组 / 逻辑边界 |

---

## ① 端到端主流程

`run_news_workflow`(`src/autonews/pipeline/workflow.py:96`)编排全程。三条路径:**默认(完整 AI)**、**`--no-ai`(确定性打分)**、**`--dry-run`(样例数据)**。

```mermaid
%%{init: {'theme':'default'}}%%
flowchart TD
    CLI["autonews run<br/>cli.py:27"] --> LOAD["加载 settings / topics / sources<br/>cli.py:42-47"]
    LOAD --> WF["run_news_workflow<br/>workflow.py:96"]
    WF --> INIT["init_db + load_seen_keys<br/>初始化 SQLite / 加载历史去重键<br/>workflow.py:113-115"]
    INIT --> BRANCH{"运行模式?"}

    BRANCH -->|"--dry-run"| SAMPLE["sample_records()<br/>样例数据,跳过 HTTP 与管线<br/>workflow.py:35"]
    BRANCH -->|"正常抓取"| FETCH["fetch_all_sources<br/>并行抓取信源"]

    FETCH --> GATE{"记录数与信源成功率<br/>达到发布门槛?"}
    GATE -->|"否"| STOP(["停止发布 / 非零退出<br/>保留上一正式版本"])
    GATE -->|"是"| RECORDS[["list SourceRecord<br/>原始记录 + 逐源健康统计"]]

    RECORDS --> MODE{"use_ai ?"}
    MODE -->|"默认 (AI)"| SOFT["score_and_dedupe(soft=True)<br/>软预筛,保留边缘条目<br/>scoring.py:182"]
    MODE -->|"--no-ai"| HARD["score_and_dedupe(soft=False)<br/>min_score 硬阈值过滤<br/>scoring.py:182"]

    SOFT --> CAND[["list CandidateItem<br/>候选 (≤ triage_cap)"]]
    CAND --> PIPE["run_pipeline<br/>六阶段多智能体管线<br/>openai_agents.py:433"]
    PIPE --> RESULT[["PipelineResult<br/>items / brief_zh / themes / stage_stats"]]
    RESULT --> EXPLORE["pick_explore_items<br/>从软预筛未入选池随机取探索位<br/>标 explore=true（仅 AI 路径）"]

    HARD --> ITEMS2[["list CandidateItem<br/>入选信号"]]

    SAMPLE --> RENDER
    ITEMS2 --> RENDER
    EXPLORE --> RENDER["render_report → Markdown<br/>render.py"]

    RENDER --> RUN[["NewsRun<br/>id / items / markdown / brief_zh / metadata"]]
    RUN --> SAVE["save_items + write_run_files + save_run<br/>SQLite + reports/ 文件"]
    SAVE --> LDB["save_run_localdb<br/>写本地业务库（唯一数据底座）<br/>upsert runs/items + 替换当日 edition_items"]
    LDB --> MAINT["反馈闭环维护<br/>maybe_update_profiles<br/>（失败仅记日志）"]
    MAINT --> DONE(["完成"])
    LDB -->|"失败"| FAIL(["持久化失败状态 / 非零退出"])
```

用户提交的非受信 URL 会逐跳校验公网地址，并在连接时固定到已校验 IP 以防 DNS rebinding。这类请求与全文抓取会绕过 `AUTO_NEWS_HTTP_PROXY` 直连；公共 `sources.yaml` 配置源仍可正常使用代理。

---

## ② 六阶段多智能体管线

`OpenAINewsOrchestrator.run_pipeline`(`src/autonews/agents/openai_agents.py:433`)。每阶段并发 + 超时 + 单点失败回退(`_run_structured`,`openai_agents.py:178`);`CandidateItem` 作为贯穿对象被各阶段**逐步富集**(写回 `title_zh` / `key_points` / `body_zh` 等)。

```mermaid
%%{init: {'theme':'default'}}%%
flowchart TD
    IN[["list CandidateItem<br/>软预筛候选"]] --> T

    subgraph S1["① triage 初筛"]
        T["分块并行语义初筛 (chunk=12)<br/>openai_agents.py:208"]
    end
    T --> TV[["dict id→TriageVerdict<br/>keep / importance / category"]]
    TV --> RANK["按 importance + score 排序<br/>arXiv 软比例上限 + 不足回填"]

    RANK --> C
    subgraph S2["② cluster 跨源聚合"]
        C["合并同一事件的多源报道<br/>arXiv/官方优先为主源<br/>openai_agents.py:259"]
    end
    C --> PRIM[["list CandidateItem 独立信号<br/>去重 + 合并 evidence_urls"]]

    PRIM --> E
    subgraph EN["enrich 富文本 (httpx, 非 LLM)"]
        E["抓原文全文供 grounding<br/>openai_agents.py:494"]
    end
    E --> FT[["dict id→fulltext"]]

    PRIM --> A
    FT --> A
    subgraph S3["③ analyst 精读"]
        A["逐条并行结构化分析<br/>openai_agents.py:289"]
    end
    A --> NOTES[["dict id→AnalystOutput<br/>title_zh / summary_zh / key_points<br/>confidence / caveats → 回写 item"]]

    NOTES --> W
    FT --> W
    subgraph S45["④ writer + ⑤ reviewer (全部最终入选条目,串成对)"]
        W["writer: 写中文深度解读<br/>openai_agents.py:323"] --> R["reviewer: 事实核查,臆造则修订<br/>openai_agents.py:358"]
    end
    R --> BODY[["dict id→body_zh<br/>→ 回写 item.body_zh"]]

    PRIM --> ED
    BODY --> ED
    subgraph S6["⑥ editor 导读"]
        ED["当日导读 + 主题 + 推荐阅读顺序<br/>openai_agents.py:392"]
    end
    ED --> DIGEST[["DigestOutput<br/>brief_zh / themes<br/>selected_item_ids / risk_flags"]]

    DIGEST --> OUT[["PipelineResult<br/>items 按 selected_item_ids 重排"]]
```

**两条贯穿的约束提示词**:`SYSTEM_PROMPT`(中文行文,技术术语保留英文)与 `GROUNDING_PROMPT`(严禁编造),见 `openai_agents.py:44` 与 `:55`。

---

## ③ 信源抓取拓扑

`fetch_all_sources`(`src/autonews/pipeline/fetchers.py:534`),信号量并发上限 10;OpenAlex / Semantic Scholar 限流严格,用 `strict_lock` **串行 + 1.1s 礼貌间隔**避免 429。

```mermaid
%%{init: {'theme':'default'}}%%
flowchart LR
    FETCH["fetch_all_sources<br/>Semaphore=10<br/>fetchers.py:534"]

    subgraph ACAD["学术 API — 仅对 academic_search=True 的主题"]
        ARX["arXiv API<br/>fetchers.py:353"]
        OA["OpenAlex<br/>串行 + 礼貌间隔<br/>fetchers.py:377"]
        SS["Semantic Scholar<br/>串行 + 礼貌间隔<br/>fetchers.py:434"]
    end

    subgraph CFG["config/sources.yaml 配置源"]
        RSS["RSS / 微信公众号桥接<br/>fetchers.py:205"]
        HF["HF Daily Papers<br/>fetchers.py:225"]
        ANT["Anthropic News 网页<br/>fetchers.py:336"]
    end

    FETCH --> ACAD
    FETCH --> CFG
    ACAD --> OUT[["FetchResult<br/>records + SourceStat 健康统计"]]
    CFG --> OUT
    OUT --> RETRY["每源重试 (_run_with_retry)<br/>失败不影响整轮<br/>fetchers.py:512"]
```

---

## ④ 反馈闭环（个人画像 + 信源健康摘要）

网页端反馈（👍/👎/点击/收藏）经 FastAPI 写入本地业务库，驱动两层进化：
**个人画像**（EMA topic 权重；写入后参加下一次完整个人版生成，legacy/未物化路径即时重排）与**信源健康摘要**（每日 run 聚合全员反馈生成，随当日报告 metadata 持久化，仅供开发者参考，不自动回流打分）。撤销或互换赞踩会按仍然存在的反馈重放 EMA，避免不可逆回滚残留。

```mermaid
%%{init: {'theme':'default'}}%%
flowchart TD
    USER["用户反馈<br/>👍 / 👎 / 点击 / 收藏 / 评论"] --> API["FastAPI /api/*<br/>webapi.py"]
    API --> FB[("feedback / favorites / comments")]
    API --> EMA["personalize.apply_feedback<br/>按条目 topic_ids 归因<br/>EMA: w ← 0.8·w + 0.2·signal<br/>like=+1.0 · click=+0.3 · dislike=−1.0"]
    EMA --> W[("user_topic_weights")]
    W --> PERSONAL["每日完整个人版<br/>48h 候选池 · 0.6·全局分 + 0.4·画像分<br/>配额保底入选 · 头版前 4 按个人分提升"]

    SUB["具体源订阅<br/>canonical_sources + user_sources"] --> UNION["全员 URL 并集<br/>公平轮询 + 全局预算<br/>每源只抓一次"]
    QUERY["会议/期刊/自然语言方向<br/>user_interest_subscriptions"] --> QUNION["query_hash 去重 + 全局预算<br/>公共池始终本地匹配<br/>+ 学术 API / 通用 Web Search"]
    UNION --> PERSONAL
    QUNION --> PERSONAL
    PERSONAL --> ABUDGET["全员唯一非公共条目<br/>公平轮询 + analyst 总预算"]
    ABUDGET -->|"预算内：analyst 中文摘要"| UE[("user_editions / user_edition_items<br/>完整个人 30 条")]
    ABUDGET -->|"预算外：保留原始候选"| UE

    RUN["每日 run"] --> GA["build_source_health_digest<br/>按 source 聚合全员 like/dislike<br/>Wilson 下界 + 降权/好评提示<br/>≥3 个用户且 ≥10 条才给提示"]
    FB --> GA
    GA --> ADJ["run.metadata.source_health<br/>随当日报告持久化"]
    ADJ --> SCORE["开发者人工参考<br/>调整 sources.yaml 的 weight<br/>不再自动回流打分"]

    RUN --> PROF["maybe_update_profiles<br/>≥20 条新反馈 → LLM 生成<br/>100–200 字中文画像文本"]
    FB --> PROF
    PROF --> PT[("users.profile_text")]
    PT --> SHOW["GET /api/profile/me<br/>画像可解释展示"]

    EXPLORE2["探索位：每日随机追加低分条目<br/>防反馈收敛死"] -.-> USER
```

---

## 关键可调参数(`.env`)

| 变量 | 作用 |
|------|------|
| `AUTO_NEWS_TRIAGE_CAP` | 进入管线的候选上限(软预筛后) |
| `AUTO_NEWS_MAX_ARXIV_RATIO` | 直接 arXiv 来源最终入选软比例上限(默认 0.4,候选不足时回填) |
| `AUTO_NEWS_AGENT_CONCURRENCY` | 各阶段智能体并发上限 |
| `AUTO_NEWS_HTTP_PROXY` | 启用被墙的境外源 |
| `AUTO_NEWS_LOCAL_WEB_DB` | 本地业务库路径(默认 `.runtime/autonews_web.sqlite3`) |
| `AUTO_NEWS_WEB_EXPLORE_SLOTS` | 每日探索位条数(默认 2,0 关闭;仅 AI 管线路径生效) |
| `AUTO_NEWS_PERSONAL_SOURCES_PER_USER` | 每人最多生效的具体个人源(默认 10) |
| `AUTO_NEWS_PERSONAL_DAILY_LIMIT` | 完整个人日报目标条数(默认 30) |
| `AUTO_NEWS_PERSONAL_CANDIDATE_LOOKBACK_HOURS` | 个人推荐候选最小回溯窗口(默认 48h；不改变公共日报 `--since`) |
| `AUTO_NEWS_PERSONAL_CORE_SLOTS` | 公共重要内容保底入选数(默认 8，不固定占据榜首) |
| `AUTO_NEWS_PERSONAL_EXPLICIT_SLOTS` | 具体源/保存检索保留位(默认 9) |
| `AUTO_NEWS_PERSONAL_EXPLORE_SLOTS` | 个人版探索位(默认 3) |
| `AUTO_NEWS_PERSONAL_QUERY_LIMIT` | 每个唯一检索、每个 provider 的回收上限(默认 10) |
| `AUTO_NEWS_PERSONAL_QUERY_CONCURRENCY` | 去重后的外部保存检索并发上限(默认 4，provider 自身节流仍生效) |
| `AUTO_NEWS_PERSONAL_QUERIES_PER_USER` | 每位用户参与当次并集的保存检索上限(默认 10) |
| `AUTO_NEWS_PERSONAL_GLOBAL_SOURCE_LIMIT` | 每次 run 的全员去重个人源抓取预算(默认 500，0 关闭) |
| `AUTO_NEWS_PERSONAL_GLOBAL_QUERY_LIMIT` | 每次 run 的全员去重外部检索预算(默认 200，0 关闭；仍做本地匹配) |
| `AUTO_NEWS_PERSONAL_GLOBAL_ANALYSIS_LIMIT` | 每次 run 的全员唯一非公共条目 analyst 总预算(默认 500，0 跳过 AI；原始条目仍入个人版) |
| `AUTO_NEWS_GENERAL_SEARCH_PROVIDER` | 普通方向外部检索器：`auto/brave/openai/gdelt/off` |
| `BRAVE_SEARCH_API_KEY` | Brave News Search 密钥；`auto` 模式优先使用 |
| `OPENAI_WEB_SEARCH_API_KEY` | 独立的官方 OpenAI hosted web search 密钥 |
| `OPENAI_WEB_SEARCH_MODEL` | OpenAI Web Search 模型(默认 `gpt-5.6-luna`) |
| `AUTO_NEWS_WEB_STATIC_DIR` | FastAPI 托管的前端静态产物目录(默认 `web/out`) |
