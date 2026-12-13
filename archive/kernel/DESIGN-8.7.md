# NeoOS 8.7 설계 초안 — NEOFS 영구 저장 + virtio-net

상태: 설계만. 코드 수정·커밋·푸시 없음.
기준: `archive/kernel/kernel.c` 8.6 (커밋 `5d14051` 포함), 1815줄 단일 파일.
목표는 두 개뿐이다.

1. **NEOFS 영구 저장**: virtio-blk 디스크 위 단순 파일시스템을 `/`에 마운트하고,
   재부팅을 2회 해도 파일이 유지된다.
2. **virtio-net**: ARP/IPv4 → ICMP → UDP → TCP 순서로 쌓아서
   게이트웨이 ping, DNS 질의, HTTP GET이 된다.

원칙은 기존과 같다. 가볍게, 폰 에뮬레이션(Vectras, KVM 없음)에서도 돌아야 한다.
새 추상화 계층(VFS, 소켓 API, DHCP, 디렉터리)은 만들지 않는다.

---

## 1. 현재 상태 (8.6 코드 확인 결과)

### 있는 것

| 영역 | 상태 | 근거 |
|---|---|---|
| virtio-mmio 전송 | legacy(QueuePFN)와 modern(주소+QueueReady) 양쪽 동작. 32개 슬롯 `0x0a000000 + 0x200*i` 스캔, MagicValue `0x74726976` 확인 | `vi_init_one()` / `vi_init()`, `gpu_init_one()` |
| virtio-input | DeviceID 18, eventq 1개, 폴링(`vi_poll`) | `vi_setup_queue()` |
| virtio-gpu | DeviceID 16, controlq 1개, 동기 명령(디스크립터 체인 + 폴링 완료) | milestone 8.2 섹션 |
| 페이지 할당자 | 4KB 페이지, 비트맵, `page_alloc()`은 0으로 채워 반환, 최대 1GB | `mem_init()`, `page_alloc()`, `page_free()` |
| RAM 파일시스템 | 파일 16개, 이름 28자, 파일당 16페이지=64KB, 평평한 구조(디렉터리 없음) | `struct fs_file`, `fs_files[FS_MAX_FILES]` |
| FS API | `fs_find` / `fs_create`(덮어쓰기 시 truncate) / `fs_append_byte` / `fs_delete` / `fs_count` / `fs_seed_all` | milestone 7 섹션 |
| 셸 파일 명령 | `ls`, `write <name> <text>`, `cat <name>`, `rm <name>` 동작. 시리얼 셸과 GUI 터미널이 `shell_exec()` 공유 | `shell_exec()` |
| GUI 파일 앱 | `fs_files` 배열을 직접 읽어 목록 표시 | 파일 앱 그리기 코드 |
| 타이머 | 10Hz tick, `ticks`, `uptime_seconds()` | `TICK_HZ 10` |
| 재부팅 | PSCI SYSTEM_RESET / SYSTEM_OFF, SMC→HVC 순서 | `psci_call()` (5d14051) |

### 없는 것 (8.7에서 만들 것)

- **virtio-blk 드라이버 없음** (DeviceID 2를 찾는 코드가 없음).
- **NEOFS 없음.** 파일은 전부 RAM이라 재부팅하면 `fs_seed_all()`의
  `hello.txt` / `about.txt`만 다시 생기고 나머지는 사라진다.
- **virtio-net 드라이버 없음** (DeviceID 1). Makefile `run` 타깃은 `-nic none`.
- 마운트 개념 없음. 경로(`/`) 개념도 없음. 파일 이름에 `/`를 넣는 것도 막지 않는다.
- 디스크 이미지 생성/실행 타깃이 Makefile에 없음.

### 설계에 영향을 주는 기존 제약

- **MMU 꺼짐 + `-mstrict-align`**: 모든 접근이 Device-nGnRnE 취급이라
  정렬 안 맞는 접근이 폴트난다. 디스크/네트워크 구조체를 `packed` 캐스팅으로
  읽으면 안 되고, 바이트 단위 직렬화 헬퍼(리틀엔디언 put/get)를 써야 한다.
- **단일 파일 커널**: 섹션 주석으로 구분하는 기존 방식을 따른다.
  새 파일 분리는 하지 않는다 (빌드 구조 변경 비용 > 이득).
