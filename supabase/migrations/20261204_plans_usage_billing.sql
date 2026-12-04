-- NeoOS · 유료 플랜 · 사용량 창 · 초기화권 · 리딤 코드 · 결제 이벤트
-- 대상: Supabase 프로젝트 tqsppgvcudzpyqviikbg (사이트 로그인과 같은 프로젝트)
--
-- 실행 방법
--   Supabase 대시보드 → SQL Editor 에 이 파일을 통째로 붙여넣고 한 번 실행한다.
--   여러 번 실행해도 안전하다(idempotent). 이미 있는 표·컬럼·함수만 다시 정의한다.
--
-- 이 파일이 만드는 것
--   표   : user_plans, usage_windows, billing_events, redeem_codes, redeem_redemptions
--   함수 : ensure_entitlements, effective_plan, limits_json, usage_json,
--          consume_quota, get_quota, refund_quota, use_reset_ticket, grant_paid, redeem_code
--
-- 플랜 규칙 (docs/ask 페이지·api/_lib/plans.js 와 같은 숫자)
--   free : 기본 기능(Ask)만 · 주간 40회
--   paid : Ask + 코딩(code) 무제한 · 신기능 먼저 · 초기화권 · 5시간 60 / 일 200 / 주 600
--   창은 모두 "처음 쓴 시각 + 길이" 동안 유지되는 굴러가는 창(rolling)이다.
--   숫자를 바꾸려면 아래 상수(free_weekly_limit 등)를 고치고, api 쪽은 NEOOS_LIMITS 로 맞춘다.
--
-- 권한 모델
--   · 앱(브라우저)은 자기 행을 "읽기"만 할 수 있다. 쓰기는 서버(service_role)만.
--   · security definer 함수는 부른 사람이 service_role 이거나 p_user_id = auth.uid() 일 때만 동작한다.

-- ---------------------------------------------------------------------------
-- 0) 스키마
-- ---------------------------------------------------------------------------
-- 플랜 한 장 (사용자당 1행)
create table if not exists public.user_plans (
  user_id         uuid primary key references auth.users (id) on delete cascade,
  plan            text not null default 'free' check (plan in ('free', 'paid')),
  plan_source     text,                       -- 'redeem:env' | 'redeem:db' | 'webhook:polar' | 'manual' ...
  plan_started_at timestamptz,
  plan_expires_at timestamptz,                -- null 이면 기간 없는 수동 부여
  early_access    boolean not null default false,
  reset_tickets   integer not null default 0 check (reset_tickets >= 0),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

-- 사용량 창 (사용자당 1행). *_reset_at 이 지나면 그 창은 0 으로 본다.
create table if not exists public.usage_windows (
  user_id            uuid primary key references auth.users (id) on delete cascade,
  window_5h_used     integer not null default 0 check (window_5h_used >= 0),
  window_5h_reset_at timestamptz,
  daily_used         integer not null default 0 check (daily_used >= 0),
  daily_reset_at     timestamptz,
  weekly_used        integer not null default 0 check (weekly_used >= 0),
  weekly_reset_at    timestamptz,
  updated_at         timestamptz not null default now()
);

-- 결제·업그레이드 사건 기록 (웹훅 재전송/리딤 재사용을 막는 멱등 키가 여기 있다)
create table if not exists public.billing_events (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid references auth.users (id) on delete set null,
  kind        text not null,                  -- 'grant' | 'redeem' | 'reset_ticket' | 'webhook'
  provider    text,                           -- 'env' | 'polar' | 'toss' | 'portone' | 'stripe' ...
  external_id text,                           -- 결제 이벤트 id · 리딤 코드 키
  amount      integer,
  currency    text,
  payload     jsonb,
  created_at  timestamptz not null default now()
);

create unique index if not exists billing_events_user_external_uidx
  on public.billing_events (user_id, external_id)
  where external_id is not null;

create index if not exists billing_events_user_created_idx
  on public.billing_events (user_id, created_at desc);

-- 리딤 코드 (여러 명에게 뿌리는 코드. 서버 환경변수 코드는 표에 넣지 않아도 된다)
create table if not exists public.redeem_codes (
  code          text primary key,
  plan          text not null default 'paid' check (plan in ('paid')),
  days          integer not null default 30 check (days between 1 and 3650),
  reset_tickets integer not null default 1 check (reset_tickets between 0 and 100),
  max_uses      integer not null default 1 check (max_uses >= 1),
  used_count    integer not null default 0 check (used_count >= 0),
  active        boolean not null default true,
  expires_at    timestamptz,
  note          text,
  created_at    timestamptz not null default now()
);

create table if not exists public.redeem_redemptions (
  code        text not null references public.redeem_codes (code) on delete cascade,
  user_id     uuid not null references auth.users (id) on delete cascade,
  redeemed_at timestamptz not null default now(),
  primary key (code, user_id)
);

-- ---------------------------------------------------------------------------
-- 1) 접근 권한 (읽기만 본인 것, 쓰기는 서버만)
-- ---------------------------------------------------------------------------
alter table public.user_plans          enable row level security;
alter table public.usage_windows       enable row level security;
alter table public.billing_events      enable row level security;
alter table public.redeem_codes        enable row level security;
alter table public.redeem_redemptions  enable row level security;

