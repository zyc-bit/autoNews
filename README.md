# autoNews

`autoNews` builds an academic-first frontier brief for AI4S, AGI, scientific discovery, Earth system models (ESM), AI-HPC convergence, quantum computing, world models / 世界模型, and frontier-lab/industry moves. It fetches public research/news sources (learned papers, official lab blogs, Chinese tech media / WeChat 公众号 via RSS bridges), soft-prescreens candidates, then runs a **multi-agent pipeline** that triages, de-duplicates across sources, reads the original full text, writes grounded Chinese deep-dives, fact-checks them, and composes a daily editor's note — before writing Markdown plus structured JSON history and mirroring into the local SQLite business database that backs the intranet web app (see 内网部署 below).

## 多智能体管线

每天一轮 `run` 分为六个阶段（详见 `src/autonews/agents/openai_agents.py`），每阶段都并行多个智能体、带超时与失败回退：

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

All model generation uses the Responses API, including the six-stage Agents pipeline, profile
generation, subscription analysis, and hosted web search. The configured service must therefore
implement `POST /v1/responses`; a gateway that only supports Chat Completions is not compatible.

For `kimi-k3`, the pipeline explicitly sends the Responses API setting
`reasoning.effort: "max"`; if the environment setting is omitted, `kimi-k3` still defaults to
`max` in the pipeline. Kimi's API itself also defaults K3 to `max`, so making it explicit locks the
quality setting rather than changing the provider's current default. Use
`AUTO_NEWS_AGENT_REASONING_EFFORT=low|high|max` to override it. The completion budget defaults to
16,000 tokens (including reasoning tokens) and can be changed with
`AUTO_NEWS_AGENT_MAX_TOKENS`. See Kimi's [Thinking Effort documentation](https://platform.kimi.com/docs/guide/use-thinking-effort).

### 内网部署（SQLite + FastAPI，推荐）

内网版本以**本地 SQLite 业务库**为唯一数据底座（默认 `.runtime/autonews_web.sqlite3`，可用 `AUTO_NEWS_LOCAL_WEB_DB` 覆盖，WAL 模式），日报、用户、反馈、画像都存这一个文件。每个非 dry-run 的 `run` 在本地落盘后自动写入该库（幂等：同日重跑整体替换当日 edition），无需任何额外配置。

Web 服务由 FastAPI 提供（`uvicorn autonews.webapi:app`，`0.0.0.0:8000`）：`/api/*` 输出日报/条目/登录/反馈/收藏/评论/我要发帖/画像 JSON（姓名 + 密码登录、HttpOnly cookie 记住身份）并托管用户头像字节，其余路径托管 `web/out` 的 Next.js 静态产物（SPA fallback，`/_next/` 长缓存；目录可用 `AUTO_NEWS_WEB_STATIC_DIR` 覆盖）。`/board` 为「我要发帖」：公开浏览帖子与回复，登录后可发帖、回复指定成员、管理本人内容，并通过信箱提醒和主题深链回到讨论；数据持久化在同一 SQLite 业务库。删除用户时会同时删除其独立主题、其在其他主题下的回复，以及其主题下的整条回复串。开发环境可以直接访问 `http://<内网 IP>:8000`；正式让用户输入密码前必须在可信反向代理上启用 HTTPS，避免口令在网络中明文传输。

页面访问统计同样完全走本站的一方接口，不加载第三方分析脚本。浏览器在首屏、客户端
路由变化，以及标签页闲置超过 30 分钟后重新可见时向 `/api/analytics/page-view` 上报
一次页面路径；登录只把当前匿名 session 归到该账号，不额外增加 PV。`eventId` 让重试
保持幂等，`/admin` 不计入读者访问。`PV` 是成功落库的页面访问事件数，`UV` 是自然日
内去重后的已登录用户或匿名浏览器数，`session` 由 30 分钟滑动续期的 HttpOnly cookie
划分。匿名浏览器另有一个有效期一年的随机 HttpOnly visitor cookie；数据库只保存这些
随机标识的 SHA-256 摘要，不保存 cookie 明文、IP、User-Agent 或 URL 查询串。事件时刻
以 UTC 保存，管理面板默认按 `Asia/Shanghai` 自然日汇总，可用
`AUTO_NEWS_ANALYTICS_TIMEZONE` 设置其他 IANA 时区。旧版本没有可靠的页面事件、身份和
逐请求时间，历史访问量无法从访问日志准确回补；PV/UV/session 会从新版本上线后开始
积累。

