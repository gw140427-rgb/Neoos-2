# NeoOS

커널부터 직접 만드는 장난감 OS. 이름: NeoOS (2026-11-20 확정).

## 목표 사양 (타깃 머신)

- CPU: ARM64 (AArch64)
- RAM: 최소 512MB, 권장 1GB
- 저장공간: 최소 64MB (커널 자체는 수 MB)
- 화면: 1024x768 프레임버퍼
- 입력: virtio 키보드+태블릿 (시리얼은 폴백으로 유지)
- 실행 환경: QEMU virt → 이후 폰 Vectras VM

설계 원칙: 가볍게. 폰 에뮬레이션(Vectras, KVM 없음)에서도 돌아야 한다.

## 부가 사양

- 부팅 방식: QEMU -kernel 직접 로드 (UEFI 아님)
- CPU 코어: 싱글코어로 시작, 멀티코어는 나중
- 그래픽 가속: 없음, 소프트웨어 렌더링만 (프레임버퍼에 직접 그림)
- 네트워크: 초기 없음, 이후 virtio-net
- 저장장치: 초기엔 램만 사용, 이후 virtio-blk
- 사운드: 없음 (계획 없음)
- USB: 나중 단계
- 타이머: ARM generic timer
- 종료/재부팅: PSCI 호출
- 보안부팅: 없음

## 진행 상황

