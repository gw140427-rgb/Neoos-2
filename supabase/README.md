# Supabase 구글 로그인 + 신고/관리자 — 준비 상태와 남은 단계

Neoos-2 사이트(메인 `/`, AI 채팅 `/ai`, 관리자 `/admin`)에 Supabase 구글 로그인을 붙이기 위한 준비물.
코드 쪽 준비는 끝나 있고, **Supabase 프로젝트를 만든 뒤 값 두 개만 채우면** 로그인 버튼이 켜진다.
프로젝트가 없는 지금은 로그인·신고 UI가 숨겨져 있고 관리자 페이지는 비활성 미리보기만 보여서,
사이트는 전과 똑같이 동작한다.

## 만들어진 것

| 파일 | 내용 |
| --- | --- |
| `docs/auth.js` | 공용 로그인 모듈. 구글 로그인 버튼, 로그인 상태 표시(이름·이메일 + 로그아웃), 세션 유지(새로고침해도 유지), 밴 계정이면 정지 안내 표시, `NeoAuth` 공개 인터페이스(세션/토큰/변경 구독) |
| `docs/report.js` | /ai 신고 모듈. 로그인한 사용자에게만 신고 버튼·폼 표시, 접수하면 `reports`에 insert |
| `docs/index.html`, `docs/ai/index.html` | 헤더에 로그인 영역(`[data-neo-auth]`) 추가. /ai에는 신고 영역(`[data-neo-report]`)도 추가. 값이 비어 있으면 숨김 |
| `docs/admin/index.html` | 운영자 전용 `/admin` 페이지. 신고 목록 처리 + 사용자 목록에서 기간 정지/영구밴/해제. 미연동 상태에서는 비활성 미리보기 |
| `supabase/schema.sql` | `profiles`·`admins`·`reports` 테이블 + RLS + 밴 컬럼 가드 + 가입 시 프로필 자동 생성 + `is_banned()`/`is_admin()` 함수 |

## DB 구조 요약

### `profiles` (auth.users와 1:1)
- `email`, `nickname` — 가입 트리거가 구글 프로필에서 채움
- `banned_until` — 기간 정지 종료 시각. **지나면 자동 해제**로 취급 (해제 작업 불필요)
- `banned_forever` — 영구 정지
- RLS: 본인 프로필은 본인이, 전체는 관리자가 읽기/수정. 밴 컬럼은 가드 트리거가 막아서
  **서버(service_role)·대시보드 관리자·admins에 든 운영자만 변경 가능**

### `admins` (관리자 명단)
- `user_id` 하나뿐인 테이블. **관리자 여부는 코드가 아니라 이 테이블로만 정한다.**
- 앱에서는 읽기(본인 확인)만 되고 등록/해제는 SQL Editor에서만 가능
- 등록: `insert into public.admins (user_id) select id from auth.users where email = '운영자 이메일';`
  (먼저 그 계정으로 한 번 로그인해서 auth.users에 생긴 뒤에 실행)

### `reports` (신고)
- `reporter_id`(신고자), `target_id`(대상 계정, 특정할 때만), `target_label`(대상 닉네임·상황 텍스트),
  `reason`(abuse/hate/illegal/etc), `detail`, `status`(pending→reviewed→actioned/dismissed), `created_at`
- RLS: 접수는 본인 이름으로만, 읽기는 본인 신고 + 관리자 전체, 처리는 관리자만

## 프로젝트를 만든 뒤 채울 것 (체크리스트)

1. [ ] supabase.com에서 프로젝트 생성 (리전은 서울 `ap-northeast-2` 권장)
2. [ ] 대시보드 SQL Editor에서 `supabase/schema.sql` 실행
3. [ ] Google Cloud Console에서 OAuth 클라이언트(웹)를 만들고,
       Supabase 대시보드 Authentication → Providers → Google에 ID/Secret 등록
4. [ ] Authentication → URL Configuration에 리디렉션 URL 등록
       - `https://neoos-2.vercel.app/**`
       - 로컬 확인할 때만 `http://localhost:8000/**` 등