- **폴링 방식**: 인터럽트 기반 virtio 완료 처리가 없다. blk/net도 폴링으로 간다.
  단, 셸 입력 루프(`shell()`)는 `uart_getc()`에서 블로킹이라 백그라운드 폴링
  지점이 없다. 그래서 8.7 네트워크 명령은 전부 **동기 실행**(명령 안에서
  송신→폴링 수신→타임아웃)으로 설계한다.
- **큐 메모리**: input은 정적 `vq_mem[2][8192]`, gpu도 정적 버퍼를 쓴다.
  blk/net도 정적 정렬 버퍼로 간다. `page_alloc()`은 데이터 버퍼에만 쓴다.
- **전송 코드 중복**: input과 gpu가 큐 설정을 각자 구현하고 있다.
  세 번째, 네 번째 드라이버를 또 복붙하면 유지가 안 되므로 0단계에서 공통화한다.

---

## 2. 전체 구조

```
shell_exec() ── ls/write/cat/rm/mkfs ── fs_* API ──┬─ NEOFS (디스크 마운트 시)
                                                   └─ RAM FS (폴백, 기존 코드)
shell_exec() ── netinfo/ping/dns/http ── net_* ── eth/arp/ip/icmp/udp/tcp
                                                        │
virtio-mmio 공통 전송 (vmmio_*) ── blk(DeviceID 2) / net(DeviceID 1)
                                └─ input(18) / gpu(16) 기존 드라이버도 이걸 사용
```

- FS API 시그니처는 유지한다. 셸과 GUI는 백엔드가 RAM인지 디스크인지 모른다.
  단, GUI 파일 앱이 `fs_files`를 직접 읽는 부분은 접근자 함수로 바꿔야 한다.
- 마운트 상태는 전역 하나로 둔다: `fs_backend = FS_RAM | FS_NEOFS`.
  부팅 로그와 `info` 명령에 어느 쪽인지 찍는다. 조용히 폴백하면
  "저장했는데 사라졌다"는 혼란이 생기므로 폴백은 반드시 눈에 보이게 한다.

---

## 3. 단계별 계획

각 단계는 독립적으로 검증 가능하고, 실패해도 이전 단계 상태로 되돌릴 수 있게 자른다.

### 0단계: virtio-mmio 공통 전송 추출 (리팩터링, 동작 변화 없음)

- 파일: `kernel.c` (input/gpu 섹션 앞), `Makefile` 변경 없음.
- 함수:
  - `struct vq { desc/avail/used 포인터, qn, avail_idx, used_idx }` —
    지금 `struct vi_dev`와 gpu 구조체에 흩어진 필드를 공통 구조체로.
  - `vmmio_find(device_id)` — 32슬롯 스캔해서 MagicValue+DeviceID 일치하는
    첫 슬롯 반환 (input처럼 여러 개 필요한 경우를 위해 `vmmio_find_n(id, n)`).
  - `vmmio_init(r, features_word0, features_word1)` — reset→ACK→DRIVER→
    (modern이면) FEATURES_OK 확인까지. 실패 시 -1.
  - `vq_setup(r, version, queue_index, qn, mem)` — 기존 `vi_setup_queue()`의
    legacy/modern 분기를 일반화. 큐 인덱스를 인자로 받는 게 핵심
    (net은 RX=0, TX=1 두 큐가 필요).
  - `vq_kick(r, queue_index)`, `vq_poll_used(vq)` — used 링에서 완료 1건 회수.
- 위험: 동작 중인 input/gpu를 건드리는 단계라 회귀 위험이 제일 크다.
  그래서 이 단계만 따로 커밋하고 GUI 입력/표시를 다시 검증한 뒤 넘어간다.
- 검증: `make run-gui`로 태블릿 클릭·키보드 입력·화면 표시가 8.6과 동일.
  `make run` 시리얼 셸 정상. `-Wall -Wextra` 경고 0.

### 1단계: virtio-blk 읽기 전용 프로브

- 파일: `kernel.c` 새 섹션 `/* --- milestone 8.7: virtio-blk --- */`,
  `Makefile`에 `run-disk` 타깃과 디스크 이미지 규칙 추가.
