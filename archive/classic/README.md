# NeoOS Classic 전시관

2026년 2월~10월의 초창기 NeoOS(현 [neoos-classic](https://github.com/gw140427-rgb/neoos-classic) 저장소)에서, 이 저장소(Neoos-2)에 없던 것들만 골라 옮겨 둔 곳이다. 원본은 neoos-classic에 그대로 보존돼 있고, 여기는 본진에서 바로 볼 수 있게 가져온 사본이다.

## 구성

- `pc-edition/` — NeoOS PC Edition. Archiso 기반 x86_64 라이브 ISO 빌드 스크립트(`build.sh`)와 웰컴 프로그램. 커널부터 직접 짜는 지금의 NeoOS(os-project)와는 다른, 리눅스 배포판 포장 방식의 시도였다.
- `python-cli/` — 제일 오래된 층인 Python 커맨드 셸 `Neoos.py` (v0.5.0 Beta, 계정 시스템·SQLite 저장·웹 터미널 VPS 모드)와 그 테스트 45개(`test_neoos.py`).
- `ai-room/` — Termux용 YangYang AI Room 원본 풀버전. 메뉴 런처(`ai-room.sh`)와 AI 도구 통합 설치 스크립트(`install-ai.sh`), 백업·업데이트 스크립트, ChatGPT MCP 서버. `archive/tools/termux-ai/`에 있는 것은 이 원본의 후기 축소판이다.
- `CHANGELOG.md` — 클래식 시절의 변경 기록 원본.

## 가져오지 않은 것

클래식의 브라우저 UI(React 앱), Podroid 컨테이너 구성, 계정·약관 등은 Neoos-2에 같은 역할의 현행 버전이 있어 중복이라 옮기지 않았다.
