-- autoNews × Supabase 初始化 schema
-- 在 Supabase Dashboard → SQL Editor 整段粘贴执行即可。
-- 脚本幂等：可重复运行（建表用 if not exists，策略先 drop 再 create）。
--
-- 角色约定：
--   * 后端 Python 写入用 service_role key —— 自动绕过 RLS，因此 runs/items
--     不需要任何写策略；前端拿不到 service_role，也就写不进 runs/items。
--   * 前端用 anon key（未登录）/ authenticated（登录后）—— 受下面 RLS 约束。

-- =====================================================================
-- 1. runs：一天一份报告（report_date 既是主键也是前端路由 key，如 /daily/2026-06-25）
-- =====================================================================
create table if not exists public.runs (
  report_date      date primary key,                       -- = Python report_date(run)，UTC 日期
  run_id           text not null,                          -- = NewsRun.id (stable_hash)，保留可追溯
  generated_at     timestamptz not null default now(),     -- = NewsRun.generated_at
  since            text,                                   -- = NewsRun.since（如 "24h"）
  item_limit       int,                                    -- = NewsRun.limit（limit 是 SQL 保留字，改名）
  dry_run          boolean not null default false,
  topics           text[] not null default '{}',
  summary_markdown text,                                   -- = NewsRun.markdown（当日正文）
  metadata         jsonb not null default '{}'::jsonb,     -- = NewsRun.metadata
  created_at       timestamptz not null default now()
);

-- =====================================================================
-- 2. items：当天候选条目（映射 CandidateItem）
-- =====================================================================
create table if not exists public.items (
  id            text primary key,                          -- = CandidateItem.id (stable_hash from url)
  report_date   date not null references public.runs(report_date) on delete cascade,
  rank          int,                                       -- 当天展示顺序（写入端按已排序 list 填 0,1,2…）
  title         text not null,
  summary       text,
  url           text not null,
  source        text,
  source_type   text,                                      -- rss / arxiv …
  published_at  timestamptz,
  authors       text[] not null default '{}',
  doi           text,
  arxiv_id      text,
  topic_ids     text[] not null default '{}',
  evidence_urls text[] not null default '{}',              -- 可追溯证据链
  reasons       text[] not null default '{}',
  risk_flags    text[] not null default '{}',
  title_zh      text,                                       -- 中文化标题
  summary_zh    text,                                       -- 中文化摘要
  category      text,                                       -- 研究/产品/观点/政策/行业/其他
  body_zh       text,                                       -- 中文深度博客正文（Markdown）
  score         jsonb  not null default '{}'::jsonb,        -- 完整 ScoreBreakdown
  total_score   numeric,                                   -- = score.total，冗余单列便于排序/筛选
  created_at    timestamptz not null default now()
);

create index if not exists items_report_date_idx on public.items (report_date);
create index if not exists items_total_score_idx on public.items (total_score desc);

-- 为已存在的表补充中文化列（幂等；新建表时上面的 create table 已含这些列）
alter table public.items add column if not exists title_zh   text;
alter table public.items add column if not exists summary_zh text;
alter table public.items add column if not exists body_zh    text;
alter table public.items add column if not exists category   text;

-- 多智能体管线新增列：analyst 要点/置信度与 editor 当日导读。
-- 应用后，把 .env 的 AUTO_NEWS_SUPABASE_EXTENDED 置 1，写入端才会填这些专用列；
-- 在此之前导读仍通过 runs.metadata->>'brief_zh'（jsonb）传给前端。
alter table public.items add column if not exists key_points          text[] not null default '{}';
alter table public.items add column if not exists analysis_confidence text;
alter table public.runs  add column if not exists brief_zh            text;

-- =====================================================================
-- 3. comments：评论挂在具体 item 上
-- =====================================================================
create table if not exists public.comments (
  id          uuid primary key default gen_random_uuid(),
  item_id     text not null references public.items(id) on delete cascade,
  user_id     uuid not null references auth.users(id) on delete cascade,
  body        text not null check (char_length(body) between 1 and 4000),
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

create index if not exists comments_item_id_idx on public.comments (item_id, created_at desc);
create index if not exists comments_user_id_idx on public.comments (user_id);

-- =====================================================================
-- 4. favorites：用户收藏（复合主键防重复）
-- =====================================================================
create table if not exists public.favorites (
  user_id     uuid not null references auth.users(id) on delete cascade,
  item_id     text not null references public.items(id) on delete cascade,
  created_at  timestamptz not null default now(),
  primary key (user_id, item_id)
);

create index if not exists favorites_item_id_idx on public.favorites (item_id);

-- =====================================================================
-- comments.updated_at 自动维护
-- =====================================================================
create or replace function public.set_updated_at()
returns trigger language plpgsql as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists comments_set_updated_at on public.comments;
create trigger comments_set_updated_at
  before update on public.comments
  for each row execute function public.set_updated_at();

-- =====================================================================
-- 表级授权（RLS 在此之上再做行级过滤）
-- =====================================================================
grant select                         on public.runs       to anon, authenticated;
grant select                         on public.items      to anon, authenticated;
grant select                         on public.comments   to anon, authenticated;
grant insert, update, delete         on public.comments   to authenticated;
grant select, insert, delete         on public.favorites  to authenticated;

-- =====================================================================
-- RLS 策略
-- =====================================================================
alter table public.runs      enable row level security;
alter table public.items     enable row level security;
alter table public.comments  enable row level security;
alter table public.favorites enable row level security;

-- runs / items：公开只读（不建写策略 → 只有 service_role 能写）
drop policy if exists "runs public read" on public.runs;
create policy "runs public read" on public.runs
  for select using (true);

drop policy if exists "items public read" on public.items;
create policy "items public read" on public.items
  for select using (true);

-- comments：人人可读，登录用户只能增删改自己的
drop policy if exists "comments public read" on public.comments;
create policy "comments public read" on public.comments
  for select using (true);

drop policy if exists "comments insert own" on public.comments;
create policy "comments insert own" on public.comments
  for insert with check (auth.uid() = user_id);

drop policy if exists "comments update own" on public.comments;
create policy "comments update own" on public.comments
  for update using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "comments delete own" on public.comments;
create policy "comments delete own" on public.comments
  for delete using (auth.uid() = user_id);

-- favorites：用户只能看/增/删自己的
drop policy if exists "favorites select own" on public.favorites;
create policy "favorites select own" on public.favorites
  for select using (auth.uid() = user_id);

drop policy if exists "favorites insert own" on public.favorites;
create policy "favorites insert own" on public.favorites
  for insert with check (auth.uid() = user_id);

drop policy if exists "favorites delete own" on public.favorites;
create policy "favorites delete own" on public.favorites
  for delete using (auth.uid() = user_id);

-- =====================================================================
-- 公开的收藏计数 RPC
-- favorites 的 RLS 是「只看自己的」，前端拿不到某条 item 的总收藏数。
-- 用 security definer 函数只返回计数，不暴露是谁收藏的。
-- =====================================================================
create or replace function public.item_favorite_count(p_item_id text)
returns integer
language sql
security definer
set search_path = public
stable
as $$
  select count(*)::int from public.favorites where item_id = p_item_id;
$$;

grant execute on function public.item_favorite_count(text) to anon, authenticated;
