# autoNews Web

Next.js (App Router) 前端，读取 Supabase 的 `runs` / `items` 表展示每日前沿 brief。
本阶段为**只读展示**；登录 / 评论 / 收藏在后续阶段加入。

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

> anon key 受 RLS 保护，可安全暴露给浏览器。service_role key 只给后端 Python 用，**绝不能**放进前端。

## 页面

- `/` — 最新一天的 brief + 条目
- `/daily/[date]` — 指定日期（如 `/daily/2026-06-26`）
- `/archive` — 历史日期列表

数据每天更新一次，页面用 ISR（`revalidate = 600`）。

## 部署到 Vercel

1. 把仓库推到 GitHub，在 Vercel New Project 导入。
2. **Root Directory** 设为 `web`（monorepo，前端在子目录）。
3. 环境变量加 `NEXT_PUBLIC_SUPABASE_URL` 和 `NEXT_PUBLIC_SUPABASE_ANON_KEY`。
4. Deploy。

Vercel 默认用官方 npm 源（海外，不受国内干扰），`.npmrc` 里的淘宝镜像只影响本地；如需在 Vercel 也忽略 peer 冲突，保留 `legacy-peer-deps=true` 即可。
