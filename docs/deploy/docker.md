# NeoOS-2 백엔드 도커 배포

`Dockerfile` 하나로 네 가지 백엔드를 같은 이미지에서 띄운다. 무엇을 올릴지는
`NEOOS_SERVICE` 하나로 고르고, 포트는 어디서나 `PORT` 로 정해진다.

| `NEOOS_SERVICE` | 엔트리포인트 | 엔드포인트 | 필요한 것 | 어디서 쓸 수 있나 |
| --- | --- | --- | --- | --- |
| `podroid` (기본) | `podroid_vps_server.py` | `/health`, `/api/instances…` | 호스트 Docker 데몬(소켓) | 도커가 있는 곳: EC2·VPS·Podroid |
| `status` | `vps_server.py` | `/health`, `/api/status` | 호스트 Docker 데몬(소켓) | 위와 같음 |
| `mcp` | `neoos_mcp.py` | `/mcp` (streamable-http) | 32자 이상 `NEOOS_MCP_TOKEN` | 어디서나 (SQLite 는 휘발성) |
| `ai` | `neo_ai_server.py` | `/health`, `/chat` | `AI_BASE_URL`(+`AI_API_KEY`) | 어디서나 |

> 사이트의 `/api/instances` 게이트웨이(`api/instances.js`)가 기대하는 백엔드는
> `podroid` 하나다. 브라우저 → (Supabase 로그인 토큰 검증, Vercel) →
> `NEOOS_BACKEND_URL` + `NEOOS_API_TOKEN` → 컨테이너의 `/api/instances`.
> `NEOOS_BACKEND_URL`에는 **`/api` 없이** 호스트 루트를 넣는다.
> 예: `https://neo.example.com` 또는 `http://192.168.0.10:8000`.

## 가장 빠른 연결 (2개 값 + 한 줄)

1. 서버(도커가 있는 기기)에서 이 한 줄로 패널을 켠다.

       docker build -t neoos-2 . && docker run -d --name neoos-api --network host -e NEOOS_API_TOKEN=<토큰> -v /var/run/docker.sock:/var/run/docker.sock neoos-2

   도커가 이미 있는 폰/서버라면 `python3 podroid_vps_server.py` 한 줄이면 된다.

2. Vercel 프로젝트 → Settings → Environment Variables 에 **딱 두 개**를 넣고 재배포한다.

       NEOOS_BACKEND_URL=https://내-서버-주소     # 끝에 /api 없이
       NEOOS_API_TOKEN=긴-비밀-문자열            # 위 -e 값과 같은 문자열

3. `https://내-서버-주소/health` 가 `{"status":"ok","provider":"podroid"}` 인지 확인한다.
   사이트의 `/admin` (관리자 세션, 숨겨진 잠금 해제 `?unlock=1`) → 호스팅 관리에서
   **상태·목록 새로고침**이 초록이면 연결 끝이다.

`main` 에 머지하면 Vercel이 `docs/` 를 자동으로 다시 배포한다. HTML 은
`Cache-Control: public, max-age=0, must-revalidate` 로 응답하므로, 내용이 바뀌면
새로고침만 해도 최신 페이지가 뜬다(예전 페이지가 캐시에 남지 않는다).

## 포트 규칙

| 환경 | 값 | 설명 |
| --- | --- | --- |
| `PORT` 지정 | 그 값 | 가장 우선 |
| Hugging Face Space (`SPACE_ID` 존재, `PORT` 없음) | `7860` | Space 기본 포트 |
| 그 밖 (EC2·Render·Railway·compose) | `8000` | 이미지 기본값 |

- `ai` 서비스는 내부적으로 `NEO_PORT=$PORT` 로 넘긴다(예전 기본값 8091).
- compose 에서 `ai` 는 `AI_PORT`(기본 8091), `mcp` 는 `MCP_PORT`(기본 8000)를 쓴다.
- 이미지 `EXPOSE` 는 `8000 7860` 둘 다다.

## 환경변수

### 패널 (`podroid`)