- 함수:
  - `blk_init()` — DeviceID 2 탐색, feature 협상
    (`VIRTIO_F_VERSION_1` + `VIRTIO_BLK_F_FLUSH`(bit 9) 요청,
    `VIRTIO_BLK_F_RO`(bit 5)는 읽기만 해서 기록),
    config space 오프셋 0의 `capacity`(u64, 512바이트 섹터 수) 읽기.
  - `blk_rw(sector, buf, write)` — 요청 헤더(type, reserved, sector u64) +
    데이터(4096바이트) + status 바이트, 디스크립터 3개 체인.
    type: IN=0, OUT=1. 완료는 used 링 폴링 + tick 기반 타임아웃(약 2초).
  - `blk_flush()` — type=4(FLUSH) 요청. feature가 거부됐으면 no-op이 아니라
    "flush 없음"을 로그에 남긴다 (영구성 보장 수준이 달라지므로).
- 셸: `info`에 `disk <capacity MB> (virtio-blk)` 한 줄 추가. 아직 FS 연결 없음.
- Makefile:
  ```
  disk.img:
      qemu-img create -f raw disk.img 16M
  run-disk: kernel.elf disk.img
      qemu-system-aarch64 -machine virt -cpu cortex-a57 -m 128 -nographic \
        -nic none -drive if=none,id=hd,file=disk.img,format=raw \
        -device virtio-blk-device,drive=hd -kernel kernel.elf
  ```
  주의: `virtio-blk-device`는 mmio, `virtio-blk-pci`는 PCI다.
  현재 커널은 mmio만 보므로 반드시 `-device` 쪽을 쓴다.
- 위험: legacy 전송에서 config space의 capacity를 32비트 단위로 두 번 읽는
  순서, 디스크립터 체인의 `next`/`flags`(WRITE 비트는 status와 IN 데이터에만).
  섹터 번호 u64를 헤더에 리틀엔디언으로 넣는 것.
- 검증: `make run-disk` 부팅 로그에 capacity가 16MB(32768섹터)로 찍힌다.
  디스크 없이 `make run` 하면 "virtio-blk: none" 로그 후 기존처럼 부팅한다.

### 2단계: NEOFS 포맷 + 마운트 + 읽기

디스크 레이아웃 (블록 = 4096바이트 = 섹터 8개):

| 블록 | 내용 |
|---|---|
| 0 | 슈퍼블록 |
| 1 | 블록 비트맵 (4096바이트 = 32768블록 = 128MB까지 커버) |
| 2 | 루트 디렉터리 (고정 16엔트리) |
| 3.. | 데이터 블록 |

슈퍼블록 필드 (전부 리틀엔디언, 바이트 오프셋으로 직렬화):
`magic "NEOFS1\0\0"`(8), `version u32=1`, `block_size u32=4096`,
`total_blocks u32`, `bitmap_block u32=1`, `dir_block u32=2`,
`generation u32`, `checksum u32`(앞 필드들의 FNV-1a).

디렉터리 엔트리 (128바이트 × 16 = 2048바이트, 블록 절반만 사용):
`used u8`, `name[28]`, `size u32`, `start_block u32`, `block_count u32`,
`generation u32`, `checksum u32`(파일 데이터 FNV-1a), 나머지 예약 0.
파일 데이터는 **연속 익스텐트**다. 파일당 최대 16블록(64KB, 기존 제한 유지),
파일 16개 제한도 유지한다. 단편화는 first-fit 할당 + 아래 쓰기 순서로 감수한다.

- 함수:
  - `neofs_mount()` — 슈퍼블록 읽기, magic/version/block_size/total_blocks가
    디스크 capacity 안에 드는지 검사. 통과하면 비트맵+디렉터리를 RAM에 올리고
    `fs_backend = FS_NEOFS`. 실패 사유를 구분해 로그:
    `no disk` / `blank (no magic)` / `corrupt (bad checksum/range)`.
  - `neofs_format()` — 슈퍼블록·빈 비트맵(블록 0~2 사용 표시)·빈 디렉터리를
    쓰고 flush. **자동 포맷 금지.** 빈 디스크여도 부팅 때는 포맷하지 않는다.
  - `fs_*` 백엔드 분기: `fs_find/fs_count`는 디렉터리 캐시에서,
    `cat`용 읽기는 `fs_read_byte(idx, off)` 또는 블록 단위 `fs_read_block`으로.
    지금 `cat`이 `f->pages[...]`를 직접 읽으므로 이 부분을 API로 바꾼다.
  - GUI 파일 앱도 `fs_entry(i, &name, &size)` 접근자로 교체.
