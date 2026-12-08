# NeoOS Classic 전시관

2026년 2월~10월의 초창기 NeoOS(현 [neoos-classic](https://github.com/gw140427-rgb/neoos-classic) 저장소)에서, 이 저장소(Neoos-2)에 없던 것들만 골라 옮겨 둔 곳이다. 원본은 neoos-classic에 그대로 보존돼 있고, 여기는 본진에서 바로 볼 수 있게 가져온 사본이다.

## 구성

- `pc-edition/` — NeoOS PC Edition. Archiso 기반 x86_64 라이브 ISO 빌드 스크립트(`build.sh`)와 웰컴 프로그램. 커널부터 직접 짜는 지금의 NeoOS(os-project)와는 다른, 리눅스 배포판 포장 방식의 시도였다.
- `python-cli/` — 제일 오래된 층인 Python 커맨드 셸 `Neoos.py` (v0.5.0 Beta, 계정 시스템·SQLite 저장·웹 터미널 VPS 모드)와 그 테스트 45개(`test_neoos.py`).
- `ai-room/` — Termux용 YangYang AI Room 원본 풀버전. 메뉴 런처(`ai-room.sh`)와 AI 도구 통합 설치 스크립트(`install-ai.sh`), 백업·업데이트 스크립트, ChatGPT MCP 서버. `archive/tools/termux-ai/`에 있는 것은 이 원본의 후기 축소판이다.
- `CHANGELOG.md` — 클래식 시절의 변경 기록 원본.
- `web/` — 클래식 사이트(neoos-beryl.vercel.app)의 소스. React/Vite 앱(`src/`)과 빌드 설정. 본진 사이트(정적 HTML)와 구조가 달라 실행용이 아닌 보존·참고용 사본이다.
- `yangyang-core/` — 웹 터미널·데스크톱 서버 쪽 파이썬 코드(`server.py`, `desktop.py`)와 테스트 20개. `python-cli/`와 짝을 이룬다.
- `phonebridge/` — 폰 연동 안드로이드 앱(Kotlin)과 그 서버.
- `linux-container/` — Podroid/Docker Debian 컨테이너 구성과 `bridge.py`. 지금의 NeoVPS 백엔드(podroid_vps_server.py)의 조상이다.

## 가져오지 않은 것

클래식의 CI 워크플로, 다운로드 페이지 자산, 루트 문서 등은 저장소 운영 전용이라 옮기지 않았다. 계정·약관 같은 중복 문서는 현행 버전이 본진에 있다.