drop policy if exists "user_plans_select_own" on public.user_plans;
create policy "user_plans_select_own" on public.user_plans
  for select to authenticated using (auth.uid() = user_id);

drop policy if exists "usage_windows_select_own" on public.usage_windows;
create policy "usage_windows_select_own" on public.usage_windows
  for select to authenticated using (auth.uid() = user_id);

drop policy if exists "billing_events_select_own" on public.billing_events;
create policy "billing_events_select_own" on public.billing_events
  for select to authenticated using (auth.uid() = user_id);

drop policy if exists "redeem_redemptions_select_own" on public.redeem_redemptions;
create policy "redeem_redemptions_select_own" on public.redeem_redemptions
  for select to authenticated using (auth.uid() = user_id);

-- redeem_codes 는 정책을 만들지 않는다 → 앱에서는 목록을 볼 수 없고 서버만 읽는다.

-- ---------------------------------------------------------------------------
-- 2) 기본값 만들기 (가입 직후 · 첫 요청 때)
-- ---------------------------------------------------------------------------
-- 호출자가 이 사용자의 행을 다뤄도 되는지: service_role 이거나 본인일 때만
create or replace function public.neos_caller_may(p_user_id uuid)
returns boolean
language sql
stable
as $$
  select coalesce(auth.role(), '') = 'service_role'
      or (auth.uid() is not null and p_user_id is not null and p_user_id = auth.uid());
$$;

create or replace function public.ensure_entitlements(p_user_id uuid)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  if p_user_id is null then
    return;
  end if;
  insert into public.user_plans (user_id) values (p_user_id)
    on conflict (user_id) do nothing;
  insert into public.usage_windows (user_id) values (p_user_id)
    on conflict (user_id) do nothing;
end;
$$;

-- 지금 적용되는 플랜 ('paid' 또는 'free'). 기간이 지나면 free 로 떨어진다.
create or replace function public.effective_plan(p_user_id uuid)
returns text
language sql
stable
security definer
set search_path = public
as $$
  select case
           when p.plan = 'paid'
                and (p.plan_expires_at is null or p.plan_expires_at > now())
           then 'paid'
           else 'free'
         end
    from public.user_plans p
   where p.user_id = p_user_id;
$$;

-- 플랜별 한도 (0 = 그 플랜에서 쓰지 않는 창)
create or replace function public.limits_json(p_plan text)
returns jsonb
language sql
immutable
as $$
  select case
           when p_plan = 'paid' then
             jsonb_build_object('window_5h', 60, 'daily', 200, 'weekly', 600)
           else
             jsonb_build_object('window_5h', 0, 'daily', 0, 'weekly', 40)
         end;