已登记姓名可以直接创建新账号：贺泽宇、马振翔、周元桢、李恒杰、杨振宇、付蓉、仇嘉伟。首次登录会要求再次确认密码，然后才创建会话。名单外姓名会进入 `/admin` 的「用户注册待审核」队列，此时不保存提交的密码、不创建账号、不下发登录 cookie；管理员通过后会创建待设密账号，申请人再次输入同名并确认密码即可登录。重复提交同一份待审申请不会产生重复记录。同一连接来源 IP 累计被管理员拒绝 3 次后，系统不再接收该 IP 后续的新名单外申请；在第 3 次拒绝前已入队的申请仍可审核，已有账号登录和白名单直接注册不受影响。拒绝记录会立即脱敏姓名，仅持久保留执行限额所需的 IP、状态与时间。

拒绝限额使用 Web 服务实际看到的 peer IP，不相信请求方自行传入的 `X-Forwarded-For`。如果部署在反向代理或共享 NAT 后，需先正确配置可信代理的客户地址传递，否则多名用户可能共用同一限额。此限制只作用于新账号：升级前已存在但不在名单内的历史账号仍可继续登录；一旦管理员删除，该姓名需重新申请。姓名白名单和人工审核只限制可用账号名，密码负责后续登录认证。

升级时，已有用户的 `password_hash` 保持为空；用户下一次登录输入并确认的新密码会以 Argon2id 独立加盐哈希保存，同时轮换原登录 token，使免密阶段签发的旧 cookie 全部失效。两个客户端并发首次设密时只有第一个密码能够生效。普通密码登录按“来源 IP + 姓名”记录连续失败，第 5 次失败后开始指数退避。在 POSIX 主机上，数据库及 SQLite WAL/SHM 文件会在初始化时收紧为 `0600`。普通历史账号的这一次自助认领仍沿用原有“受信内网 + 姓名”的信任前提：项目没有邮箱、手机号或 SSO 可用于额外核验，任何知道姓名的人都可能抢先认领。因此升级后应尽快通知用户完成设密；面向不互信用户部署时，应改用企业 SSO/OIDC 或一次性激活码，由服务端把认证主体映射到 `user_id`。

```bash
# 构建前端静态产物（Node 环境准备好之后，在 web/ 下执行一次）
cd web && npm ci && npm run build && cd ..

# 启动 web 服务（已在运行则跳过；日志 .runtime/logs/web-YYYYMMDD.log）
scripts/run_web.sh

# 重启后自动拉起：执行一次 `crontab -e` 粘贴下面这行
# @reboot /home/autonews/autonews/scripts/run_web.sh
```

#### 修改代码后的重启

如果修改了前端，先重新生成静态产物，再重启 FastAPI：

```bash
cd /home/autonews/autonews/web
npm run build
cd ..
```

重启时先结束旧进程，再用独立会话启动。`setsid -f` 很重要：在自动化命令或某些远程终端中，直接把 `scripts/run_web.sh` 放到后台会随命令会话结束而被回收，表面上显示“启动成功”但 8000 端口很快消失。

```bash
cd /home/autonews/autonews
WEB_PID_FILE=.runtime/web.pid
if [ -f "$WEB_PID_FILE" ]; then
  WEB_PID="$(cat "$WEB_PID_FILE")"
  kill "$WEB_PID" 2>/dev/null || true
  for _ in {1..50}; do
    kill -0 "$WEB_PID" 2>/dev/null || break
    sleep 0.2
  done
  if kill -0 "$WEB_PID" 2>/dev/null; then
    echo "old web process did not stop: $WEB_PID" >&2
    exit 1
  fi
fi
setsid -f scripts/run_web.sh
sleep 3  # 等待启动；失败时查看 .runtime/logs/web-YYYYMMDD.log
curl -fsS http://127.0.0.1:8000/api/signals >/dev/null
echo "web service is ready"
```

确认 `curl` 成功后再刷新浏览器；若页面仍使用旧的前端资源，执行一次强制刷新（`Ctrl/Cmd + Shift + R`）。