- 셸: `mkfs` 명령 추가. 디스크가 있고 마운트 안 된 상태에서만 동작하고,
  실행하면 포맷 후 마운트하고 시드 파일 2개를 **이때 한 번만** 쓴다.
  이미 마운트된 디스크에 `mkfs`를 치면 거부한다 (실수 방지).
  `ls /`처럼 `/` 인자는 루트 목록으로 받아준다 (경로 개념은 여기까지만).
- 부팅 순서 변경 (`kernel_main`): `mem_init()` → `blk_init()` →
  `neofs_mount()` 성공 시 시드 생략, 실패 시 RAM 폴백 + `fs_seed_all()`.
  지금 무조건 도는 `fs_seed_all()`이 디스크 파일을 덮는 일이 없어야 한다.
- 위험: 이름 검증. `/`나 제어문자가 든 이름은 `write`에서 거부한다
  (나중에 디렉터리를 넣을 때 충돌 방지). 디렉터리 캐시와 디스크가
  어긋난 채로 읽는 경로가 없게, 캐시 갱신은 쓰기 완료 후에만 한다.
- 검증: 빈 디스크로 부팅 → "blank" 로그 + RAM 폴백으로 셸 동작 →
  `mkfs` → `ls`에 시드 2개 → 재부팅 → 마운트 로그 + `ls` 동일.

### 3단계: NEOFS 쓰기/삭제 + 영구성 (핵심 단계)

쓰기 순서 (덮어쓰기 포함, 크래시 시 옛 파일이 남는 쪽으로):

1. 비트맵에서 새 익스텐트 first-fit 할당 (RAM 비트맵에만 표시).
2. 데이터 블록들을 새 위치에 쓰고 `blk_flush()`.
3. 디렉터리 엔트리를 새 start/size/checksum/generation+1로 갱신해
   디렉터리 블록을 쓰고 `blk_flush()`. ← 이 시점부터 새 파일이 보인다.
4. 옛 익스텐트를 비트맵에서 해제하고 비트맵 블록을 쓰고 `blk_flush()`.

삭제 순서: 디렉터리 엔트리 `used=0` 쓰고 flush → 익스텐트 해제, 비트맵 쓰고 flush.
어느 단계에서 전원이 나가도 디렉터리가 가리키는 데이터는 온전하거나,
비트맵에 고아 블록이 남는 정도에서 끝난다 (고아는 공간 낭비일 뿐 깨지지 않는다).

- 함수: `neofs_alloc_blocks(n)`, `neofs_free_blocks(start, n)`,
  `neofs_write_file(idx, data, size)`, `neofs_delete(idx)`,
  `neofs_sync_dir()`, `neofs_sync_bitmap()`.
  셸 `write`는 지금 바이트 단위 `fs_append_byte` 루프인데,
  NEOFS에서는 명령줄 텍스트 전체를 한 번에 커밋하는 쪽이 맞다.
  `fs_write_all(name, text, len)` API를 추가하고 RAM 백엔드도 같은 API로 맞춘다.
  `ok` 출력은 flush까지 끝난 뒤에만 찍는다.
- 위험: QEMU 디스크 캐시. `format=raw` 기본은 writeback이라 flush 요청이
  실제로 호스트 파일에 닿는지 확인해야 한다. 검증 때 QEMU를 강제 종료(kill)해도
  파일이 남아야 진짜 영구성이다. `cache=writethrough`로 우회하지 않는다
  (실기기 조건과 달라진다).
- 검증 (수용 테스트, 재부팅 2회):
  ```
  부팅 1: mkfs → write note.txt hello-neofs → ls → cat note.txt → reboot
  부팅 2: ls → cat note.txt        (hello-neofs 확인)
          write note.txt second    (덮어쓰기)
          write keep.txt keepme → reboot
  부팅 3: cat note.txt (second) → cat keep.txt (keepme) → rm keep.txt → reboot
  부팅 4: ls에 keep.txt 없음, note.txt 유지
  ```
  추가로 부팅 2에서 QEMU 프로세스를 kill한 뒤 다시 켜서 같은 확인을 한다.

### 4단계: virtio-net 드라이버 (원시 프레임 송수신)

