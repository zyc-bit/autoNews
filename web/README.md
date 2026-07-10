# autoNews Web

Next.js (App Router) 前端，采用**静态导出 + 客户端取数**：`npm run build` 产出纯静态站
(`out/`)，浏览器用 Supabase anon key 直接读 `runs` / `edition_items` / `items` 展示。好处是数据实时
(每次访问拉最新)、且**数据更新无需重新部署**。

服务端数据为只读展示；已读状态、主题偏好和收藏保存在当前浏览器的 localStorage 中。

## 本地运行

```bash
cd web
cp .env.local.example .env.local   # 填 NEXT_PUBLIC_SUPABASE_URL + ANON_KEY
npm install                        # .npmrc 已配淘宝镜像 + legacy-peer-deps
npm run dev                        # http://localhost:3000
```

`.env.local` 两个值在 Supabase Dashboard → Settings → API：

- **Project URL** → `NEXT_PUBLIC_SUPABASE_URL`
- **anon public**（不是 service_role）→ `NEXT_PUBLIC_SUPABASE_ANON_KEY`

> anon key 受 RLS 保护，可安全暴露给浏览器；service_role 只给后端 Python，**绝不能**进前端。

## 更新前端并部署上线

线上是 Cloudflare Pages 的 **Direct Upload** 项目（**未接 Git**），项目名 `autonews`，
生产域名 <https://autonews-315.pages.dev>。**push 到 GitHub 不会触发部署** —— 每次改了
前端代码，都要本地构建后用 `wrangler` 手动上传。

### 前置（一次性）

```bash
cd web
npm install                        # .npmrc 已配淘宝镜像 + legacy-peer-deps
cp .env.local.example .env.local   # 填 NEXT_PUBLIC_SUPABASE_URL / ANON_KEY（构建时内联进产物）
npx wrangler login                 # 浏览器授权一次；或改用 CLOUDFLARE_API_TOKEN 环境变量
```

### 每次更新 → 上线（两步）

```bash
cd web
npm run build                                                    # 产物在 out/
npx wrangler pages deploy out --project-name autonews --branch master
```

- `--branch master` 对应项目的生产分支，会更新生产域名 `autonews-315.pages.dev`。
- 部署完成后 wrangler 打印本次快照 URL（形如 `https://<hash>.autonews-315.pages.dev`）。
- 页面没变化多半是浏览器缓存了旧 HTML，硬刷新 `Ctrl+Shift+R` 即可。

> 只有**代码**更新需要重新部署；**数据**更新（后端每天写入 Supabase）无需部署，前端访问时实时拉取。

### （可选）把代码 push 到 GitHub

不驱动部署，仅作版本记录 / 备份：

```bash
git add -A && git commit -m "描述本次改动" && git push origin master
```

### （可选）改成 push 自动部署

想省掉手动 wrangler，可在 CF Dashboard → 该 Pages 项目 → **Connect to Git** 关联
`zyc-bit/autoNews`，构建设置：

- **Root directory (path)**：`web`
- **Framework preset**：`Next.js (Static HTML Export)`（或 None）
- **Build command**：`npm run build`
- **Build output directory**：`out`
- **Environment variables**（Production 与 Preview 都加）：`NEXT_PUBLIC_SUPABASE_URL`、
  `NEXT_PUBLIC_SUPABASE_ANON_KEY`（可选 `NODE_VERSION` = `24`）

接好后 push 到 `master` 即自动构建部署。

## 页面

- `/` — 每日速递、历史信号分页、领域筛选、收藏与详情阅读

当前静态导出只提供首页；项目尚未实现 `/daily` 或 `/archive` 路由。