$$;

-- 플랜별 기능
create or replace function public.features_json(p_plan text)
returns jsonb
language sql
immutable
as $$
  select case
           when p_plan = 'paid' then
             jsonb_build_object('modes', jsonb_build_array('ask', 'chat', 'code'),
                                'early_access', true, 'reset_tickets', true, 'unlimited_code', true)
           else
             jsonb_build_object('modes', jsonb_build_array('ask', 'chat'),
                                'early_access', false, 'reset_tickets', false, 'unlimited_code', false)
         end;
$$;

-- 사용량 행을 플랜 한도와 함께 JSON 으로 (만료된 창은 0 으로 본다)
create or replace function public.usage_json(p_user_id uuid, p_plan text)
returns jsonb
language plpgsql
stable
security definer
set search_path = public
as $$
declare
  v_usage  public.usage_windows%rowtype;
  v_limits jsonb := public.limits_json(p_plan);
  v_now    timestamptz := now();
  v_out    jsonb := '{}'::jsonb;
  v_key    text;
  v_limit  integer;
  v_used   integer;
  v_reset  timestamptz;
  v_detail jsonb;
begin
  select * into v_usage from public.usage_windows where user_id = p_user_id;
  foreach v_key in array array['window_5h', 'daily', 'weekly'] loop
    v_limit := coalesce((v_limits ->> v_key)::integer, 0);
    if v_key = 'window_5h' then
      v_used := v_usage.window_5h_used;  v_reset := v_usage.window_5h_reset_at;
    elsif v_key = 'daily' then
      v_used := v_usage.daily_used;      v_reset := v_usage.daily_reset_at;
    else
      v_used := v_usage.weekly_used;     v_reset := v_usage.weekly_reset_at;
    end if;
    if v_reset is null or v_reset <= v_now then
      v_used := 0;
      v_reset := null;
    end if;
    v_detail := jsonb_build_object(
      'limit', v_limit,
      'used', coalesce(v_used, 0),
      'remaining', case when v_limit > 0 then greatest(v_limit - coalesce(v_used, 0), 0) else null end,
      'reset_at', v_reset
    );
    v_out := v_out || jsonb_build_object(v_key, v_detail);
  end loop;
  return v_out;
end;
$$;

-- 가입하면 플랜·사용량 행을 자동으로 만든다 (이미 있으면 그대로).
create or replace function public.bootstrap_entitlements()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  begin
    perform public.ensure_entitlements(new.id);
  exception when others then
    null; -- 가입 자체를 막지 않는다
  end;
  return new;
end;
$$;

drop trigger if exists on_auth_user_created_entitlements on auth.users;
create trigger on_auth_user_created_entitlements
  after insert on auth.users
  for each row execute function public.bootstrap_entitlements();

-- ---------------------------------------------------------------------------
-- 3) 한도 차감 · 조회 · 환불
-- ---------------------------------------------------------------------------
create or replace function public.get_quota(p_user_id uuid, p_mode text default 'ask')
returns jsonb
language plpgsql
stable
security definer
set search_path = public
as $$
declare
  v_plan  text;
  v_rows  public.user_plans%rowtype;
begin
  if p_user_id is null then
    return jsonb_build_object('allowed', false, 'reason', 'unauthenticated', 'enforced', true);
  end if;
  if not public.neos_caller_may(p_user_id) then
    raise exception 'get_quota: not allowed' using errcode = '42501';
  end if;

  v_plan := coalesce(public.effective_plan(p_user_id), 'free');
  select * into v_rows from public.user_plans where user_id = p_user_id;

  return jsonb_build_object(
    'allowed', coalesce(p_mode = any (
      case when v_plan = 'paid' then array['ask','chat','code'] else array['ask','chat'] end
    ), false),
    'reason', case when p_mode = any (
      case when v_plan = 'paid' then array['ask','chat','code'] else array['ask','chat'] end
    ) then null else 'plan_required' end,
    'plan', v_plan,
    'mode', p_mode,
    'reset_tickets', coalesce(v_rows.reset_tickets, 0),
    'limits', public.limits_json(v_plan),
    'features', public.features_json(v_plan),
    'usage', public.usage_json(p_user_id, v_plan),
    'enforced', true
  );