- 파일: `kernel.c` 새 섹션, `Makefile`에 `run-net` 타깃.
- 함수:
  - `net_init()` — DeviceID 1 탐색, feature 협상
    (`VIRTIO_F_VERSION_1`, `VIRTIO_NET_F_MAC`(bit 5) 요청.
    mergeable RX 버퍼(bit 15)는 **요청하지 않는다** — 헤더 크기가 달라진다).
    config space에서 MAC 6바이트 읽기.
  - 큐 2개: RX(0)에 1514+헤더 크기 버퍼 16개를 미리 걸어두고,
    TX(1)는 동기 송신 1건씩.
  - `net_send(frame, len)` — virtio-net 헤더(10바이트, 전부 0) + 프레임,
    디스크립터 2개 체인, 완료 폴링.
  - `net_recv(buf, timeout_ticks)` — used 링 폴링, 받은 길이를 돌려주고
    버퍼를 다시 RX 큐에 건다. 헤더 10바이트를 건너뛰어 프레임을 반환.
- Makefile:
  ```
  run-net: kernel.elf
      qemu-system-aarch64 -machine virt -cpu cortex-a57 -m 128 -nographic \
        -netdev user,id=n0 -device virtio-net-device,netdev=n0 -kernel kernel.elf
  ```
  QEMU user 네트워킹 기본값: 게스트 10.0.2.15/24, 게이트웨이 10.0.2.2,
  DNS 10.0.2.3. DHCP는 8.7 범위 밖이라 이 값을 고정 설정으로 쓴다.
- 셸: `netinfo` — MAC, IP, 게이트웨이, DNS 출력.
- 위험: 헤더 크기(mergeable 여부), RX 버퍼를 다시 거는 것을 잊으면
  몇 프레임 받고 멈춘다. 프레임 길이 검사를 안 하면 디스크립터 len을
  그대로 믿고 버퍼를 넘겨 읽는다 — 받은 길이는 반드시 상한 검사.
- 검증: 부팅 로그에 MAC이 찍힌다. `netinfo` 출력 확인.
  아직 프로토콜이 없으므로 이 단계 검증은 여기까지.

### 5단계: ARP + IPv4

- 함수:
  - `eth_send(dst_mac, ethertype, payload, len)`, 수신 프레임 분류.
  - `arp_resolve(ip, mac_out)` — ARP 요청 브로드캐스트, 응답 대기(타임아웃 1초,
    2회 재시도). 게이트웨이 MAC 하나만 캐시하면 충분하다 (단일 서브넷 고정).
    들어오는 ARP 요청에 대한 응답도 처리한다 (게스트 IP로 물어보면 답한다).
  - `ip_send(dst_ip, proto, payload, len)` — IPv4 헤더(20바이트, 단편화 없음,
    DF 설정), 헤더 체크섬 계산. 목적지가 서브넷 밖이면 게이트웨이 MAC으로 보낸다.
  - `ip_recv` 분류: proto 1=ICMP, 17=UDP, 6=TCP로 넘긴다.
    체크섬 틀린 패킷, 길이 필드가 실제보다 큰 패킷은 버린다.
- 위험: 체크섬 계산의 16비트 워드 합산 자리올림, 바이트 순서 실수.
  정렬 제약 때문에 헤더 필드는 바이트 오프셋으로 읽고 쓴다.
- 검증: 다음 단계 ping이 곧 검증이다. 단독으로는 ARP 응답 수신 로그
  (`arp: 10.0.2.2 is 52:55:0a:00:02:02` 형태)를 찍어 확인한다.

### 6단계: ICMP ping

- 함수: `icmp_ping(ip)` — echo request(id/seq 고정+증가, 페이로드 32바이트),
  echo reply 대기, 왕복 시간은 tick(100ms 단위)으로 표시.
  들어오는 echo request에는 reply로 답한다.
- 셸: `ping <ip>` (인자 없으면 게이트웨이 10.0.2.2).
- 검증: `ping` → 게이트웨이 응답 3회. 없는 주소 `ping 10.0.2.99`는
  타임아웃 메시지로 끝나고 셸이 멈추지 않는다.

### 7단계: UDP + DNS

- 함수:
  - `udp_send(dst_ip, dst_port, src_port, payload, len)` — 체크섬은
    의사헤더 포함해 계산한다 (0으로 두는 것도 규격상 허용이지만,
    DNS 서버가 받아주는지와 무관하게 제대로 계산하는 쪽으로).
  - `dns_query(name)` — A 레코드 질의 1건, 트랜잭션 ID 고정+증가,
    응답 파싱: 질문 섹션 건너뛰기, 이름 압축 포인터(0xC0) 처리,
    A 레코드 첫 번째를 반환. 모든 오프셋에 범위 검사.