| 변수 | 기본 | 뜻 |
| --- | --- | --- |
| `PORT` / `HOST` | `8000` / `0.0.0.0` | 듣는 주소 |
| `NEOOS_API_TOKEN` | 비어 있음(공개!) | 베어러 토큰. **공개 호스트면 반드시 설정** |
| `NEOOS_NODE_NAME` | `Podroid` | 콘솔에 보이는 노드 이름 |
| `NEOOS_ALLOWED_ORIGINS` | 비어 있음 | 추가 허용 오리진(쉼표). 기본은 `https://neoos-2.vercel.app` + localhost |
| `MAX_CONTAINERS` | `8` | 동시 게스트 슬롯 |
| `NEOOS_TTL_SECONDS` | `1800` | 게스트 수명 |
| `NEOOS_REAPER_INTERVAL` | `60` | 만료 정리 주기 |
| `PROTECTED_CONTAINERS` / `PROTECTED_PREFIXES` | `box` / `user-vps-` | 절대 중지·삭제 안 하는 컨테이너 |
| `NEOOS_GUEST_IMAGE` | `neoos-guest:latest` | Ubuntu/Debian 선택이 쓰는 게스트 이미지 태그 (로컬 태그라 pull 안 됨) |
| `NEOOS_GUEST_ALPINE_IMAGE` | `neoos-guest-alpine:latest` | Alpine 선택이 쓰는 초경량 게스트 이미지 태그 |
| `NEOOS_GUEST_CONTEXT` / `NEOOS_GUEST_ALPINE_CONTEXT` | `docker/guest` / `docker/guest-alpine` | 이미지별 빌드 컨텍스트 경로 |
| `NEOOS_GUEST_BUILD_COOLDOWN` | `300` | 게스트 이미지 빌드 실패 후 다시 시도하기까지 기다리는 초 |

### 게스트 이미지

게스트는 두 이미지 중 하나로 뜨고, 둘 다 폰에서 로컬로 빌드한다(태그를 pull 할 수 없다).
이미지가 없으면 패널이 백그라운드로 빌드하고, 그동안 create 는 503
`guest_image_building` 으로 바로 거절한다(콘솔이 끝날 때까지 자동으로 다시 보낸다).

| OS 선택 | 이미지 | 베이스 | 들어 있는 것 |
| --- | --- | --- | --- |
| `alpine` | `neoos-guest-alpine:latest` | `alpine:3.25` | sshd(2222, 키 전용), bash, curl, ca-certificates, iproute2 · ps/top/ping 은 BusyBox |
| `ubuntu` / `debian` | `neoos-guest:latest` | `ubuntu:26.04` | sshd(2222, 키 전용), curl, ca-certificates, iproute2, iputils-ping, procps |

Node.js·Python·git·dnsutils 는 일부러 넣지 않는다. 폰에서 그 빌드가 콘솔 요청
타임아웃(10분)을 넘겨서, 이미지가 생기기 전에 요청이 죽어 서버가 한 번도 안 떴다.
게스트 안에서 직접 설치한다 — Ubuntu/Debian `apt-get update && apt-get install -y python3`,
Alpine `apk add python3`.

실패한 빌드는 `failed` 상태와 원인을 기억하고 `NEOOS_GUEST_BUILD_COOLDOWN`(기본 300초)
동안 다시 시도하지 않는다 — 같은 Dockerfile 로 재빌드-503 무한 루프를 만들지 않기 위해서다.
원인은 `/api/instances` 의 `guest_image` / `guest_images` 에 나오고, create 는
503 `guest_image_build_failed` + `detail` · `retry_after` 로 답한다.

미리 만들어 두려면 폰에서:

```sh
docker build -t neoos-guest:latest docker/guest
docker build -t neoos-guest-alpine:latest docker/guest-alpine
```

### `/ai` (`ai`)

| 변수 | 기본 | 뜻 |
| --- | --- | --- |
| `AI_BASE_URL` | `http://127.0.0.1:11434/v1` | OpenAI 호환 베이스 URL. `/chat/completions` 는 코드가 붙인다 |
| `AI_API_KEY` | 비어 있음 | 업스트림 키. 로컬 Ollama 면 필요 없음 |
| `AI_MODEL` | `neo-2` | 업스트림 모델 이름 |
| `AI_MODELS` | 비어 있음 | 페이지 버튼별 매핑 JSON `{"neo-2.0":"…","neo-1-plus":"…","neo-1":"…"}` |
| `AI_FALLBACKS` | 비어 있음 | `[{"base_url":"…","model":"…","api_key":"…"}]` — 429·다운일 때 차례로 시도 |
| `AI_TIMEOUT` | `50` | 업스트림 타임아웃(초). Vercel 프록시 `maxDuration 60` 보다 짧게 |
| `AI_MAX_TOKENS` / `AI_TEMPERATURE` | 비어 있음 | 있으면 요청에 실어 보낸다 |
| `NEO_RATE_LIMIT` / `NEO_RATE_WINDOW` | `40` / `600` | IP당 요청 수 / 초 |

제공자 예시 (2026-12-04 에 콘솔·문서로 확인한 값):

