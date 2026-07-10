-- autoNews × Supabase 初始化 schema
-- 在 Supabase Dashboard → SQL Editor 整段粘贴执行即可。
-- 脚本幂等：可重复运行（建表用 if not exists，策略先 drop 再 create）。
--
-- 角色约定：
--   * 后端 Python 写入用 service_role key —— 仅调用 replace_daily_edition RPC；
--     前端拿不到 service_role，也就写不进 runs/items/edition_items。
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
-- 2. items：canonical 信号实体（映射 CandidateItem）
-- report_date/rank 暂时保留为“最近一次入选”的兼容列，供旧前端迁移期查询。
-- 完整的跨日报告归属与排序由 edition_items 保存，不能再从这两列推断历史。
-- =====================================================================
create table if not exists public.items (
  id            text primary key,                          -- = CandidateItem.id (stable_hash from url)
  report_date   date not null,                                    -- 兼容列：最近一次入选日期
  rank          int,                                       -- 兼容列：最近一次入选时的排序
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

-- 旧版把 canonical item 的生命周期绑在某一天的 run 上；移除该外键，真正的
-- 日报级级联关系只存在于 edition_items。
alter table public.items drop constraint if exists items_report_date_fkey;

-- =====================================================================
-- 3. edition_items：日报与 canonical item 的多对多关联
-- 同一个 item 可出现在多天；同日重跑由 RPC 整体替换这些关联，不留残项。
-- =====================================================================
do $migration$
begin
  -- 仅在表首次创建时回填，避免以后重跑 schema.sql 把已移除的旧关联复活。
  if to_regclass('public.edition_items') is null then
    create table public.edition_items (
      report_date date not null references public.runs(report_date) on delete cascade,
      item_id     text not null references public.items(id) on delete restrict,
      rank        int not null check (rank >= 0),
      created_at  timestamptz not null default now(),
      primary key (report_date, item_id),
      unique (report_date, rank)
    );

    insert into public.edition_items (report_date, item_id, rank)
    select report_date, id,
           (row_number() over (partition by report_date order by rank nulls last, id) - 1)::int
    from public.items;
  end if;
end;
$migration$;

create index if not exists edition_items_item_id_idx
  on public.edition_items (item_id, report_date desc);

-- =====================================================================
-- 4. comments：评论挂在 canonical item 上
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
-- 5. favorites：用户收藏（复合主键防重复）
-- =====================================================================
create table if not exists public.favorites (
  user_id     uuid not null references auth.users(id) on delete cascade,
  item_id     text not null references public.items(id) on delete cascade,
  created_at  timestamptz not null default now(),
  primary key (user_id, item_id)
);

create index if not exists favorites_item_id_idx on public.favorites (item_id);

-- =====================================================================
-- 原子发布 RPC：upsert 当日 run/canonical items，并整体替换 edition_items。
-- PostgreSQL 函数调用天然处于单个事务；任意校验或写入失败都会全部回滚。
-- =====================================================================
create or replace function public.replace_daily_edition(p_run jsonb, p_items jsonb)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_report_date date;
  v_item jsonb;
  v_rank int;
begin
  if jsonb_typeof(p_run) is distinct from 'object' then
    raise exception 'p_run must be a JSON object';
  end if;
  if jsonb_typeof(p_items) is distinct from 'array' then
    raise exception 'p_items must be a JSON array';
  end if;

  v_report_date := nullif(p_run->>'report_date', '')::date;
  if v_report_date is null or nullif(p_run->>'run_id', '') is null then
    raise exception 'p_run.report_date and p_run.run_id are required';
  end if;

  if exists (
    select 1
    from jsonb_array_elements(p_items) as entry(value)
    where jsonb_typeof(value) is distinct from 'object'
       or nullif(value->>'id', '') is null
       or nullif(value->>'title', '') is null
       or nullif(value->>'url', '') is null
       or nullif(value->>'rank', '') is null
  ) then
    raise exception 'each item requires id, title, url, and rank';
  end if;

  if exists (
    select 1
    from jsonb_array_elements(p_items) as entry(value)
    group by value->>'id'
    having count(*) > 1
  ) then
    raise exception 'p_items contains duplicate item ids';
  end if;

  if exists (
    select 1
    from jsonb_array_elements(p_items) as entry(value)
    group by (value->>'rank')::int
    having count(*) > 1
  ) then
    raise exception 'p_items contains duplicate ranks';
  end if;

  insert into public.runs as current_run (
    report_date, run_id, generated_at, since, item_limit, dry_run,
    topics, summary_markdown, metadata, brief_zh
  ) values (
    v_report_date,
    p_run->>'run_id',
    coalesce(nullif(p_run->>'generated_at', '')::timestamptz, now()),
    p_run->>'since',
    nullif(p_run->>'item_limit', '')::int,
    coalesce(nullif(p_run->>'dry_run', '')::boolean, false),
    case when jsonb_typeof(p_run->'topics') = 'array'
      then array(select jsonb_array_elements_text(p_run->'topics'))
      else '{}'::text[]
    end,
    p_run->>'summary_markdown',
    case when jsonb_typeof(p_run->'metadata') = 'object'
      then p_run->'metadata'
      else '{}'::jsonb
    end,
    p_run->>'brief_zh'
  )
  on conflict (report_date) do update set
    run_id = excluded.run_id,
    generated_at = excluded.generated_at,
    since = excluded.since,
    item_limit = excluded.item_limit,
    dry_run = excluded.dry_run,
    topics = excluded.topics,
    summary_markdown = excluded.summary_markdown,
    metadata = excluded.metadata,
    brief_zh = case
      when p_run ? 'brief_zh' then excluded.brief_zh
      else current_run.brief_zh
    end;

  -- This delete plus all following inserts are part of the same transaction.
  delete from public.edition_items where report_date = v_report_date;

  for v_item in select value from jsonb_array_elements(p_items) as entry(value)
  loop
    v_rank := (v_item->>'rank')::int;
    if v_rank < 0 then
      raise exception 'item rank must be non-negative';
    end if;
    if v_item ? 'report_date'
       and (v_item->>'report_date')::date is distinct from v_report_date then
      raise exception 'item report_date must match p_run.report_date';
    end if;

    insert into public.items as current_item (
      id, report_date, rank, title, summary, url, source, source_type,
      published_at, authors, doi, arxiv_id, topic_ids, evidence_urls,
      reasons, risk_flags, title_zh, summary_zh, category, body_zh,
      score, total_score, key_points, analysis_confidence
    ) values (
      v_item->>'id',
      v_report_date,
      v_rank,
      v_item->>'title',
      v_item->>'summary',
      v_item->>'url',
      v_item->>'source',
      v_item->>'source_type',
      nullif(v_item->>'published_at', '')::timestamptz,
      case when jsonb_typeof(v_item->'authors') = 'array'
        then array(select jsonb_array_elements_text(v_item->'authors'))
        else '{}'::text[]
      end,
      v_item->>'doi',
      v_item->>'arxiv_id',
      case when jsonb_typeof(v_item->'topic_ids') = 'array'
        then array(select jsonb_array_elements_text(v_item->'topic_ids'))
        else '{}'::text[]
      end,
      case when jsonb_typeof(v_item->'evidence_urls') = 'array'
        then array(select jsonb_array_elements_text(v_item->'evidence_urls'))
        else '{}'::text[]
      end,
      case when jsonb_typeof(v_item->'reasons') = 'array'
        then array(select jsonb_array_elements_text(v_item->'reasons'))
        else '{}'::text[]
      end,
      case when jsonb_typeof(v_item->'risk_flags') = 'array'
        then array(select jsonb_array_elements_text(v_item->'risk_flags'))
        else '{}'::text[]
      end,
      v_item->>'title_zh',
      v_item->>'summary_zh',
      v_item->>'category',
      v_item->>'body_zh',
      case when jsonb_typeof(v_item->'score') = 'object'
        then v_item->'score'
        else '{}'::jsonb
      end,
      nullif(v_item->>'total_score', '')::numeric,
      case when jsonb_typeof(v_item->'key_points') = 'array'
        then array(select jsonb_array_elements_text(v_item->'key_points'))
        else '{}'::text[]
      end,
      v_item->>'analysis_confidence'
    )
    on conflict (id) do update set
      report_date = greatest(current_item.report_date, excluded.report_date),
      rank = case when excluded.report_date >= current_item.report_date
        then excluded.rank else current_item.rank end,
      title = case when excluded.report_date >= current_item.report_date
        then excluded.title else current_item.title end,
      summary = case when excluded.report_date >= current_item.report_date
        then excluded.summary else current_item.summary end,
      url = case when excluded.report_date >= current_item.report_date
        then excluded.url else current_item.url end,
      source = case when excluded.report_date >= current_item.report_date
        then excluded.source else current_item.source end,
      source_type = case when excluded.report_date >= current_item.report_date
        then excluded.source_type else current_item.source_type end,
      published_at = case when excluded.report_date >= current_item.report_date
        then excluded.published_at else current_item.published_at end,
      authors = case when excluded.report_date >= current_item.report_date
        then excluded.authors else current_item.authors end,
      doi = case when excluded.report_date >= current_item.report_date
        then excluded.doi else current_item.doi end,
      arxiv_id = case when excluded.report_date >= current_item.report_date
        then excluded.arxiv_id else current_item.arxiv_id end,
      topic_ids = case when excluded.report_date >= current_item.report_date
        then excluded.topic_ids else current_item.topic_ids end,
      evidence_urls = case when excluded.report_date >= current_item.report_date
        then excluded.evidence_urls else current_item.evidence_urls end,
      reasons = case when excluded.report_date >= current_item.report_date
        then excluded.reasons else current_item.reasons end,
      risk_flags = case when excluded.report_date >= current_item.report_date
        then excluded.risk_flags else current_item.risk_flags end,
      title_zh = case when excluded.report_date >= current_item.report_date
        then excluded.title_zh else current_item.title_zh end,
      summary_zh = case when excluded.report_date >= current_item.report_date
        then excluded.summary_zh else current_item.summary_zh end,
      category = case when excluded.report_date >= current_item.report_date
        then excluded.category else current_item.category end,
      body_zh = case when excluded.report_date >= current_item.report_date
        then excluded.body_zh else current_item.body_zh end,
      score = case when excluded.report_date >= current_item.report_date
        then excluded.score else current_item.score end,
      total_score = case when excluded.report_date >= current_item.report_date
        then excluded.total_score else current_item.total_score end,
      key_points = case
        when excluded.report_date >= current_item.report_date and v_item ? 'key_points'
          then excluded.key_points
        else current_item.key_points
      end,
      analysis_confidence = case
        when excluded.report_date >= current_item.report_date
             and v_item ? 'analysis_confidence'
          then excluded.analysis_confidence
        else current_item.analysis_confidence
      end;

    insert into public.edition_items (report_date, item_id, rank)
    values (v_report_date, v_item->>'id', v_rank);
  end loop;

  return jsonb_build_object(
    'report_date', v_report_date,
    'item_count', jsonb_array_length(p_items)
  );
end;
$$;

revoke all on function public.replace_daily_edition(jsonb, jsonb) from public, anon, authenticated;
grant execute on function public.replace_daily_edition(jsonb, jsonb) to service_role;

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
grant select                         on public.edition_items to anon, authenticated;
grant select                         on public.comments   to anon, authenticated;
grant insert, update, delete         on public.comments   to authenticated;
grant select, insert, delete         on public.favorites  to authenticated;
grant select on public.runs, public.items, public.edition_items to service_role;
-- 禁止绕过 RPC 做多次非事务写入。replace_daily_edition 是 SECURITY DEFINER，
-- 以函数 owner（Supabase SQL Editor 中为 postgres）的权限写表，不受此 revoke 影响。
revoke insert, update, delete on public.runs, public.items, public.edition_items
  from service_role;

-- =====================================================================
-- RLS 策略
-- =====================================================================
alter table public.runs      enable row level security;
alter table public.items     enable row level security;
alter table public.edition_items enable row level security;
alter table public.comments  enable row level security;
alter table public.favorites enable row level security;

-- runs / items / edition_items：公开只读（不建写策略 → 只有 service_role 能写）
drop policy if exists "runs public read" on public.runs;
create policy "runs public read" on public.runs
  for select using (true);

drop policy if exists "items public read" on public.items;
create policy "items public read" on public.items
  for select using (true);

drop policy if exists "edition_items public read" on public.edition_items;
create policy "edition_items public read" on public.edition_items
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

-- Prompt PostgREST to expose the new relationship and RPC without waiting for
-- its periodic schema-cache refresh.
notify pgrst, 'reload schema';