- 셸: `dns <name>` — 예: `dns example.com` → IP 출력.
- 위험: 압축 포인터 루프(자기 자신을 가리키는 포인터)에서 무한 루프.
  점프 횟수 상한(예: 8회)을 둔다.
- 검증: `dns example.com`이 IP를 돌려준다. 없는 이름은 NXDOMAIN/타임아웃으로
  끝나고 셸이 살아 있다.

### 8단계: TCP 클라이언트 + HTTP

단일 연결, 클라이언트 전용, 최소 상태 기계만 만든다.

- 함수:
  - `tcp_connect(ip, port)` — SYN → SYN-ACK 대기 → ACK.
    초기 seq는 tick 기반. MSS 옵션(1460)만 보낸다.
  - `tcp_send(data, len)` — 세그먼트 1개씩, ACK 대기, 타임아웃 시
    최대 3회 재전송 (tick 기준 1초 간격). 수신 윈도우는 4096 고정 광고.
  - `tcp_recv(buf, timeout)` — 순서 맞는 데이터만 받아 ACK를 보낸다.
    순서 어긋난 세그먼트는 버리고 현재 ACK를 다시 보낸다 (재정렬 버퍼 없음).
  - `tcp_close()` — FIN 교환. TIME_WAIT는 짧게(2초)만 흉내 내고 끝낸다.
  - 체크섬: 의사헤더 + 헤더 + 데이터, 홀수 길이 패딩 처리.
- 셸: `http <host> [path]` — DNS로 이름 풀고(또는 IP 직접),
  80포트로 `GET / HTTP/1.0\r\nHost: <host>\r\n\r\n` 보내고
  응답 첫 줄과 앞부분(예: 512바이트)만 찍는다. HTTPS는 범위 밖.
- 위험: 재전송과 상대 재전송이 겹칠 때 seq/ack 계산 실수,
  RST 수신 시 상태 정리, 연결 도중 타임아웃 후 소켓 상태 잔류.
  상태는 전역 구조체 1개로 두고 명령이 끝나면 반드시 CLOSED로 되돌린다.
- 검증: `http example.com` → `HTTP/1.1 200` 첫 줄 확인.
  `http 10.0.2.2`처럼 응답 없는 곳은 타임아웃으로 끝나고,
  바로 이어서 `ping`이 다시 동작한다 (상태가 안 꼬였다는 증거).

### 9단계: 마무리

- `NEOOS_VERSION "8.7"`, README 진행 상황·셸 명령 표 갱신,
  `info`에 disk/net 줄 추가, `help`에 새 명령 추가 (36컬럼 제한 유지).
- `make run` / `run-gui` / `run-disk` / `run-net` 전부 회귀 확인.
  디스크+네트워크 동시 실행 타깃(`run-full`)도 하나 둔다.
- 검증: 위 수용 테스트(재부팅 2회 + kill) 전체 재실행,
  ping/dns/http 한 번씩, GUI 파일 앱에서 디스크 파일 목록 확인.

---

## 4. 범위 밖 (8.7에서 안 하는 것)

- 디렉터리, 권한, 타임스탬프, 심볼릭 링크, 파일 16개/64KB 제한 해제.
- 저널링, fsck. 고아 블록 회수는 나중 문제로 남긴다.
- DHCP, IPv6, TCP 서버, 동시 연결 2개 이상, TLS/HTTPS.
- virtio-pci (Vectras가 pci로 붙이는 경우 포함 — 기존 gpu와 같은 미검증 영역).
- 인터럽트 기반 완료 처리. 전부 폴링 유지.
- GICv3 머신 지원 (기존 한계 그대로).

## 5. 수용 기준 체크리스트

- [ ] 빈 디스크: 자동 포맷 없이 RAM 폴백으로 부팅, 로그로 구분 가능
- [ ] `mkfs` 후 재부팅 2회 파일 유지 (쓰기/덮어쓰기/삭제 각각)
- [ ] QEMU kill 후 재부팅해도 커밋된 파일 유지
- [ ] 디스크 없는 실행(`make run`, `run-gui`) 기존 동작 그대로
- [ ] `ping` 게이트웨이 응답, 없는 주소는 타임아웃으로 종료
- [ ] `dns example.com` IP 반환
- [ ] `http example.com` 200 응답 첫 줄 확인, 이후 ping 재동작
- [ ] `-Wall -Wextra` 경고 0, GUI 입력/표시 회귀 없음
