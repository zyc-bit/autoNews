# 接入微信公众号作为信息源

微信公众号没有官方 RSS，正文也不在开放网络上，必须经**桥接服务**把公众号文章转成 RSS/Atom，
再作为一个 `source_type: wechat` 的源交给 autoNews 抓取。本文给出三条主流路径的现状、部署方式、
风险，以及「能绕过公众号、直接抓官网 RSS」的备选清单。

> autoNews 侧已就绪：`config/sources.yaml` 里预置了三条 `source_type: wechat`、`enabled: false`
> 的占位源（新智元/机器之心/量子位智库）。部署好桥接后，把生成的 feed URL 填进 `url` 并置
> `enabled: true` 即可。`wechat` 源默认语言 `zh`，抓取时会走全文正文抽取（`enrich.py`）补足 grounding。

## 方案对比（2025–2026）

| 方案 | 可用性 | 原理 | 无人值守 | 封号风险 |
|---|---|---|---|---|
| **wewe-rss** | ✅ 活跃、推荐 | 用一个「微信读书」账号读取你在读书里关注的公众号 | 好（内置定时刷新） | 中（用的是微信读书账号，非微信本体） |
| **wechat2rss** | ✅ 活跃（自建开源，托管版部分收费） | 解析公众号 biz + 有效 key | 中（key 需定期更新） | 中低 |
| **RSSHub 微信路由** | ⚠️ 多数失效/不稳 | 依赖搜狗微信等第三方镜像 | 差 | 低（但常抓不到） |

**结论**：跑在 Linux 服务器上、想稳定拿到 5–20 个 AI 公众号每日更新、且尽量无人值守——
**首选自建 wewe-rss**（配一个专用「微信读书」小号）；能用官网 RSS 的公众号（见文末）就直接用官网 RSS，
减少对桥接的依赖。wechat2rss 作为备选。RSSHub 的 `/wechat/*` 路由不要指望。

---

## 方案一：wewe-rss（推荐）

仓库：`github.com/cooderl/wewe-rss`。核心是拿一个**微信读书**账号（不是微信本体，风险更低），
把要追的公众号先在「微信读书」App 里搜索并关注，wewe-rss 定时同步成 RSS/Atom/JSON。

### Docker Compose 部署

```yaml
# docker-compose.yml
services:
  wewe-rss:
    image: cooderl/wewe-rss:latest        # ARM 机器用 cooderl/wewe-rss-arm:latest
    container_name: wewe-rss
    restart: unless-stopped
    ports:
      - "4000:4000"
    environment:
      # 访问后台/接口的口令，务必改成自己的强随机串
      AUTH_CODE: "change-me-please"
      # feed 输出：'fulltext' 输出全文（推荐，配合 autoNews 的 grounding）
      FEED_MODE: "fulltext"
      # 限速，防止账号被判异常（每分钟请求数）
      MAX_REQUEST_PER_MINUTE: "60"
      # 定时刷新（cron，示例每 2 小时一次）
      CRON_EXPRESSION: "0 */2 * * *"
      # 对外可访问的地址（生成 feed 链接用）
      SERVER_ORIGIN_URL: "http://127.0.0.1:4000"
      # 默认用内置 sqlite；要用 postgres/mysql 就填 DATABASE_URL
      # DATABASE_URL: "postgresql://user:pass@db:5432/weweRss?schema=public"
    volumes:
      - ./data:/app/data                  # sqlite 与登录态持久化
```

```bash
docker compose up -d
# 打开 http://<服务器>:4000 ，输入 AUTH_CODE 登录后台
# 「账号管理」里扫码登录一个微信读书账号 → 「公众号源」里添加要追的公众号
```

### 拿 feed URL 填进 autoNews

后台每个公众号会给出订阅链接，形如：

```
http://127.0.0.1:4000/feeds/<公众号ID>.atom      # Atom（推荐）
http://127.0.0.1:4000/feeds/<公众号ID>.rss        # RSS
http://127.0.0.1:4000/feeds/all.atom              # 全部合并
```

把它填进 `config/sources.yaml`：

```yaml
  - name: 新智元（公众号）
    url: http://127.0.0.1:4000/feeds/MP_WXS_xxxxxxxx.atom
    source_type: wechat
    language: zh
    weight: 0.85
    enabled: true
```

### 风险与建议
- **用专用小号**：登录的微信读书账号建议是专门注册的小号，不要用主微信绑定的读书账号。
- **限速**：`MAX_REQUEST_PER_MINUTE` 别调太高；刷新频率 2–4 小时一次足够日报使用。
- **持久化登录态**：挂载 `./data`，避免容器重启后要重新扫码。
- 若 autoNews 与 wewe-rss 不在同一台机器/容器网络，把 `127.0.0.1` 换成可达地址，并注意 `trust_env=False`
  下 autoNews 不走系统代理，内网直连即可。

---

## 方案二：wechat2rss（备选）

仓库：`github.com/ttttmr/Wechat2RSS`；托管版 `wechat2rss.xlab.app`（部分功能/订阅收费）。
自建开源版可用，但接入一个公众号通常需要该号的 `biz` 以及一个**有效的 key**（key 会过期，需定期更新，
自动化程度不如 wewe-rss）。适合已经有稳定取 key 流程、或只追少量高价值公众号的场景。

自建后 feed 形如 `http://<host>:<port>/feed/<biz>.xml`，同样以 `source_type: wechat` 填入即可。

---

## 方案三：RSSHub（多数失效，不推荐单独用）

RSSHub 的微信相关路由（`/wechat/*`、搜狗微信 `/sogou/*` 等）在 2025–2026 大多因微信封锁而**不稳定或失效**，
需要挂第三方中转服务，无法无人值守稳定运行。可作为临时补充，但不要作为主力。

---

## 备选：能绕过公众号、直接抓官网 RSS 的 AI 媒体

很多 AI 公众号的内容会同步到官网，官网 RSS 更稳、无封号风险，能用就优先用（下列为本项目从服务器直连**实测**结果）：

| 媒体 | 官网 RSS | 实测 |
|---|---|---|
| 量子位 | `https://www.qbitai.com/feed` | ✅ 可用（已在 sources.yaml 启用） |
| InfoQ 中国 | `https://www.infoq.cn/feed` | ✅ 可用 |
| 36氪 | `https://36kr.com/feed` | ✅ 可用 |
| 钛媒体 | `https://www.tmtpost.com/rss.xml` | ✅ 可用 |
| Solidot | `https://www.solidot.org/index.rss` | ✅ 可用 |
| 机器之心 | `https://www.jiqizhixin.com/rss` | ⚠️ 本机常超时/空 feed，建议走 wewe-rss |
| 新智元 | —（无稳定官网 RSS） | ❌ 建议走 wewe-rss |

> 官网 RSS 的摘要经常很短（如量子位只有一两句）。autoNews 的 `enrich.py` 会在精读阶段抓取文章 URL 的
> 全文正文补足 grounding，因此即使 RSS 摘要短也不影响深度解读质量。