```
# Groq (Free 플랜: 결제수단 없이 가입, 모델별 한도)
AI_BASE_URL=https://api.groq.com/openai/v1
AI_API_KEY=gsk_...
AI_MODEL=openai/gpt-oss-120b        # 또는 openai/gpt-oss-20b, qwen/qwen3.8-27b

# OpenRouter (무료 모델은 id 끝에 :free)
AI_BASE_URL=https://openrouter.ai/api/v1
AI_API_KEY=sk-or-v1-...
AI_MODEL=nvidia/nemotron-3.5-lightning:free   # 또는 google/gemma-4-31b-it:free,
                                              #      nvidia/nemotron-3-ultra-550b-a55b:free,
                                              #      openrouter/free (무료 모델 자동 선택)

# Google AI Studio (Gemini OpenAI 호환)
AI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
AI_API_KEY=<AI Studio 키>
AI_MODEL=gemini-4-hydrogen          # Free 티어 제공. gemini-3.8-flash, gemini-3.5-flash-lite 도 가능

# 로컬 Ollama
AI_BASE_URL=http://127.0.0.1:11434/v1
AI_MODEL=neo-2
```

무료 티어 확인 결과(2026-12-04):

| 제공자 | 무료 여부 | 확인된 한도·주의 |
| --- | --- | --- |
| Groq | Free 플랜 $0 (결제수단 불필요) | `openai/gpt-oss-120b`·`gpt-oss-20b`·`qwen/qwen3.8-27b` 각 30 RPM / 1,000 RPD / 8K TPM / 200K TPD. **TPM 8K 는 12개 메시지 대화에서 금방 걸린다** (429 → `AI_FALLBACKS` 권장) |
| OpenRouter | `:free` 모델 한정 무료 | 2026-12-04 라이브 목록 기준 무료 15개. 무료 모델은 일일 한도가 있고 유료 모델과 속도가 다르다 |
| Google AI Studio | `gemini-4-hydrogen` 무료 | Free 티어는 입력·출력 무료지만 **내용이 제품 개선에 쓰인다**(유료 티어는 제외). `gemini-4-carbon`·`gemini-4-neon`·`gemini-4-argon` 은 유료 전용 |
| Ollama(로컬) | 무료 | 이 이미지에는 모델이 없다. 호스트의 Ollama 에 붙일 때만 |

`gemini-2.5-flash`·`gemini-2.5-pro` 는 더 이상 선택할 수 없고 각각
`gemini-3.5-flash-lite`·`gemini-3.8-flash` 로 자동 라우팅된다(2026-12-04 문서 기준).

모델 id 는 제공자마다 자주 바뀌므로 배포할 때 콘솔에서 확인해 넣는다. `/health` 가
`upstream`·`upstream_model`·`ok` 를 돌려주니 그걸로 바로 확인할 수 있다.
`AI_API_KEY` 가 없고 업스트림이 원격이면 `/health` 의 `ok` 가 `false`, `/chat` 은
`503 ai_not_configured` 로 답한다.

### MCP (`mcp`)

| 변수 | 기본 | 뜻 |
| --- | --- | --- |
| `NEOOS_MCP_TOKEN` | 비어 있음 | 32자 이상. HTTP 모드에서 이게 없으면 앱이 종료한다 |
| `NEOOS_MCP_TRANSPORT` | `streamable-http` | 엔트리포인트가 넣어 준다 |
| `NEOOS_DB_PATH` | `/data/neoos.sqlite3` | SQLite 경로 |

## 빠른 시작: AWS EC2

```sh
# EC2(Rocky/Ubuntu)에서
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
sudo usermod -aG docker "$USER" && newgrp docker

git clone https://github.com/gw140427-rgb/Neoos-2.git && cd Neoos-2
cp .env.example .env
python3 -c "import secrets; print('NEOOS_API_TOKEN=' + secrets.token_urlsafe(32))" >> .env
stat -c %g /var/run/docker.sock          # 나온 숫자를 .env 의 DOCKER_GID 에

docker compose up -d --build panel
curl -s localhost:8000/health            # {"status": "ok", "provider": "podroid"}
```

- 보안 그룹에서 8000(또는 7860)을 열고, 게스트가 쓰는 `8101–8199` 도 필요하면 연다.
- HTTPS 를 쓰려면 앞에 Caddy/Nginx 를 두고 `NEOOS_BACKEND_URL=https://…` 로 건다
  (게이트웨이가 서버 간 호출이라도 토큰이 평문으로 흐르지 않게).
