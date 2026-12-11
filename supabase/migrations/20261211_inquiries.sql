-- NeoOS · 문의(inquiries) 테이블 — /contact 문의 폼 저장용
-- 실행 위치: Supabase 대시보드 → SQL Editor 에 통째로 붙여넣고 한 번 실행.
-- 멱등하게 작성했으니 다시 실행해도 안전하다.
-- 접수는 /api/contact 서버리스 함수가 service_role 키로 넣는다 (RLS를 우회하므로
-- 익명 INSERT 정책은 두지 않는다). 읽기는 관리자만 할 수 있다.

create table if not exists public.inquiries (
  id         uuid primary key default gen_random_uuid(),
  name       text,
  email      text not null,
  kind       text not null default 'other'
             check (kind in ('server', 'bug', 'other')),
  message    text not null,
  status     text not null default 'new'
             check (status in ('new', 'reviewed', 'replied', 'dismissed')),
  created_at timestamptz not null default now()
);

alter table public.inquiries enable row level security;

-- 읽기: 관리자만 전체 목록을 읽는다.
drop policy if exists "inquiries_select_admin" on public.inquiries;
create policy "inquiries_select_admin" on public.inquiries
  for select to authenticated
  using (public.is_admin(auth.uid()));

-- 처리(상태 변경): 관리자만.
drop policy if exists "inquiries_update_admin" on public.inquiries;
create policy "inquiries_update_admin" on public.inquiries
  for update to authenticated
  using (public.is_admin(auth.uid()))
  with check (public.is_admin(auth.uid()));

-- 운영 메모 (대시보드 Table Editor / SQL Editor 에서 하면 가드를 통과한다)
--   새 문의 보기: select * from public.inquiries order by created_at desc limit 20;
--   답한 뒤:     update public.inquiries set status = 'replied' where id = '...';