end;
$$;

create or replace function public.consume_quota(p_user_id uuid, p_mode text default 'ask')
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_plan    text;
  v_rows    public.user_plans%rowtype;
  v_limits  jsonb;
  v_now     timestamptz := now();
  v_5h      integer;
  v_daily   integer;
  v_weekly  integer;
  v_r5h     timestamptz;
  v_rdaily  timestamptz;
  v_rweekly timestamptz;
  v_allowed_modes text[];
begin
  if p_user_id is null then
    return jsonb_build_object('allowed', false, 'reason', 'unauthenticated', 'enforced', true);
  end if;
  if not public.neos_caller_may(p_user_id) then
    raise exception 'consume_quota: not allowed' using errcode = '42501';
  end if;

  perform public.ensure_entitlements(p_user_id);
  select * into v_rows from public.user_plans where user_id = p_user_id for update;
  v_plan := coalesce(public.effective_plan(p_user_id), 'free');
  v_limits := public.limits_json(v_plan);

  select window_5h_used, daily_used, weekly_used,
         window_5h_reset_at, daily_reset_at, weekly_reset_at
    into v_5h, v_daily, v_weekly, v_r5h, v_rdaily, v_rweekly
    from public.usage_windows where user_id = p_user_id for update;

  v_5h := coalesce(v_5h, 0);
  v_daily := coalesce(v_daily, 0);
  v_weekly := coalesce(v_weekly, 0);

  -- 만료된 창은 0 으로 정리
  if v_r5h is null or v_r5h <= v_now then v_5h := 0; v_r5h := null; end if;
  if v_rdaily is null or v_rdaily <= v_now then v_daily := 0; v_rdaily := null; end if;
  if v_rweekly is null or v_rweekly <= v_now then v_weekly := 0; v_rweekly := null; end if;

  v_allowed_modes := case when v_plan = 'paid' then array['ask','chat','code'] else array['ask','chat'] end;

  -- 1) 기능 게이트 (무료는 코딩 모드 없음)
  if not (p_mode = any (v_allowed_modes)) then
    return jsonb_build_object(
      'allowed', false, 'reason', 'plan_required', 'plan', v_plan, 'mode', p_mode,
      'required_plan', 'paid', 'window', null, 'reset_at', null,
      'reset_tickets', coalesce(v_rows.reset_tickets, 0),
      'limits', v_limits, 'features', public.features_json(v_plan),
      'usage', public.usage_json(p_user_id, v_plan), 'enforced', true
    );
  end if;

  -- 2) 한도 (유료: 5시간 → 일 → 주, 무료: 주)
  if v_plan = 'paid' and coalesce((v_limits ->> 'window_5h')::integer, 0) > 0
     and v_5h >= (v_limits ->> 'window_5h')::integer then
    return jsonb_build_object('allowed', false, 'reason', 'quota_exceeded', 'plan', v_plan, 'mode', p_mode,
      'window', 'window_5h', 'reset_at', v_r5h, 'required_plan', null,
      'reset_tickets', coalesce(v_rows.reset_tickets, 0), 'limits', v_limits,
      'features', public.features_json(v_plan), 'usage', public.usage_json(p_user_id, v_plan), 'enforced', true);
  end if;
  if coalesce((v_limits ->> 'daily')::integer, 0) > 0
     and v_daily >= (v_limits ->> 'daily')::integer then
    return jsonb_build_object('allowed', false, 'reason', 'quota_exceeded', 'plan', v_plan, 'mode', p_mode,
      'window', 'daily', 'reset_at', v_rdaily, 'required_plan', null,
      'reset_tickets', coalesce(v_rows.reset_tickets, 0), 'limits', v_limits,
      'features', public.features_json(v_plan), 'usage', public.usage_json(p_user_id, v_plan), 'enforced', true);
  end if;
  if coalesce((v_limits ->> 'weekly')::integer, 0) > 0
     and v_weekly >= (v_limits ->> 'weekly')::integer then
    return jsonb_build_object('allowed', false, 'reason', 'quota_exceeded', 'plan', v_plan, 'mode', p_mode,
      'window', 'weekly', 'reset_at', v_rweekly, 'required_plan', null,
      'reset_tickets', coalesce(v_rows.reset_tickets, 0), 'limits', v_limits,
      'features', public.features_json(v_plan), 'usage', public.usage_json(p_user_id, v_plan), 'enforced', true);
  end if;

  -- 3) 차감 (처음 쓰는 창이면 리셋 시각을 지금 + 길이로)
  v_5h := v_5h + 1;
  if v_r5h is null then v_r5h := v_now + interval '5 hours'; end if;
  v_daily := v_daily + 1;
  if v_rdaily is null then v_rdaily := v_now + interval '24 hours'; end if;
  v_weekly := v_weekly + 1;
  if v_rweekly is null then v_rweekly := v_now + interval '7 days'; end if;

  update public.usage_windows
     set window_5h_used = v_5h, window_5h_reset_at = v_r5h,
         daily_used = v_daily, daily_reset_at = v_rdaily,
         weekly_used = v_weekly, weekly_reset_at = v_rweekly,
         updated_at = v_now
   where user_id = p_user_id;

  return jsonb_build_object('allowed', true, 'reason', null, 'plan', v_plan, 'mode', p_mode,
    'window', null, 'reset_at', null, 'required_plan', null,
    'reset_tickets', coalesce(v_rows.reset_tickets, 0), 'limits', v_limits,
    'features', public.features_json(v_plan), 'usage', public.usage_json(p_user_id, v_plan), 'enforced', true);
