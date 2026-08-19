# autoNews Web

Next.js (App Router) 前端，**静态导出 + 客户端取数**：`npm run build` 产出纯静态站（`out/`），
由本机后端 **FastAPI 与 `/api` 同源托管**（同一进程服务静态产物与 JSON 接口）。
浏览器全部数据走同源 `/api/*`（身份用 HttpOnly cookie `autonews_token`，fetch 带
`credentials: "same-origin"`），不再直连任何云数据库。

## 功能

- 每日速递、历史信号游标分页、领域筛选、详情阅读（同前）
- 姓名 + 密码登录；历史免密账号首次登录时确认并设置密码
- 👍/👎 反馈、⭐ 收藏（服务端存储）、原文打开/详情展开追踪、条目评论区
- `/board` 我要发帖（公开浏览；登录后发帖、定向回复与管理本人内容），支持通知直达、分享深链和最新/热门排序
- 「全局 / 我的专属内容」排序切换（personal 排序按个人画像重排，头版前 4 同样生效，需登录）
- `/profile` 个人画像页：统计、偏好画像文本、主题权重、最近反馈、**上传/删除头像**
- 自定义头像：浏览器侧居中裁方 + 256×256 + WebP 归一化后上传；每人一张，上传即覆盖

## 构建并部署（内网）

Node.js 为用户态安装（不在系统 PATH），每个 shell 先导出：

```bash
export PATH="$HOME/tools/node-current/bin:$PATH"
cd web
npm ci                  # 使用 npm 官方 registry；legacy-peer-deps 由 .npmrc 提供
npm run build           # 产物在 out/
```

把 `out/` 交给后端 FastAPI 托管（后端按 SPA fallback 服务该目录，见根 README），
同事访问 **http://10.1.52.95:8000** 即可。前端代码更新 = 重新 build 一次，无需重启后端
（静态文件按请求读取）；数据更新（流水线每日写入）无需任何前端操作。

## 本地开发

```bash
export PATH="$HOME/tools/node-current/bin:$PATH"
cd web
npm ci
npm run dev             # http://localhost:3000
```

`next dev` 与后端不同源时，在 `.env.local` 设置（可选，默认同源留空）：

```
NEXT_PUBLIC_API_BASE=http://10.1.52.95:8000
```

注意跨源调试时浏览器不会带 HttpOnly cookie（`credentials: "same-origin"`），
登录相关功能需在同源部署下验证。

## 页面

- `/` — 每日速递、信号列表（全局/我的专属内容）、领域筛选、收藏、详情 + 反馈/评论
- `/board` — 我要发帖（公开浏览；登录后发帖、定向回复与管理本人内容；通知直达、分享深链、最新/热门排序与游标翻页）
- `/profile` — 个人画像（画像用原文去重点击、近 30 天打开/展开、偏好文本、主题权重、最近反馈）+ 头像上传入口

## 数据层约定

- `lib/api.ts`：唯一后端访问层，DTO 类型与后端 API 契约逐字段对齐（camelCase）。
- `lib/queries.ts`：组件侧查询函数，把契约字段映射为前端视图模型（snake_case）。
- `lib/user.tsx`：身份 / 收藏 / 反馈的 React context（`app/layout.tsx` 挂载）。
  `applyAvatarVersion` 让上传/删除头像后顶栏与画像页就地同步，不必重拉 `/api/me`。
  原文打开和详情展开使用 keepalive 上报；登录态尚在恢复时仍尝试依 cookie 记录，
  已确认匿名时跳过，异常会写入浏览器控制台而不阻断阅读。
- `lib/avatarImage.ts`：头像的浏览器侧归一化（EXIF 方向修正 → 居中裁方 →
  256×256 → WebP，不支持时退化 JPEG 并铺白底）。这是控制服务器空间的主要手段。
- `components/UserAvatar.tsx`：全站唯一头像组件，有版本号渲染同源 `<img>`、
  否则渲染昵称首字徽章，加载失败自动回落。头像 URL 由 `lib/api.ts` 的
  `avatarUrl()` 依 `API_BASE` 拼出，**不能**走 `RemoteImage` 的 `safeRemoteImageUrl`
  （那个校验要求绝对 https 且拒绝字面 IP，会拒掉同源 `/api` 地址）。
- 已读状态仍在浏览器 localStorage（`autonews.read.v1`）；旧本地收藏键
  `autonews.starred.v1` 在首次登录时一次性合并上传后删除。
