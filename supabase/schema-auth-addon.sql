-- NeoOS · Supabase 인증 스키마 "부족분만" 채우는 추가 SQL
-- ⚠️ 이 파일은 아직 실제 DB에 실행되지 않았다. Supabase 대시보드 → SQL Editor에
--    통째로 붙여넣고 한 번 실행해야 적용된다. (2026-12-03 상태 대조 결과 반영)
--
-- 왜 이 파일이 따로 있나:
--   실제 DB(tqsppgvcudzpyqviikbg)를 PostgREST로 대조한 결과, 적용돼 있던 스키마는
--   schema.sql이 아니라 다른 앱용 스키마였다.
--     있음: profiles(id, email, nickname, avatar_url, created_at, updated_at),
--           teams / projects / tasks / team_members
--     없음: profiles.banned_until · banned_forever 컬럼, admins · reports 테이블,
--           is_admin() · is_banned() 함수
--   그래서 schema.sql 전체를 다시 돌리는 대신, 기존 profiles는 건드리지 않고
--   빠진 것만 멱등하게 추가한다. teams/projects/tasks는 이 파일이 다루지 않는다.

-- ---------------------------------------------------------------------------
-- 1) profiles에 밴 컬럼만 추가 (기존 컬럼·데이터는 그대로)
-- ---------------------------------------------------------------------------
alter table public.profiles
  add column if not exists banned_until   timestamptz,
  add column if not exists banned_forever boolean not null default false;

alter table public.profiles enable row level security;

-- ---------------------------------------------------------------------------
-- 2) admins 테이블 + is_admin() (schema.sql과 동일)
-- ---------------------------------------------------------------------------
create table if not exists public.admins (
  user_id    uuid primary key references auth.users (id) on delete cascade,
  created_at timestamptz not null default now()
);

alter table public.admins enable row level security;

create or replace function public.is_admin(p_user_id uuid)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select p_user_id is not null
     and exists (select 1 from public.admins where user_id = p_user_id);
$$;

drop policy if exists "admins_select_admin" on public.admins;
create policy "admins_select_admin" on public.admins
  for select to authenticated
  using (public.is_admin(auth.uid()));
-- insert/update/delete 정책 없음 → 앱에서는 관리자 명단을 못 바꾼다.

-- ---------------------------------------------------------------------------
-- 3) profiles 정책 (schema.sql과 동일 — 기존 정책과 이름이 겹치지 않게 우리 이름만)
-- ---------------------------------------------------------------------------
drop policy if exists "profiles_select_own" on public.profiles;
create policy "profiles_select_own" on public.profiles
  for select to authenticated
  using (auth.uid() = id);

drop policy if exists "profiles_select_admin" on public.profiles;
create policy "profiles_select_admin" on public.profiles
  for select to authenticated
  using (public.is_admin(auth.uid()));

drop policy if exists "profiles_update_own" on public.profiles;
create policy "profiles_update_own" on public.profiles
  for update to authenticated
  using (auth.uid() = id)
  with check (auth.uid() = id);

drop policy if exists "profiles_update_admin" on public.profiles;
create policy "profiles_update_admin" on public.profiles
  for update to authenticated
  using (public.is_admin(auth.uid()))
  with check (public.is_admin(auth.uid()));

-- ---------------------------------------------------------------------------
-- 4) 밴 컬럼 가드 트리거 (schema.sql과 동일)
-- ---------------------------------------------------------------------------
create or replace function public.guard_ban_columns()
returns trigger
language plpgsql
as $$
begin
  if (new.banned_until is distinct from old.banned_until
      or new.banned_forever is distinct from old.banned_forever)
     and coalesce(auth.role(), '') <> 'service_role'
     and current_user not in ('postgres', 'supabase_admin', 'service_role')
     and not public.is_admin(auth.uid()) then
    raise exception 'ban columns can only be changed by the server or an admin';
  end if;
  new.updated_at := now();
  return new;
end;
$$;

drop trigger if exists profiles_guard_ban on public.profiles;
create trigger profiles_guard_ban
  before update on public.profiles
  for each row execute function public.guard_ban_columns();

-- ---------------------------------------------------------------------------
-- 5) 가입 시 프로필 자동 생성 (schema.sql과 동일하되, 실패해도 가입은 되게 가드 추가)
--    기존 profiles에 우리가 모르는 NOT NULL 컬럼이 있어도 회원가입이 깨지지 않게,
--    프로필 생성 실패는 삼키고 가입 자체는 진행시킨다.
-- ---------------------------------------------------------------------------
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  begin
    insert into public.profiles (id, email, nickname)
    values (
      new.id,
      new.email,
      coalesce(
        new.raw_user_meta_data ->> 'full_name',
        new.raw_user_meta_data ->> 'name',
        new.raw_user_meta_data ->> 'user_name',
        split_part(coalesce(new.email, ''), '@', 1)
      )
    )
    on conflict (id) do nothing;
  exception when others then
    null; -- 프로필 자동 생성이 실패해도 가입은 막지 않는다
  end;
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- ---------------------------------------------------------------------------
-- 6) is_banned() (schema.sql과 동일)
-- ---------------------------------------------------------------------------
create or replace function public.is_banned(p_user_id uuid)
returns boolean
language sql
stable
as $$
  select coalesce(
    (select banned_forever
            or (banned_until is not null and banned_until > now())
       from public.profiles
      where id = p_user_id),
    false
  );
$$;

-- ---------------------------------------------------------------------------
-- 7) reports 테이블 + 정책 (schema.sql과 동일)
-- ---------------------------------------------------------------------------
create table if not exists public.reports (
  id           uuid primary key default gen_random_uuid(),
  reporter_id  uuid references auth.users (id) on delete set null,
  target_id    uuid references public.profiles (id) on delete set null,
  target_label text,
  reason       text not null,
  detail       text,
  status       text not null default 'pending'
               check (status in ('pending', 'reviewed', 'actioned', 'dismissed')),
  created_at   timestamptz not null default now()
);

alter table public.reports enable row level security;

drop policy if exists "reports_insert_own" on public.reports;
create policy "reports_insert_own" on public.reports
  for insert to authenticated
  with check (reporter_id = auth.uid());

drop policy if exists "reports_select_own" on public.reports;
create policy "reports_select_own" on public.reports
  for select to authenticated
  using (reporter_id = auth.uid());

drop policy if exists "reports_select_admin" on public.reports;
create policy "reports_select_admin" on public.reports
  for select to authenticated
  using (public.is_admin(auth.uid()));

drop policy if exists "reports_update_admin" on public.reports;
create policy "reports_update_admin" on public.reports
  for update to authenticated
  using (public.is_admin(auth.uid()))
  with check (public.is_admin(auth.uid()));

-- ---------------------------------------------------------------------------
-- 실행 후 확인용 (선택): 아래 쿼리 결과가 기대와 같은지 본다.
--   select column_name from information_schema.columns
--    where table_schema = 'public' and table_name = 'profiles'
--      and column_name in ('banned_until', 'banned_forever');  -- 2행
--   select tablename from pg_tables
--    where schemaname = 'public' and tablename in ('admins', 'reports');  -- 2행
-- ---------------------------------------------------------------------------