end;
$$;

-- AI 호출이 실패했을 때 차감을 되돌린다 (0 아래로는 안 내려간다)
create or replace function public.refund_quota(p_user_id uuid, p_mode text default 'ask')
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
begin
  if p_user_id is null then
    return jsonb_build_object('ok', false, 'error', 'unauthenticated');
  end if;
  if not public.neos_caller_may(p_user_id) then
    raise exception 'refund_quota: not allowed' using errcode = '42501';
  end if;
  update public.usage_windows
     set window_5h_used = greatest(window_5h_used - 1, 0),
         daily_used     = greatest(daily_used - 1, 0),
         weekly_used    = greatest(weekly_used - 1, 0),
         updated_at     = now()
   where user_id = p_user_id;
  return jsonb_build_object('ok', true);
end;
$$;

-- ---------------------------------------------------------------------------
-- 4) 초기화권
-- ---------------------------------------------------------------------------
create or replace function public.use_reset_ticket(p_user_id uuid, p_window text default 'all')
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_rows public.user_plans%rowtype;
  v_plan text;
begin
  if p_user_id is null then
    return jsonb_build_object('ok', false, 'error', 'unauthenticated');
  end if;
  if not public.neos_caller_may(p_user_id) then
    raise exception 'use_reset_ticket: not allowed' using errcode = '42501';
  end if;
  if p_window not in ('window_5h', 'daily', 'weekly', 'all') then
    return jsonb_build_object('ok', false, 'error', 'bad_window');
  end if;

  perform public.ensure_entitlements(p_user_id);
  select * into v_rows from public.user_plans where user_id = p_user_id for update;
  if coalesce(v_rows.reset_tickets, 0) <= 0 then
    return jsonb_build_object('ok', false, 'error', 'no_ticket', 'reset_tickets', 0);
  end if;

  update public.user_plans
     set reset_tickets = reset_tickets - 1, updated_at = now()
   where user_id = p_user_id;

  update public.usage_windows
     set window_5h_used = case when p_window in ('window_5h', 'all') then 0 else window_5h_used end,
         window_5h_reset_at = case when p_window in ('window_5h', 'all') then null else window_5h_reset_at end,
         daily_used = case when p_window in ('daily', 'all') then 0 else daily_used end,
         daily_reset_at = case when p_window in ('daily', 'all') then null else daily_reset_at end,
         weekly_used = case when p_window in ('weekly', 'all') then 0 else weekly_used end,
         weekly_reset_at = case when p_window in ('weekly', 'all') then null else weekly_reset_at end,
         updated_at = now()
   where user_id = p_user_id;

  v_plan := coalesce(public.effective_plan(p_user_id), 'free');
  insert into public.billing_events (user_id, kind, provider, payload)
  values (p_user_id, 'reset_ticket', 'app', jsonb_build_object('window', p_window));

  return jsonb_build_object(
    'ok', true, 'window', p_window,
    'reset_tickets', (select reset_tickets from public.user_plans where user_id = p_user_id),
    'usage', public.usage_json(p_user_id, v_plan)
  );
