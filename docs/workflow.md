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

`run_news_workflow`(`src/autonews/workflow.py:96`)编排全程。三条路径:**默认(完整 AI)**、**`--no-ai`(确定性打分)**、**`--dry-run`(样例数据)**。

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

    HARD --> ITEMS2[["list CandidateItem<br/>入选信号"]]

    SAMPLE --> RENDER
    ITEMS2 --> RENDER
    RESULT --> RENDER["render_report → Markdown<br/>render.py"]

    RENDER --> RUN[["NewsRun<br/>id / items / markdown / brief_zh / metadata"]]
    RUN --> SAVE["save_items + write_run_files + save_run<br/>SQLite + reports/ 文件<br/>workflow.py:197-200"]
    SAVE --> SUPA{"Supabase 已配置?"}
    SUPA -->|"是"| SYNC["replace_daily_edition RPC<br/>事务内替换 run + edition_items"]
    SUPA -->|"否"| DONE(["完成"])
    SYNC -->|"成功"| DONE
    SYNC -->|"失败"| FAIL(["持久化失败状态 / 非零退出"])
```

---

## ② 六阶段多智能体管线

`OpenAINewsOrchestrator.run_pipeline`(`src/autonews/openai_agents.py:433`)。每阶段并发 + 超时 + 单点失败回退(`_run_structured`,`openai_agents.py:178`);`CandidateItem` 作为贯穿对象被各阶段**逐步富集**(写回 `title_zh` / `key_points` / `body_zh` 等)。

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

`fetch_all_sources`(`src/autonews/fetchers.py:534`),信号量并发上限 10;OpenAlex / Semantic Scholar 限流严格,用 `strict_lock` **串行 + 1.1s 礼貌间隔**避免 429。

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

## 关键可调参数(`.env`)

| 变量 | 作用 |
|------|------|
| `AUTO_NEWS_TRIAGE_CAP` | 进入管线的候选上限(软预筛后) |
| `AUTO_NEWS_MAX_ARXIV_RATIO` | 直接 arXiv 来源最终入选软比例上限(默认 0.4,候选不足时回填) |
| `AUTO_NEWS_AGENT_CONCURRENCY` | 各阶段智能体并发上限 |
| `AUTO_NEWS_HTTP_PROXY` | 启用被墙的境外源 |
| `AUTO_NEWS_SUPABASE_EXTENDED` | 是否同步扩展字段到 Supabase |
