# autoNews Web

Next.js (App Router) 前端，采用**静态导出 + 客户端取数**：`npm run build` 产出纯静态站
(`out/`)，浏览器用 Supabase anon key 直接读 `runs` / `items` 展示。好处是数据实时
(每次访问拉最新)、且**数据更新无需重新部署**。

本阶段为只读展示；登录 / 评论 / 收藏在后续阶段加入。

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

## 构建静态站

```bash
npm run build      # 产物在 web/out/
```

## 部署到 Cloudflare Pages

1. 注册 / 登录 <https://dash.cloudflare.com>（邮箱即可，风控通常比 Vercel 宽松）。
2. **Workers & Pages → Create → Pages → Connect to Git**，授权 GitHub 并选 `autoNews` 仓库。
3. 构建设置：
   - **Root directory (path)**：`web`
   - **Framework preset**：`Next.js (Static HTML Export)`（或 None）
   - **Build command**：`npm run build`
   - **Build output directory**：`out`
4. **Environment variables**（Production 与 Preview 都加）：
   - `NEXT_PUBLIC_SUPABASE_URL`
   - `NEXT_PUBLIC_SUPABASE_ANON_KEY`
   - 可选 `NODE_VERSION` = `20`
5. **Save and Deploy** → 得到 `https://autonews-xxx.pages.dev`。

push 到 `master` 时 Cloudflare 自动重新构建；**数据更新不需重新构建**（客户端实时拉）。

## 页面

- `/` — 最新一天 brief + 条目
- `/daily?date=2026-06-26` — 指定日期
- `/archive` — 历史日期列表