5. [ ] `docs/auth.js` 맨 위 상수 두 개 입력 후 커밋·배포
       - `SUPABASE_URL` = Project URL (`https://<ref>.supabase.co`)
       - `SUPABASE_ANON_KEY` = Settings → API → **anon public** 키
       - ⚠️ `service_role` 키는 공개 코드에 절대 넣지 않는다. 박스 서버 환경변수 전용.
6. [ ] 운영자 계정으로 한 번 로그인한 뒤, SQL Editor에서 그 계정을 `admins`에 등록
       → `/admin` 페이지가 열린다
7. [ ] 로그인 출시 시점에 **개인정보 처리방침 개정** (이메일·닉네임 수집이 시작되므로
       `/privacy`의 "수집하지 않음" 문구를 실제에 맞게 고쳐야 함)

## 관리자 페이지 (`/admin`) 동작 방식

- 연동 전: 비활성 미리보기만 표시 (버튼 disabled)
- 로그인 전: 로그인 안내 / 관리자가 아닌 계정: 거부 안내
- 관리자 계정: 신고 목록(확인/조치 완료/반려 버튼) + 사용자 목록
  (정지 기간 1·7·30일 선택 + 기간 정지 / 영구밴 / 해제 버튼)
- 버튼은 `profiles`·`reports`를 직접 업데이트한다. 밴 컬럼 가드 트리거가
  `admins` 소속을 확인하므로, 관리자가 아닌 사용자는 같은 요청을 보내도 DB가 거부한다.

## 설계: /ai 요청에 밴 확인을 붙이는 법 (아직 미구현 — 박스 패치는 별도 작업)

현재 /ai는 비로그인 허용 + IP 레이트리밋(분당 10회, 동시 3개)으로만 방어 중이다.
로그인이 켜진 뒤에는 아래 순서로 밴 확인을 끼운다. **로그인은 선택 기능으로 두고,
비로그인 요청은 지금 동작을 그대로 유지한다** (안 그러면 기존 사용자가 다 막힌다).

1. **클라이언트** (`docs/ai/index.html`)
   로그인 상태면 채팅 요청 헤더에 토큰을 추가한다.
   토큰은 `window.NeoAuth.getAccessToken()`이 이미 제공한다.
   ```js
   if (window.NeoAuth) {
     var token = await window.NeoAuth.getAccessToken();
     if (token) chatOpts.headers['Authorization'] = 'Bearer ' + token;
   }
   ```
2. **Vercel 프록시** (`docs/api/chat.js`)
   `Authorization` 헤더를 박스 백엔드로 그대로 전달한다 (지금은 Content-Type만 보냄).
3. **박스 서버** (`neo_ai_server.py`, `/chat` 처리 앞부분)
   - 토큰이 없으면 → 기존 흐름 (IP 레이트리밋만)
   - 토큰이 있으면 → Supabase Auth API `GET {SUPABASE_URL}/auth/v1/user`에
     anon 키 + 토큰을 보내 사용자 id를 확인한다.
     (대안: 프로젝트 JWT secret으로 서명을 로컬 검증하면 더 빠르지만 키 관리가 늘어서,
     처음에는 Auth API 방식 + 토큰 해시 기준 60초 캐시로 시작하는 걸 권장)
   - id로 `profiles`를 service_role 키로 조회해 `is_banned` 규칙 적용:
     `banned_forever = true` 이거나 `banned_until > now()` 면 모델 호출 전에
     `403 {"error": "banned", "banned_until": "..."}` 로 거절한다.
   - 밴 확인은 레이트리밋 카운터를 소모하기 **전에** 둔다 (정지된 계정이 한도를 태우지 않게).
4. **클라이언트 표시**: 403 `banned` 응답을 받으면 "이용이 정지된 계정이에요" 안내를 띄운다.
   (auth.js의 정지 안내는 로그인 직후 프로필 조회로 이미 표시하고 있음)

관리자 밴 걸기: `/admin` 페이지 버튼이 기본 경로이고, 대시보드 Table Editor에서
`banned_until`/`banned_forever`를 직접 고쳐도 가드 트리거를 통과한다
(SQL 예시는 `schema.sql` 맨 아래 운영 메모 참고).
