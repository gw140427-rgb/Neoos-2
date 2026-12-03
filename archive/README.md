# archive/

더 이상 현역으로 개발하지 않는 옛 프로젝트들을 모아 둔 곳이다.
삭제한 게 아니라 보존만 하는 것이므로, 다시 쓸 일이 생기면 그대로 꺼내 쓰면 된다.

| 폴더 | 원래 위치 | 마지막 활성 | 왜 들어왔나 |
|---|---|---|---|
| kernel/ | `kernel/` | 2026-11-22 | NeoOS 초기 커널 사본. 현역 소스는 별도 저장소(os-project)에 있고 내용이 이미 갈라져서, 이 사본은 기록용으로만 남긴다. |
| android-neoos/ | `android-neoos/` | 2026-11-07 | 안드로이드용 NeoOS 런처 실험. 11월 초 이후 손대지 않았다. |
| android-launchers/ | `android-launchers/` | 2026-11-16 | 하츄핑 런처 등 안드로이드 런처 실험. 이후 정지 상태였다. |
| minecraft-addon/ | `minecraft-addon/` | 2026-11-16 | 마인크래프트 양양이 버디 애드온(BP/RP). 이후 정지 상태였다. |
| tools/ | `tools/` | 2026-11-16 | agent-bridge, termux-ai 같은 실험용 도구들. 사이트·서버 어디에서도 참조하지 않는다. |

주의: 위 폴더들을 빌드하던 GitHub Actions 워크플로(`android-neoos-launcher.yml`, `build-hachuping-launcher.yml`, `yangyang-pages.yml`의 트리거 경로)는 옛 경로를 그대로 참조하고 있다. 워크플로 파일은 건드리지 않았으므로, 해당 워크플로들은 이제 자동으로 돌지 않는다(수동 실행 시에도 옛 경로가 없어 실패한다). 다시 살리려면 워크플로 경로를 `archive/...`로 고쳐야 한다.