每日 wrapper 在日报命令结束后会自动执行一次内容保留清理，即使日报命令返回
非零状态也不会跳过清理。默认保留最近 30 个 UTC 日历日；
严格按“超过”判断，恰好第 30 天仍保留。条目只要有任意用户的 👍 或收藏就会
永久保留，否则会从本地业务库连同公共/个人版关联、画像用的去重点击/点踩、评论、
通知和画像派生数据一起删除。原文打开与详情展开的原始事件按自身发生时间独立保留
最近 30 天，即使关联条目先被清理也不会提前丢失；删除用户则立即删除其全部事件。
页面访问原始事件独立保留最近 90 天；管理面板默认展示近 30 个站点日，单用户的
“最早/最后留存访问”仍可从 90 天原始保留期内取值。
`reports/` 的过期日报快照，以及去重库中的过期载荷和运行记录也会一并清掉。为避免
误删，自动清理要求 `AUTO_NEWS_OUTPUT_DIR` 是项目
根目录下的真实子目录，不接受项目外路径、项目根本身或符号链接。

清理也可以手工运行（无需 OpenAI 配置）：

```bash
uv run autonews cleanup                 # 默认 30 天
uv run autonews cleanup --retention-days 45
```

带参数调用 `scripts/run_daily.sh` 时仍只执行显式命令；因此
`scripts/run_daily.sh run --dry-run` 不会隐式修改历史数据。无参数的生产 cron
路径才会在日报后追加清理阶段；日报失败时最终退出码仍优先反映日报失败，清理
失败则会在日报成功时使任务失败并留在按日日志中。

站内信箱：登录用户可从首页顶栏的信箱入口查看系统公告、订阅源无更新提醒和
评论回复，支持未读角标、单条/全部已读及历史翻页。管理员可在 `/admin` 的
「消息」分区填写标题和正文，预览并二次确认后原子投递给当时所有账号；后续
新注册账号不会补收历史公告。

个人头像：在「我的画像」页点击头像即可上传，未设置时各处显示昵称首字徽章。
图片在浏览器侧归一化后才出网——居中裁方、缩到 256×256、编码为 WebP（浏览器
不支持时退化 JPEG），典型 15–40 KB。**每人只保留一张，上传新的自动覆盖旧的**：
图片存在业务库 `user_avatars` 表，`user_id` 是主键，所以这条约束由 schema 保证，
不依赖应用层记得删旧图，也不会产生孤儿文件或需要清理阶段。最坏磁盘占用因此
是「用户数 × 256 KB」，`/admin` 侧栏的「头像占用」一行可直接看到实际值。图片
随数据库备份，且不受 `npm run build` 重建 `web/out` 影响。服务端从不解码图片，
只做 header 级校验：按 magic bytes 只放行 PNG/JPEG/WebP（content-type 一律由字节
嗅探得出，不信客户端声明），拒绝 SVG（可携带脚本，且本站无 CSP）与 GIF，并按
格式头拒绝超过 2048×2048 的解压炸弹。取图路由 `/api/users/{id}/avatar` 公开且
内容寻址：`?v` 命中当前版本才下发一年 immutable 缓存，配合 ETag/304。删除账号
时头像随同一事务擦除（`PRAGMA secure_delete`）。

反馈闭环分为两层：用户的 👍/👎 与“首次打开某条原文”写入 `feedback` 表，按条目 topic 做 EMA 归因（`user_topic_weights`，λ=0.2，like=+1.0 / click=+0.3 / dislike=−1.0）；同一用户重复打开同一原文不会反复放大画像。每次原文打开与详情展开同时写入 `interaction_events`，作为近 30 天真实 PV，不参与偏好权重。首次原文事件、去重 click 和主题权重在同一事务提交；撤销或切换赞踩时按仍然存在的反馈重放，避免 EMA 残留偏差。权重参加下一次个人日报生成；尚无当日物化个人版的兼容路径会即时重排。每日 run 用 `0.6·全局分 + 0.4·画像分` 作为个人候选的基础分，再叠加明确订阅与保存检索信号，为每位用户物化完整的当日个人版。配额决定哪些内容保底入选，入选集中个人分最高的 4 条非探索内容会提升到队首，因此首页头版同样来自每位用户自己的排序；其余内容保持公共核心、明确订阅与画像填充的既有相对顺序。完全没有反馈、订阅或画像权重的冷启动用户仍保持公共版原顺序。公共日报仍采用 `--since` 指定的窗口（生产默认 24 小时），个人推荐候选则至少回溯 48 小时，可用 `AUTO_NEWS_PERSONAL_CANDIDATE_LOOKBACK_HOURS` 调整；一次抓取宽池后在内存中分流，不会为公共候选重复请求外部源。冷启动用户的明确订阅一旦命中便立即生效，无需先产生点击；订阅暂时零命中时仍保持公共版原顺序。自然语言中的「不要/排除」条件是整份个人日报的硬过滤。当前行为学习只归因到带 `topic_ids` 的条目；taxonomy 外个人条目的赞踩尚不形成 source/query 级权重。每日还会聚合全员 like/dislike 生成只供开发者参考的 `source_health`，并为积累 ≥20 条新反馈的用户生成可解释画像文本。