- Vercel 프로젝트 환경변수에 `NEOOS_BACKEND_URL`, `NEOOS_API_TOKEN` 을 넣고 재배포.
- `ai` 를 같은 호스트에 올리려면 `.env` 에 `AI_*` 를 채우고
  `docker compose --profile ai up -d --build ai`.

## Hugging Face Space

1. Space 를 Docker SDK 로 만든다. README 맨 위 YAML 에 `sdk: docker` 와
   `app_port: 7860` 이 필요하다(예시: `docs/deploy/hf-space-readme.md`).
2. Settings → Variables/Secrets 에 `NEOOS_SERVICE`, `PORT=7860`, `NEOOS_API_TOKEN`,
   `AI_*` 등을 넣는다(값은 런타임 환경변수로 들어간다).
3. 포트는 `PORT` 를 안 넣어도 `SPACE_ID` 를 보고 7860 으로 뜬다.

주의(2026-12 확인):

- **Docker Space 는 유료(PRO) 계정에서만 만들 수 있다.** 무료 계정은 Static Space 만
  무료다(HF 문서 "Static Spaces are free for everyone. Gradio and Docker Spaces run on
  compute and require a paid plan to create").
- **Space 에는 도커 소켓이 없다.** 그래서 `podroid`/`status` 는 `/health` 만 살아 있고
  컨테이너 목록·생성은 `docker_error` 로 실패한다(사이트는 로컬 엔진으로 떨어진다).
  Space 에서 의미 있는 건 `ai`(외부 API 사용)와 `mcp`(SQLite 는 재시작하면 사라짐)뿐이다.
- 컨테이너는 uid 1000 으로 돌고, `/data` 는 영구 저장소를 붙였을 때만 유지된다.

## Render / 그 밖의 PaaS

- New → Web Service → Docker, 저장소 연결, Health Check Path `/health`.
- Render 가 주는 `PORT` 를 그대로 쓰므로 포트 설정은 필요 없다.
- 여기도 도커 소켓이 없어서 `podroid` 패널은 못 쓴다. `ai` 용도로만.
- 무료 플랜은 일정 시간 요청이 없으면 잠들고, 깨어날 때 첫 요청이 느리다.

## 확인

```sh
curl -s localhost:8000/health                     # 패널: {"status":"ok","provider":"podroid"}
curl -s -o /dev/null -w '%{http_code}\n' localhost:8000/api/instances   # 토큰 없으면 401
curl -s -H "Authorization: Bearer $NEOOS_API_TOKEN" localhost:8000/api/instances | head -c 300
curl -s localhost:8091/health                     # ai: ok/upstream/upstream_model
docker inspect --format '{{.State.Health.Status}}' neoos-2-panel-1
```

## 문제 해결

| 증상 | 원인 / 해결 |
| --- | --- |
| `/api/instances` 가 401 | `NEOOS_API_TOKEN` 이 게이트웨이의 `NEOOS_API_TOKEN` 과 다름 |
| `/api/instances` 가 500 `docker_error` | 소켓 미마운트 또는 권한. `group_add` 의 `DOCKER_GID` 확인 |
| 게스트 포트가 사이트에서 안 열림 | 호스트 네트워크가 아니면 8101–8199 가 컨테이너 안에만 게시된다. `network_mode: host` 사용 |
| create 가 503 `guest_image_build_failed` | 게스트 이미지 빌드 실패. `detail` 의 원인 확인 후 폰에서 `docker build -t neoos-guest(-alpine):latest docker/guest(-alpine)` 로 직접 빌드. `retry_after` 초 뒤에 자동 재시도된다 |
| `/ai` 가 "모델이 꺼져 있어요" | `/health` 의 `ok:false` → `AI_API_KEY`/`AI_BASE_URL` 확인 |
| `/ai` 가 "사용 한도" | 업스트림 429. `AI_FALLBACKS` 로 다른 제공자 붙이기 |
| 컨테이너가 바로 죽음 | `docker logs` 확인. `NEOOS_SERVICE` 오타, `NEOOS_MCP_TOKEN` 길이 등 |

## 보안

- `NEOOS_API_TOKEN` 을 비운 채 공개 IP 에 띄우지 않는다. 누구나 컨테이너를 만들고
  `exec` 로 셸을 얻는다.
- 게이트웨이는 Supabase 로그인 토큰을 확인하지만, 백엔드 자체는 토큰 하나만 본다.
  인터넷에 직접 노출하기보다 HTTPS 프록시 뒤에 두는 편이 낫다.
- `NEOOS_API_TOKEN`, `AI_API_KEY`, `NEOOS_MCP_TOKEN` 은 `.env` 에만 두고 커밋하지 않는다.