- 1단계: 부팅 + 시리얼 출력 — 완료 (2026-11-20, QEMU 검증)
- 2단계: 시리얼 입력 + 에코 (neo> 프롬프트) — 완료 (2026-11-20, QEMU 검증)
- 3단계: ramfb 프레임버퍼 화면 출력 — 완료 (2026-11-20, 스크린샷 검증: 배경+패널+"NeoOS" 글자. 고친 것 3개: fw_cfg 설정은 DMA로 써야 함, -mgeneral-regs-only, DMA 구조체 volatile)
- 4단계: 타이머/인터럽트 — 완료 (2026-11-20, GIC+ARM generic timer로 1초마다 tick 1~14 확인, 에코와 동시 동작)
- 5단계: 메모리 관리 — 완료 (2026-11-20, 4KB 페이지 비트맵 할당자 자체 테스트 통과: 할당/해제/재사용/패턴 검증, 124MB 관리)
- 6단계: 프로세스/스케줄링 — 완료 (2026-11-20, tick마다 강제 전환되는 선점형 멀티태스킹 검증: 에코 루프와 B 카운터 1~210 동시 실행)
- 7단계: 파일시스템 + 셸 — 완료 (2026-11-20, RAM 파일시스템 + help/ls/write/cat/rm/mem/clear 셸 검증. 1~7단계 사다리 전부 완료)
- 확장: UEFI 부트로더(uefi/loader.c)로 커널을 디스크 이미지(neoos.img, 64MB GPT+ESP)에서 부팅 — 완료 (2026-11-20, AAVMF 자동 부팅 + 화면/셸 검증)
- 부팅 견고성 수정 (2026-11-22): 폰 Vectras(ARM64 VM)에서 커널 진입 즉시 Synchronous Exception으로 죽던 문제. 원인: EDK2가 EL2로 핸드오프하는 환경(QEMU virt,virtualization=on으로 재현)인데 로더는 SCTLR_EL1만 끄고 커널은 EL1·MMU-off 핸드오프를 가정했음. 수정: boot.S가 CurrentEL을 보고 EL2/EL3면 EL1으로 정식 강등(eret), EL1에서 MMU를 직접 끄고 벡터를 조기에 설치, 스택 주소는 리터럴 로드 없이 PC-relative로 계산. 로더도 실행 중인 레벨의 SCTLR를 끄도록 수정. virtualization=on / cpu max+512MB 조합 포함해 GUI 부팅 검증 완료. 별개로 GICv3 머신에서는 기존 GICv2 드라이버가 나중에 데이터 중단으로 멈추는 한계가 그대로 있음(진입 크래시와 무관, 미해결).
- 8단계: GUI — 완료 (2026-11-22, QEMU 검증: 공개 도메인 8x8 전체 ASCII 폰트, virtio-input 드라이버(태블릿 절대좌표+키보드, virtio-mmio legacy), 창 관리자(상단바 시계, 제목줄 드래그, 클릭 포커스/올리기, 전체 다시그리기로 끌림 자국 없음), 시스템 앱 4종 — 터미널(기존 셸 연결)/시스템 정보/파일/설정(바탕화면 배경색 4종). -kernel 부팅과 UEFI 디스크 이미지 부팅 양쪽에서 화면+입력(커서 이동·타이핑·클릭·드래그) 검증. 고친 것 2개: virtio-mmio 슬롯 간격이 0x1000이 아니라 0x200(32개)인 것, legacy virtqueue는 GuestPageSize를 먼저 써야 PFN이 실제 주소로 해석되는 것)
- 8.2: virtio-gpu 디스플레이 — 완료 (2026-11-22, QEMU 검증). Vectras 실기에서 커널은 뜨는데 ramfb 화면이 안 보이던 문제 대응. virtio-mmio 슬롯에서 DeviceID 16(GPU)을 찾아 controlq로 GET_DISPLAY_INFO → RESOURCE_CREATE_2D(기존 fb[]를 backing으로 연결) → SET_SCANOUT, 다시그릴 때마다 TRANSFER_TO_HOST_2D+RESOURCE_FLUSH. ramfb 장치가 아예 없는 virt,virtualization=on 설정에서 GUI 표시와 클릭 상호작용(설정 배경색 변경)까지 검증했고, GPU가 없으면 기존 ramfb로 폴백. 부팅 로그에 "display: virtio-gpu"/"display: ramfb"로 선택된 경로를 남김. Vectras가 GPU를 virtio-pci로 붙이는 경우는 미검증(현재는 mmio만).
- 8.6: C 코드 점검·버그 수정 + 시리얼 셸 정상화 — 완료 (2026-12-12, QEMU 검증). 이번에 고친 것과 근거:
  - **GUI 부팅 크래시 (원래 있던 버그)**: ramfb/virtio-gpu로 GUI를 켜면 `wm_init`의 구조체 대입에서 바로 Data abort(ESR `0x96000061`, DFSC=0x21 정렬 오류)로 죽었음. MMU를 끈 상태에서는 모든 접근이 Device-nGnRnE로 취급돼 정렬되지 않은 접근이 폴트가 나는데, GCC가 `struct window` 초기화를 정렬 안 맞는 8바이트 store로 합쳐 버린 탓. → `-mstrict-align`으로 컴파일, boot.S에서 SCTLR_EL1.A도 함께 클리어. 수정 전 커널을 같은 툴체인으로 빌드하면 동일하게 죽고, 수정 후에는 GUI가 뜨는 것을 확인(스크린샷 `screen8.6-gui.png`).
  - **램 크기를 찍어서 알아냄**: 예전엔 RAM 끝을 `0x48000000`(128MB)으로 박아 둬서, 더 큰 머신에서는 메모리를 버리고 더 작은 머신(`-m 64`)에서는 RAM 밖 페이지를 내줘 첫 접근이 Data abort였음. QEMU의 ELF `-kernel` 부팅은 DTB를 x0로 주지 않아서, `0x40000000`부터 2MB 간격으로 마커를 쓰고 읽어 보는 방식으로 측정. RAM이 없는 주소에서 나는 Data abort는 동기 예외 핸들러가 "복구 가능"으로 처리해 다음 주소로 넘어감(프로브 중일 때만, FAR이 RAM_BASE 이상일 때만). 페이지 비트맵도 1GB까지 커버하도록 키움. 검증: `-m 64/128/256/512/1024`에서 각각 60/124/252/508/1020MB로 정확히 잡힘.
  - **시리얼 셸**: 배경 태스크가 초당 수십 줄 `B: n`을 찍어 셸을 덮던 문제 제거(카운터만 세고 `tasks` 명령으로 확인), tick 출력은 `tick on|off`로 기본 꺼짐, LF만 보내던 출력을 CRLF로, TX FIFO 가득 참 대기 추가, 라인 편집(백스페이스·Ctrl-C·Ctrl-U·ESC 시퀀스 무시), `clear`는 시리얼에서 ANSI(ESC[2J ESC[H)로 화면 지움(예전엔 시리얼에서 프레임버퍼를 다시 그렸음).
  - **타이머 tick 1초 → 100ms**: 스케줄러가 tick마다 태스크를 바꾸므로 1초 tick에서는 입력이 최대 1초 동안 멈춰 있었다. 10Hz로 올려 셸 응답 지연을 100ms 이하로 줄였고, 시계·uptime은 `ticks / 10`으로 초를 표시한다(로그의 tick 수만 10배).
  - **셸 명령 추가**: `ver`/`uname`, `echo`, `info`(버전·CPU MIDR·RAM·타이머·스케줄러·디스플레이·FS), `uptime`, `tasks`, `tick on|off`, `reboot`/`halt`(PSCI SYSTEM_RESET/SYSTEM_OFF — EL2 유무로 HVC/SMC 선택).
  - **예외 리포트**: ESR의 EC를 디코드해서 종류·ISS·ELR·FAR·SPSR을 찍고, SError 벡터도 생김(예전엔 조용히 멈춤). 동기 예외 진입 루틴이 레지스터 프레임을 저장/복구하지 않아 복구 후 레지스터가 깨지던 것도 같이 고침(IRQ와 같은 272바이트 프레임 공유).
  - **기타**: `.bss`를 boot.S에서 직접 0으로 채움(UEFI 핸드오프가 0을 보장하지 않음), 링커 스크립트를 R-X/RW 두 세그먼트로 나눠 RWX 경고 제거, `memcpy/memset/memmove/memcmp` 자체 제공(-nostdlib/-fno-builtin), `page_free` 범위 검사, `buf_add`에 버퍼 크기 전달(작은 스택 버퍼 오버플로 방지), FS 시드 파일을 시리얼/GUI 양쪽에서 동일하게, GUI에서 다른 창이 포커스여도 시리얼 키가 터미널로 들어가게, UEFI 로더의 짧은 읽기/ELF 헤더 범위 검사.
  - 빌드: `-Wall -Wextra` 경고 0, 링커 경고 0.

## 셸 명령 (8.6)

| 명령 | 설명 |
| --- | --- |
| `help` (`?`) | 명령 목록 |
| `ver`, `uname` | 버전·빌드 시각·부팅 EL |
| `echo <text>` | 입력한 텍스트 그대로 출력 |
| `clear` (`cls`) | 화면 지우기 (시리얼은 ANSI, GUI는 터미널만) |
| `ls` | RAM 파일시스템 목록 |
| `write <name> <text>` | 파일 생성/덮어쓰기 (파일당 64KB) |
| `cat <name>` | 파일 내용 |
| `rm <name>` | 파일 삭제 |
| `mem` | 페이지 할당자 상태 |
| `info` | 버전·CPU·RAM·타이머·스케줄러·디스플레이 |
| `uptime` | 부팅 후 경과 |
| `tasks` | 태스크 2개/전환 횟수/아이들 카운터 |
| `tick on\|off` | 타이머 tick 출력 켜기/끄기 (기본 꺼짐) |
| `reboot`, `halt` | PSCI 리셋/전원 끄기 |

## 빌드/실행

필요 패키지(Debian/Ubuntu 기준): `gcc-aarch64-linux-gnu`, `qemu-system-arm`.

```
make                 # 경고 없이 kernel.elf 생성
make run             # 시리얼 셸 (디스플레이 장치 없음)
make run-gui         # ramfb + virtio tablet/keyboard, GUI (VNC :99)
```

`-m`으로 램 크기를 바꿔도 커널이 실제 크기를 재서 잡는다 (`qemu-system-aarch64 ... -m 512`).
시리얼만 쓰려면 `-nographic -nic none`, GUI까지 보려면 `-device ramfb -device virtio-tablet-device -device virtio-keyboard-device`.
GUI에서 ESC를 누르면 시리얼 셸로 돌아온다.