用户主动订阅：网页端「＋ 添加信息源」支持公众号、网站·博客、会议·期刊和其他方向，可选长期或临时 7 天。网站会自动发现 HTML 里的 RSS/Atom `alternate` 并验证可解析性；没有 feed 时，只有能实际抽取到带日期文章的静态页才生效。用户 URL 在首次校验与每日抓取时都会限制为公网 HTTP(S)，逐跳检查重定向并限制响应大小。为防 DNS rebinding，这类非受信 URL 与全文抓取不会使用应用层正向代理，并把连接固定到已校验地址；透明 TUN 可继续接管系统流量。TUN 若使用 `198.18.0.0/15` fake-IP DNS，需在 `.env` 显式设置 `AUTO_NEWS_TUN_FAKE_IP_CIDRS=198.18.0.0/15`，普通网络应留空。代码仍拒绝字面量 fake-IP、私网、回环与链路本地地址；由于 fake-IP 会隐藏域名的真实 A/AAAA，该模式同时要求受信的本机 TUN/DNS 阻断域名对私网、回环和链路本地目标的访问。公共配置源仍可选择使用 `AUTO_NEWS_HTTP_PROXY`。公众号可直接填 RSS 桥接地址，只填名称时保持 pending。会议/期刊/其他方向会被保存为结构化持续检索（含中英文检索词、正词、负词、实体、会议、语言与内容类型）：学术/会议查询 arXiv、OpenAlex 和 Semantic Scholar，普通方向通过可配置的 Brave/OpenAI Web Search 检索，未配置密钥时降级到 GDELT；使用 Brave 时需选择允许保存结果的 API 方案。每日抓取成功后，若某个有效 URL 订阅源的有效解析结果足以覆盖昨日完整自然日，且其中没有新内容，系统会给订阅者发一封带源名与日期的站内信；默认按 `Asia/Shanghai` 计算，可用 `AUTO_NEWS_MAILBOX_TIMEZONE` 设置其他 IANA 时区。抓取失败、HTTP 200 挑战页/解析异常、未分到当日全局预算、结果可能被截断，或请求/源端可见历史不足以证明完整昨日的源，都不会被报为「无更新」。

隐私边界：持续检索词会发送给所配置的学术/通用搜索服务；启用 AI 时，入选的个人源正文会发送给项目的 OpenAI-compatible analyst，画像刷新还会发送最近反馈条目的标题与主题。敏感部署应先取得用户同意：`AUTO_NEWS_GENERAL_SEARCH_PROVIDER=off` 可关闭普通方向的外部搜索，`AUTO_NEWS_PERSONAL_GLOBAL_ANALYSIS_LIMIT=0` 可关闭个人额外条目的 AI 分析，`--no-ai` 会跳过 AI 管线与画像 LLM 刷新；学术持续检索仍会调用学术 API，需移除相应订阅或在网络策略中禁用。

抓取与分发：`canonical_sources` 对公共源与所有用户个人源做全局 URL 去重，同一源多人订阅仍只抓取一次；相同的结构化检索也按 `query_hash` 每日只执行一次。每用户上限之外，还有每次 run 的全员去重外部预算（默认个人源 500、检索 200），按用户轮询分配，避免总成本随账号数无界增长；这是一套轮询/最终覆盖机制，不承诺所有超预算订阅在同一轮都发起外部请求。去重检索按 `AUTO_NEWS_PERSONAL_QUERY_CONCURRENCY` 受控并发执行（默认 4），单项失败隔离为空结果，GDELT 等 provider 自身更严格的锁与节流仍生效。未分到外部预算的保存检索仍会匹配已抓取的公共/共享候选。抓取结果跨 provider 去重后，再通过用户订阅关系 fan-out；个人条目必须属于公共日报或当前用户的个人日报才能读取，私有源候选的存储身份、源别名和推荐理由也按来源/用户关系隔离。全员唯一非公共条目的 analyst 另有默认 500 条总预算（`AUTO_NEWS_PERSONAL_GLOBAL_ANALYSIS_LIMIT`），同样按用户轮询分配；预算外条目不调用 AI，但仍以原始候选正常落库并进入个人版。默认个人版目标最多 30 条：8 条公共核心、9 条明确订阅/保存检索、3 条探索，余额由公共候选按画像填充；这些数字是入选保底配额，不是固定的头版位置，个人分最高的 4 条非探索内容会提升为头版。候选不足时不以低质量内容硬凑数量。明确订阅位在不同源/检索之间轮询，避免单一高频源垄断。历史翻页继续读取各日个人版。预算内个人条目只跑 analyst 中文摘要，不进 writer 深度解读。

