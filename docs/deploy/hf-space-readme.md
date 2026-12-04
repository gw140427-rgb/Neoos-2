# Hugging Face Space 로 띄울 때의 README 앞부분 (예시)

Space 저장소에서는 최상위 `README.md` 맨 위에 YAML 블록이 있어야 Docker SDK 로
인식된다. 프로젝트 `README.md` 를 그대로 쓰면서 아래 블록만 맨 위에 붙이면 된다.

```yaml
---
title: NeoOS-2 Backend
emoji: 🐳
colorFrom: purple
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---
```

- `app_port` 를 바꾸면 같은 값을 Space Variables 의 `PORT` 에도 넣는다.
- `SPACE_ID` 가 있는 컨테이너에서 `PORT` 가 비어 있으면 엔트리포인트가 7860 을 고른다.
- Space Variables(런타임 환경변수)에 넣을 값 예시:

| 이름 | 값 |
| --- | --- |
| `NEOOS_SERVICE` | `ai` (Space 에서는 패널이 동작하지 않는다) |
| `AI_BASE_URL` | `https://api.groq.com/openai/v1` 등 |
| `AI_API_KEY` | Secrets 에 넣는다 |
| `AI_MODEL` | 제공자 콘솔의 현재 모델 id |
| `NEOOS_MCP_TOKEN` | `mcp` 를 쓸 때만, 32자 이상 |

2026-12 기준 Docker Space 는 PRO 계정에서만 만들 수 있고, Space 컨테이너에는
도커 소켓이 없어서 `NEOOS_SERVICE=podroid` 패널은 `/health` 외에는 응답하지 못한다.
자세한 내용은 `docs/deploy/docker.md`.