end;
$$;

-- ---------------------------------------------------------------------------
-- 5) 유료 전환 (웹훅 · 리딤 · 수동)
--    p_external_id 가 있으면 같은 값은 한 번만 반영된다 (멱등).
-- ---------------------------------------------------------------------------
create or replace function public.grant_paid(
  p_user_id uuid,
  p_days integer default 30,
  p_reset_tickets integer default 1,
  p_source text default 'manual',
  p_external_id text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_days    integer := greatest(coalesce(p_days, 30), 1);
  v_tickets integer := greatest(coalesce(p_reset_tickets, 0), 0);
  v_rows    public.user_plans%rowtype;
begin
  if p_user_id is null then
    return jsonb_build_object('ok', false, 'error', 'missing_user');
  end if;
  if not public.neos_caller_may(p_user_id) then
    raise exception 'grant_paid: not allowed' using errcode = '42501';
  end if;

  perform public.ensure_entitlements(p_user_id);

  begin
    insert into public.billing_events (user_id, kind, provider, external_id, payload)
    values (
      p_user_id,
      case when coalesce(p_source, '') like 'webhook%' then 'webhook' else 'grant' end,
      split_part(coalesce(p_source, 'manual'), ':', 1),
      p_external_id,
      jsonb_build_object('source', p_source, 'days', v_days, 'reset_tickets', v_tickets)
    );
  exception when unique_violation then
    return jsonb_build_object(
      'ok', true, 'idempotent', true, 'already_redeemed', true,
      'plan', coalesce(public.effective_plan(p_user_id), 'free'),
      'reset_tickets', (select reset_tickets from public.user_plans where user_id = p_user_id)
    );
  end;

  update public.user_plans
     set plan = 'paid',
         plan_source = coalesce(p_source, 'manual'),
         plan_started_at = coalesce(plan_started_at, now()),
         plan_expires_at = greatest(coalesce(plan_expires_at, now()), now()) + make_interval(days => v_days),
         early_access = true,
         reset_tickets = reset_tickets + v_tickets,
         updated_at = now()
   where user_id = p_user_id
  returning * into v_rows;

  return jsonb_build_object(
    'ok', true, 'plan', 'paid', 'days', v_days,
    'plan_started_at', v_rows.plan_started_at,
    'plan_expires_at', v_rows.plan_expires_at,
    'reset_tickets', v_rows.reset_tickets,
    'source', v_rows.plan_source
  );
end;
$$;

-- ---------------------------------------------------------------------------
-- 6) 리딤 코드 (public.redeem_codes 표)
-- ---------------------------------------------------------------------------
create or replace function public.redeem_code(p_user_id uuid, p_code text)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_code public.redeem_codes%rowtype;
  v_grant jsonb;