### 管理员监控与内容/用户管理面板（可选）

面板供运营者查看站点与管线状态，并提供五类受限写操作：在「消息」分区预览并二次确认后向全员发送站内公告，在「用户」分区通过或拒绝名单外注册申请，在单用户详情中二次确认后清除该用户的头像（账号与其余数据不受影响，用户可随时重新上传），在单用户详情中二次确认后永久删除该账号及其关联个人数据，以及在「社区帖子」分区查看全部成员主题并二次确认后永久删除违规主题及其回复。运行监控、配置快照、文章评论和信息源请求等其余内容仍然只读，不能在面板中改配置、单独删文章评论或批准/驳回信息源请求。入口是 `/admin`；普通用户的导航不展示，管理员用户可从头像菜单进入。

开启方式是在 `.env` 里配置一个至少 16 字符的共享口令后重启 web 服务；`/admin` 页面属于前端静态产物，首次启用还需要重新构建一次 `web/out`：

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"   # 生成口令，写入 .env 的 AUTO_NEWS_ADMIN_TOKEN
cd web && npm run build && cd ..                               # /admin 页面随静态产物一起产出
scripts/run_web.sh                                             # 重启 web 服务后生效
```

`AUTO_NEWS_ADMIN_TOKEN` 留空或不配置时面板整体关闭：所有 `/api/admin/*` 返回 404 而不是 401/403，连「这个部署有没有管理面板」都不暴露，`/admin` 页面本身只显示未启用。口令短于 16 字符会在启动时抛 `ConfigError`。该键已计入敏感配置项，因此 `.env` 对 group/other 可读时会触发既有的权限告警（`AUTO_NEWS_ENV_PERMISSION_POLICY=strict` 时直接拒绝启动），配置后请 `chmod 600 .env`。

`AUTO_NEWS_ADMIN_TOKEN` 仍是面板总开关和账号恢复凭据。开启后有两种认证方式：持有 `is_admin` 标记的用户可凭自己的 `autonews_token` 直接进入；运营者也可在 `/admin` 提交共享口令，取得独立的 HttpOnly cookie `autonews_admin`。共享 cookie 的值是口令的域分隔 sha256 摘要，明文口令不进 cookie，会话有效期 12 小时。同一来源 IP 连续 5 次口令错误后开始指数退避（5s 起、上限 300s），退避期内返回 429；成功与失败都会带来源 IP 写入服务日志 `.runtime/logs/web-YYYYMMDD.log`。

普通账号使用姓名和个人密码登录。账号晋升时仍会轮换原登录 token，使晋升前可能存在的旧会话全部失效，之后管理员可使用个人密码重新登录。若一个历史管理员账号尚未设置个人密码，新浏览器不能仅凭昵称抢先设密：必须先用共享管理口令登录 `/admin`，再回首页完成个人密码确认；已有该管理员 user cookie 的浏览器也可完成这次迁移。

面板内容分三层：站点状态与全站汇总（最新日报新鲜度、近 30 个站点日缺日、SQLite 文件大小、前端静态产物是否就位、各表计数，以及逐日 PV/UV/session、注册用户访问和互动趋势）；管线与内容视图（最近 30 次 run 的抓取记录数/入选数/arXiv 比例/各阶段统计/失败信源名单/本地库落库状态、信源健康的 Wilson 下界与中文提示、热门条目、最近评论、待处理的信息源请求）；以及公告群发、社区帖子管理、注册待审队列、用户列表与单用户下钻（社区主题支持最新/热门分页、打开原帖、查看作者和永久删除，用户视图包含申请姓名、来源 IP、该 IP 已拒绝次数与通过/拒绝操作，以及历次成功登录 IP、最近访问、页面访问/活跃日/session、主题权重、LLM 画像文本、最近反馈、订阅源、保存检索、源请求、评论、个人版逐日物化情况，并可删除该用户）。本地库落库结果只存在于 `reports/` 下的最终日报 JSON——本地业务库里的 metadata 副本无法记录自身事务的结果——面板会读取磁盘报告并与库内 run 合并，磁盘上没有对应文件时标记为无本地报告。配置快照做了脱敏，只输出模型名、并发与配额等非敏感项，凡密钥类一律只给「是否已配置」的布尔值，绝不输出任何 key/token 的值。

访问统计与内容互动是两套独立口径：页面 `PV/UV/session` 回答谁访问过网站及访问了哪些页面；`原文去重` 是参与画像的用户×条目弱信号，`近30天原文打开` 与 `近30天展开` 则是不去重的内容互动 PV。管理页仍采用手动刷新，但刷新当前用户详情时会同步重取详情，并丢弃快速切换产生的过期响应。

隐私边界：面板会展示待审申请的姓名与来源 IP，以及已注册用户的登录 IP、LLM 画像文本、反馈明细、页面访问、近 30 天阅读事件与评论正文，运营者因此能看到具体某个人的网络标识与偏好数据。这沿用上文的隐私前提——受信内网部署、且已取得用户同意，不要把面板当成用户不知情的旁路。拒绝申请的姓名会立即脱敏；为执行 IP 拒绝上限，其来源 IP、状态与时间会持久保留。用户删除会同时清除登录历史、页面访问与阅读事件、已通过的注册申请和关联个人数据，且无法撤销。社区帖子删除会清除主题、全部回复及其相关站内通知，但保留作者账号和其他个人数据，同样无法撤销。用户 token、密码哈希和共享管理口令不会出现在面板响应里；密码哈希也不能替代 HTTPS、正确的数据库文件权限或面向公网场景的企业身份系统。

## 信息源

源在 `config/sources.yaml`，字段 `source_type` / `language` / `weight` / `enabled`：学术论文（arXiv RSS+API、OpenAlex、Semantic Scholar、Hugging Face Daily Papers）、实验室官方博客、科学新闻、英文行业观察、中文科技媒体，以及**微信公众号（经 RSS 桥接）**。当前境外公共源已按本机透明 TUN 的实测结果启用；仍返回挑战页或连接失败的来源保持 `enabled: false`。公共配置源也可选择 `AUTO_NEWS_HTTP_PROXY`；用户提交的 URL 与全文提取为防 DNS rebinding 不使用应用层代理，并固定已校验的地址。公众号接入见 **[docs/wechat-sources.md](docs/wechat-sources.md)**。

网页消息的代表图按“RSS Media/图片 enclosure → HF Daily Papers thumbnail →
文章页 `og:image`/`twitter:image`/正文图 → arXiv HTML Figure”尽力提取，保存的只是
无凭据 HTTPS 远程 URL，不下载到本地。前端加载失败会自动回退纯文字版式；单个图片
或信源网络失败不阻断日报。用户自行添加的非受信 Feed 不向浏览器透传任意图片 URL，
避免让内网浏览器被动访问 Feed 指定的目标。`--no-ai` 也会仅对最终入选且仍无图的条目
做一次短超时、无重试的图片元数据补充。

## Usage

```bash
uv run autonews sources validate --live   # 检查每个源的可达性
uv run autonews run --since 24h --limit 30
uv run autonews run --dry-run
uv run autonews cleanup
uv run autonews report --date 2026-06-25
scripts/run_web.sh                          # 启动内网 web 服务（FastAPI :8000）
.venv/bin/python -m pytest               # 使用项目本地虚拟环境运行测试
```

`--dry-run` uses deterministic sample records and skips the pipeline plus external HTTP. `sources validate --live` performs live network checks for the **enabled** sources.

Timeouts are deliberately generous for slow models, proxies, and large daily editions. The
defaults are: source requests 45s, full-text extraction 60s, AI calls 360-600s (a 4x multiplier
over each stage's baseline), and the cron wrapper 12h.
They can be adjusted independently with `AUTO_NEWS_FETCH_TIMEOUT`,
`AUTO_NEWS_ENRICH_TIMEOUT`, and `AUTO_NEWS_AGENT_TIMEOUT_MULTIPLIER` in `.env`.
`AUTONEWS_TIMEOUT` belongs to the shell/cron environment rather than `.env`; the wrapper defaults
to 43200 seconds and force-kills a process that ignores `TERM` for another 60 seconds.
The independent cleanup stage defaults to 600 seconds and can be adjusted with
`AUTONEWS_CLEANUP_TIMEOUT` in the shell/cron environment.

Production runs stop before writing when they collect fewer than `AUTO_NEWS_MIN_RECORDS` records or when the successful-source ratio falls below `AUTO_NEWS_MIN_SOURCE_SUCCESS_RATIO`.
