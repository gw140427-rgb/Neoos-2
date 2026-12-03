-- NeoOS · Supabase 스키마 (구글 로그인 + 정지/밴 + 신고 + 관리자)
-- 실행 위치: Supabase 대시보드 → SQL Editor 에 통째로 붙여넣고 한 번 실행.
-- 전제: Authentication → Providers → Google 활성화와 리디렉션 URL 등록은
--       대시보드에서 별도로 설정한다 (절차는 supabase/README.md 참고).
-- 멱등하게 작성했으니 다시 실행해도 안전하다.

-- ---------------------------------------------------------------------------
-- profiles: auth.users 와 1:1. 밴 상태도 여기 둔다.
-- ---------------------------------------------------------------------------
create table if not exists public.profiles (
  id             uuid primary key references auth.users (id) on delete cascade,
  email          text,
  nickname       text,
  banned_until   timestamptz,                        -- 기간 정지 종료 시각. 지나면 자동 해제
  banned_forever boolean not null default false,     -- 영구 정지
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

alter table public.profiles enable row level security;

-- ---------------------------------------------------------------------------
-- admins: 운영자 계정 목록. 코드가 아니라 이 테이블로만 관리자를 정한다.
-- 등록/해제는 SQL Editor(관리자 권한)에서만 가능하고, 앱에서는 못 바꾼다.
--   등록: insert into public.admins (user_id)
--         select id from auth.users where email = '운영자 이메일';
--   해제: delete from public.admins where user_id = '...';
-- ---------------------------------------------------------------------------
create table if not exists public.admins (
  user_id    uuid primary key references auth.users (id) on delete cascade,
  created_at timestamptz not null default now()
);

alter table public.admins enable row level security;

-- 관리자 판별 함수. security definer 라 RLS 정책 안에서 순환 없이 쓸 수 있다.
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

-- admins 읽기: 관리자 본인 확인용으로 관리자만 읽는다.
drop policy if exists "admins_select_admin" on public.admins;
create policy "admins_select_admin" on public.admins
  for select to authenticated
  using (public.is_admin(auth.uid()));
-- insert/update/delete 정책은 두지 않는다 → 앱에서는 관리자 명단을 못 바꾼다.

-- ---------------------------------------------------------------------------
-- profiles 정책
-- ---------------------------------------------------------------------------
-- 읽기: 본인 프로필은 본인이, 전체 목록은 관리자가 읽는다.
drop policy if exists "profiles_select_own" on public.profiles;
create policy "profiles_select_own" on public.profiles
  for select to authenticated
  using (auth.uid() = id);

drop policy if exists "profiles_select_admin" on public.profiles;
create policy "profiles_select_admin" on public.profiles
  for select to authenticated
  using (public.is_admin(auth.uid()));

-- 수정: 본인 행(닉네임 등) 또는 관리자의 밴 처리. 밴 컬럼 자체는 아래 가드가 지킨다.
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

-- insert 정책은 두지 않는다: 가입 트리거(security definer)가 행을 만든다.
-- delete 정책도 두지 않는다: 회원 탈퇴 시 auth.users 삭제 → cascade 로 지워진다.
-- service_role 키(박스 서버)는 RLS를 우회하므로 전체 조회·밴 변경이 가능하다.

-- ---------------------------------------------------------------------------
-- 밴 컬럼 가드: banned_until / banned_forever 는
-- 서버(service_role)·대시보드 관리자(postgres)·admins 에 든 운영자만 바꿀 수 있다.
-- 일반 로그인 사용자는 자기 닉네임만 수정할 수 있다.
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
-- 가입 시 프로필 자동 생성 (구글 프로필 이름 → 닉네임 초기값)
-- ---------------------------------------------------------------------------
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.profiles (id, email, nickname)
  values (
    new.id,
    new.email,
    coalesce(
      new.raw_user_meta_data ->> 'full_name',
      new.raw_user_meta_data ->> 'name',
      split_part(coalesce(new.email, ''), '@', 1)
    )
  )
  on conflict (id) do nothing;
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- ---------------------------------------------------------------------------
-- 현재 밴 상태 판정. 기간 정지는 banned_until 이 지난 순간 자동으로 풀린 것으로
-- 취급하므로, 해제 작업을 따로 돌릴 필요가 없다.
-- (일반 사용자가 호출하면 RLS 때문에 본인 행만 보이니, 서버는 service_role 로 쓴다.)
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
-- reports: 로그인 사용자의 신고 접수.
-- target_id 는 대상 계정을 특정할 수 있을 때만 채우고(관리자 연결 포함),
-- 평소 신고는 target_label 에 닉네임·이메일·상황을 텍스트로 남긴다.
-- status: pending(대기) → reviewed(확인) → actioned(조치 완료) / dismissed(반려)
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

-- 접수: 로그인 사용자 본인 이름으로만 넣을 수 있다.
drop policy if exists "reports_insert_own" on public.reports;
create policy "reports_insert_own" on public.reports
  for insert to authenticated
  with check (reporter_id = auth.uid());

-- 읽기: 본인이 낸 신고 + 관리자는 전체.
drop policy if exists "reports_select_own" on public.reports;
create policy "reports_select_own" on public.reports
  for select to authenticated
  using (reporter_id = auth.uid());

drop policy if exists "reports_select_admin" on public.reports;
create policy "reports_select_admin" on public.reports
  for select to authenticated
  using (public.is_admin(auth.uid()));

-- 처리(상태 변경·대상 연결): 관리자만.
drop policy if exists "reports_update_admin" on public.reports;
create policy "reports_update_admin" on public.reports
  for update to authenticated
  using (public.is_admin(auth.uid()))
  with check (public.is_admin(auth.uid()));

-- ---------------------------------------------------------------------------
-- 운영 메모 (대시보드 Table Editor / SQL Editor 에서 하면 가드를 통과한다)
--   기간 정지:  update public.profiles set banned_until = now() + interval '7 days' where email = '...';
--   영구 정지:  update public.profiles set banned_forever = true where email = '...';
--   정지 해제:  update public.profiles set banned_until = null, banned_forever = false where email = '...';
--   관리자 등록: insert into public.admins (user_id) select id from auth.users where email = '...';
-- ---------------------------------------------------------------------------