begin
  if p_user_id is null then
    return jsonb_build_object('ok', false, 'error', 'unauthenticated');
  end if;
  if not public.neos_caller_may(p_user_id) then
    raise exception 'redeem_code: not allowed' using errcode = '42501';
  end if;

  select * into v_code from public.redeem_codes where code = p_code for update;
  if not found then
    select * into v_code from public.redeem_codes where lower(code) = lower(p_code) for update;
  end if;
  if not found then
    return jsonb_build_object('ok', false, 'error', 'invalid_code');
  end if;
  if not v_code.active then
    return jsonb_build_object('ok', false, 'error', 'inactive');
  end if;
  if v_code.expires_at is not null and v_code.expires_at <= now() then
    return jsonb_build_object('ok', false, 'error', 'expired');
  end if;
  if v_code.max_uses is not null and v_code.used_count >= v_code.max_uses then
    return jsonb_build_object('ok', false, 'error', 'exhausted');
  end if;
  if exists (select 1 from public.redeem_redemptions r where r.code = v_code.code and r.user_id = p_user_id) then
    return jsonb_build_object('ok', false, 'error', 'already_redeemed');
  end if;

  insert into public.redeem_redemptions (code, user_id) values (v_code.code, p_user_id);
  update public.redeem_codes set used_count = used_count + 1 where code = v_code.code;

  v_grant := public.grant_paid(p_user_id, v_code.days, v_code.reset_tickets, 'redeem:db', 'code:' || v_code.code);
  return v_grant || jsonb_build_object('code', v_code.code, 'code_plan', v_code.plan);
end;
$$;

-- ---------------------------------------------------------------------------
-- 7) 함수 실행 권한 (익명은 전부 차단, 로그인 사용자·서버만)
-- ---------------------------------------------------------------------------
revoke all on function public.neos_caller_may(uuid) from public;
revoke all on function public.ensure_entitlements(uuid) from public;
revoke all on function public.effective_plan(uuid) from public;
revoke all on function public.limits_json(text) from public;
revoke all on function public.features_json(text) from public;
revoke all on function public.usage_json(uuid, text) from public;
revoke all on function public.get_quota(uuid, text) from public;
revoke all on function public.consume_quota(uuid, text) from public;
revoke all on function public.refund_quota(uuid, text) from public;
revoke all on function public.use_reset_ticket(uuid, text) from public;
revoke all on function public.grant_paid(uuid, integer, integer, text, text) from public;
revoke all on function public.redeem_code(uuid, text) from public;

grant execute on function public.limits_json(text) to authenticated, service_role;
grant execute on function public.features_json(text) to authenticated, service_role;
grant execute on function public.usage_json(uuid, text) to authenticated, service_role;
grant execute on function public.get_quota(uuid, text) to authenticated, service_role;
grant execute on function public.consume_quota(uuid, text) to authenticated, service_role;
grant execute on function public.refund_quota(uuid, text) to authenticated, service_role;
grant execute on function public.use_reset_ticket(uuid, text) to authenticated, service_role;
grant execute on function public.grant_paid(uuid, integer, integer, text, text) to service_role;
grant execute on function public.redeem_code(uuid, text) to service_role;
grant execute on function public.neos_caller_may(uuid) to service_role;
grant execute on function public.ensure_entitlements(uuid) to service_role;
grant execute on function public.effective_plan(uuid) to service_role;

-- ---------------------------------------------------------------------------
-- 8) 코드 몇 개를 미리 넣어 두고 싶을 때 (예시 — 필요 없으면 지워도 된다)
-- ---------------------------------------------------------------------------
-- insert into public.redeem_codes (code, days, reset_tickets, max_uses, note)
-- values ('NEOOS-BETA-2026', 30, 3, 50, '베타 테스터용')
-- on conflict (code) do nothing;
--
-- 운영자는 사용 현황을 이렇게 본다:
--   select code, max_uses, used_count, active, expires_at from public.redeem_codes order by created_at desc;
--   select user_id, plan, plan_expires_at, reset_tickets from public.user_plans where plan = 'paid' order by updated_at desc;
--   select window_5h_used, daily_used, weekly_used from public.usage_windows order by updated_at desc limit 20;
-- ---------------------------------------------------------------------------
