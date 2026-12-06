#!/usr/bin/env python3
"""NeoOS Podroid VPS API.

A small Pterodactyl-style panel backend for the phone: it drives the Docker
daemon that runs inside Podroid and exposes the container list, creation,
start/stop/reboot/delete, live CPU/RAM numbers, published ports and a one-shot
web terminal over plain HTTP.

Safety rules kept in this file:
  * Docker is always invoked with an argument list. No shell is ever spawned
    for container management, and the web terminal only reaches Docker through
    ``docker exec <container> sh -c <cmd>``.
  * Container names and ids are validated against strict patterns before they
    reach Docker, so no option/flag injection is possible.
  * Guest containers are isolated (``--cap-drop=ALL``, no-new-privileges),
    capped (memory/CPU/PID limits, fixed slot count) and short-lived: they
    carry ``neoos.managed=guest`` plus ``neoos.expires_at`` and a reaper thread
    removes them once the TTL passes.
  * Containers NeoOS did not create (``neoos.managed`` is not ``guest``), the
    control plane (``PROTECTED_CONTAINERS``, default ``box``) and anything
    named with ``user-vps-`` are never stopped, deleted or expired.
  * Only the Python standard library is used.

``python3 podroid_vps_server.py`` 하나로 사이트와 바로 연결된다:

  * NEOOS_API_TOKEN 이 없으면 안전한 랜덤 토큰을 만들어 ``.neoos_api_token``
    (권한 600, .gitignore 대상)에 저장하고 다음 실행부터 그대로 다시 쓴다.
  * cloudflared 가 있으면 ``https://…trycloudflare.com`` 공개 터널을 자동으로
    띄우고, 서버를 끄면 함께 정리한다. 없으면 설치 한 줄만 안내하고 서버는 뜬다.
  * 콘솔에 백엔드 URL·토큰·Vercel 환경변수 두 줄·/cloud 고급 설정 값을 한 번에
    보여 준다. ``--no-tunnel`` 이면 터널만 끈다.
  * VERCEL_TOKEN + VERCEL_PROJECT_ID 가 있으면 Vercel 환경변수도 자동으로
    갱신한다(실패해도 서버는 그대로 뜬다).
"""
from __future__ import annotations

import argparse
import atexit
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("NEOOS_API_TOKEN", "").strip()
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8080"))
NODE_NAME = os.environ.get("NEOOS_NODE_NAME", "서울").strip() or "서울"

MAX_CONTAINERS = int(os.environ.get("MAX_CONTAINERS", "4"))
TTL_SECONDS = int(os.environ.get("NEOOS_TTL_SECONDS", "1800"))
REAPER_INTERVAL = int(os.environ.get("NEOOS_REAPER_INTERVAL", "60"))
# One extend call may add at most one default TTL, and no guest may ever be
# pushed further than MAX_TTL_SECONDS from now — a hosting panel must not be
# able to keep a phone container alive forever.
EXTEND_SECONDS = int(os.environ.get("NEOOS_EXTEND_SECONDS", str(TTL_SECONDS)))
MAX_TTL_SECONDS = int(os.environ.get("NEOOS_MAX_TTL_SECONDS", "21600"))

PROTECTED_CONTAINERS = {
    item.strip()
    for item in os.environ.get("PROTECTED_CONTAINERS", "box").split(",")
    if item.strip()
}
PROTECTED_PREFIXES = tuple(
    item.strip()
    for item in os.environ.get("PROTECTED_PREFIXES", "user-vps-").split(",")
    if item.strip()
)
# Only containers carrying this label are NeoOS guests; everything else is
# treated as somebody else's workload and left alone.
MANAGED_LABEL = "neoos.managed"
MANAGED_VALUE = "guest"
EXPIRES_LABEL = "neoos.expires_at"

# Browser origins that may call this API directly. The deployed console lives on
# Vercel; local previews run on localhost/127.0.0.1 on any port.
BASE_ORIGINS = {"https://neoos-2.vercel.app"}
EXTRA_ORIGINS = {
    item.strip().rstrip("/")
    for item in os.environ.get("NEOOS_ALLOWED_ORIGINS", "").split(",")
    if item.strip()
}
LOCAL_ORIGIN_RE = re.compile(r"^https?://(localhost|127\.0\.0\.1)(:\d{1,5})?$")

# Docker container names: alphanumeric first character, 2..31 characters total.
NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,30}$")
# Any container id or name accepted in a URL path segment.
REF_RE = re.compile(r"^[a-zA-Z0-9_.-]{2,64}$")

# Current stable images (2026-12): Ubuntu 26.04 LTS, Debian 13 Trixie,
# Alpine latest 3.x. The console shows exactly these labels.
OS_IMAGES = {
    "alpine": "alpine:latest",
    "ubuntu": "ubuntu:26.04",
    "debian": "debian:trixie-slim",
}
OS_LABELS = {
    "alpine": ("Alpine Linux", "🏔️"),
    "ubuntu": ("Ubuntu 26.04 LTS", "🐧"),
    "debian": ("Debian 13 Trixie", "🌀"),
}

# The public free slot: one vCPU and 512MB of RAM per guest. The console and
# the docs advertise exactly these numbers, so they are the single source here.
MEMORY_LIMIT = "512m"
MEMORY_LABEL = "512MB"
CPU_LIMIT = "1"
PIDS_LIMIT = "64"
CONTAINER_PORT = 80
PORT_RANGE = range(8101, 8200)

# Sizes a visitor may ask for. Whatever is requested is clamped to the node's
# ceiling below, so a guest can never take more than the phone can spare —
# the panel still shows both what was asked and what was actually applied.
INSTANCE_PRESETS = {
    "podroid-guest": {"cpu": 1, "memory_mb": 512},  # legacy default / free slot
    "free": {"cpu": 1, "memory_mb": 512},
    "starter": {"cpu": 1, "memory_mb": 1024},
    "standard": {"cpu": 2, "memory_mb": 2048},
    "performance": {"cpu": 4, "memory_mb": 4096},
}
DEFAULT_INSTANCE_TYPE = "podroid-guest"
SAFE_MAX_CPU = float(os.environ.get("NEOOS_MAX_CPU", "2"))
SAFE_MAX_MEMORY_MB = int(os.environ.get("NEOOS_MAX_MEMORY_MB", "2048"))

# Labels record what was requested at creation (Docker labels are immutable).
TYPE_LABEL = "neoos.instance_type"
VOLUME_LABEL = "neoos.volume_gb"
CPU_LABEL = "neoos.cpu"
MEM_LABEL = "neoos.mem_mb"

EXEC_TIMEOUT = 10
EXEC_MAX_OUTPUT = 8192
EXEC_MAX_COMMAND = 512

PS_FORMAT = (
    "{{.ID}}|{{.Names}}|{{.State}}|{{.Image}}|{{.RunningFor}}|{{.Status}}|{{.Ports}}|{{.Labels}}"
)
STATS_FORMAT = "{{.ID}}|{{.CPUPerc}}|{{.MemUsage}}"

STATE_MAP = {
    "running": "running",
    "restarting": "running",
    "paused": "paused",
    "created": "stopped",
    "exited": "stopped",
    "dead": "stopped",
    "removing": "stopped",
}

PORT_MAPPING_RE = re.compile(r"(\d+)->(\d+)/(tcp|udp)")
ACTION_PATTERN = "start|stop|reboot|exec|extend"
ACTION_LIST = ("start", "stop", "reboot", "exec", "extend")
CLEANUP_PATH = "/api/instances/cleanup"
ACTIONS = {"start": "start", "stop": "stop", "reboot": "restart"}

# Docker labels cannot be changed after a container exists, so an explicit
# "extend" remembers the new deadline in a small JSON file keyed by container
# id. The listing, the TTL countdown and the janitor all read through
# expires_at(), so an extended guest is treated exactly like a fresh one.
TTL_STORE_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# auto-connect: token file, quick tunnel, one-screen connection info
# --------------------------------------------------------------------------- #
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# The generated bearer token lives next to this file by default. It is ignored by
# git and readable only by its owner, so `python3 podroid_vps_server.py` can be
# run again without the token changing (a rotating token would break Vercel).
TOKEN_FILE = os.environ.get("NEOOS_TOKEN_FILE", "").strip() or os.path.join(
    BASE_DIR, ".neoos_api_token"
)
TOKEN_FILE_MODE = 0o600
QUICK_TUNNEL_RE = re.compile(r"https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com")
CLOUDFLARED_DOWNLOAD = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64"
)
VERCEL_API = "https://api.vercel.com"


def read_token_file(path: str) -> str:
    """The token saved earlier, or '' when the file is missing/unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def write_token_file(path: str, token: str) -> bool:
    """Write the token 0600 from the first byte (never world-readable)."""
    try:
        parent = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(parent, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, TOKEN_FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
        os.chmod(path, TOKEN_FILE_MODE)
        return True
    except OSError:
        return False


def load_or_create_token(path: str | None = None, environ=None) -> tuple[str, str]:
    """Return (token, source).

    source is one of:
      ``env``    NEOOS_API_TOKEN was set (it always wins)
      ``file``   reused the token saved by an earlier run
      ``new``    generated and saved to the token file
      ``memory`` generated but the file could not be written (read-only dir)
    """
    env = os.environ if environ is None else environ
    env_token = (env.get("NEOOS_API_TOKEN") or "").strip()
    if env_token:
        return env_token, "env"
    target = path or TOKEN_FILE
    saved = read_token_file(target)
    if saved:
        try:
            os.chmod(target, TOKEN_FILE_MODE)
        except OSError:
            pass
        return saved, "file"
    token = secrets.token_urlsafe(32)
    if write_token_file(target, token):
        return token, "new"
    return token, "memory"


def cloudflared_binary() -> str | None:
    """cloudflared on PATH (Termux installs it in $PREFIX/bin), or beside us."""
    found = shutil.which("cloudflared")
    if found:
        return found
    for candidate in (
        os.path.join(BASE_DIR, "cloudflared"),
        "/data/data/com.termux/files/usr/bin/cloudflared",
    ):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def handle_stop_signal(signum: int, frame) -> None:
    """SIGTERM (docker stop, systemd) ends the serve loop like Ctrl-C does."""
    raise KeyboardInterrupt


def stop_process(process) -> None:
    """End a background tunnel without leaving a zombie (safe to call twice)."""
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (OSError, AttributeError):
        try:
            process.terminate()
        except OSError:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (OSError, AttributeError):
            try:
                process.kill()
            except OSError:
                pass


def start_quick_tunnel(
    port: int, binary: str | None = None, timeout: float = 25.0
) -> tuple[object, str, str]:
    """Start `cloudflared tunnel --url http://127.0.0.1:PORT` and read its URL.

    Returns (process, url, reason): reason is ``ok`` or one of
    ``cloudflared_not_installed`` / ``tunnel_failed:<Type>`` / ``tunnel_timeout``.
    Never raises: a phone without cloudflared still gets a working panel.
    """
    path = binary or cloudflared_binary()
    if not path:
        return None, "", "cloudflared_not_installed"
    try:
        process = subprocess.Popen(
            [path, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
    except OSError as exc:
        return None, "", f"tunnel_failed:{type(exc).__name__}"
    found: list[str] = []
    ready = threading.Event()

    def read_log() -> None:
        # Drain stderr continuously so the pipe never fills up and kills the tunnel.
        try:
            for line in process.stderr or []:
                match = QUICK_TUNNEL_RE.search(line or "")
                if match and not found:
                    found.append(match.group(0))
                    ready.set()
        except (OSError, ValueError):
            pass

    threading.Thread(target=read_log, name="cloudflared-log", daemon=True).start()
    ready.wait(timeout)
    if not found:
        stop_process(process)
        return None, "", "tunnel_timeout"
    atexit.register(stop_process, process)
    return process, found[0], "ok"


def tunnel_install_hint() -> str:
    return (
        "cloudflared 가 없어서 공개 주소는 못 만들었어요(서버는 정상으로 떴어요).\n"
        "터널까지 쓰려면 Termux에서 한 줄:\n"
        "  pkg install cloudflared\n"
        "또는 arm64 바이너리:\n"
        f"  curl -L -o cloudflared {CLOUDFLARED_DOWNLOAD} && chmod +x cloudflared"
    )


def connection_lines(
    token: str,
    port: int,
    public_url: str = "",
    token_source: str = "",
    tunnel_reason: str = "",
) -> list[str]:
    """The copy-paste block printed once the server is about to serve."""
    local_url = f"http://127.0.0.1:{port}"
    backend = public_url or local_url
    line = "─" * 58
    lines = [
        line,
        " NeoOS Cloud 연결 정보 (복사해서 그대로 쓰면 돼요)",
        line,
        f" 백엔드 URL  : {backend}",
        f" 접속 토큰   : {token}",
    ]
    if token_source == "new":
        lines.append(f" 토큰 저장   : {TOKEN_FILE} (새로 만들었어요 · 권한 600)")
    elif token_source == "file":
        lines.append(f" 토큰 저장   : {TOKEN_FILE} (지난번 토큰을 그대로 써요)")
    elif token_source == "env":
        lines.append(" 토큰 출처   : NEOOS_API_TOKEN 환경변수")
    elif token_source == "memory":
        lines.append(f" ⚠️  토큰 파일에 저장하지 못했어요({TOKEN_FILE}). 이번 실행에서만 써요.")
    if public_url:
        lines += [
            "",
            " Vercel → Settings → Environment Variables (두 줄)",
            f"   NEOOS_BACKEND_URL={public_url}",
            f"   NEOOS_API_TOKEN={token}",
            "",
            " 사이트 /cloud → (상단 구름 로고 5번 탭) ⚙️ 고급: 내 서버 주소·접속 토큰",
            f"   내 서버 주소: {public_url}",
            f"   접속 토큰  : {token}",
            "",
            " * Vercel 환경변수를 바꿨다면 한 번 Redeploy 해야 새 값이 적용돼요.",
            " * 이 trycloudflare 주소는 서버를 켤 때마다 새로 만들어져요.",
        ]
    else:
        lines += [
            "",
            " 이 폰의 브라우저에서 바로 시험할 때: /cloud → (구름 로고 5번 탭) ⚙️ 고급",
            f"   내 서버 주소: {local_url}",
            f"   접속 토큰  : {token}",
            "",
            " * 사이트는 https 주소만 받아서, 다른 기기·Vercel에서 쓰려면 공개 터널이 필요해요.",
        ]
        if tunnel_reason and tunnel_reason != "disabled":
            lines += ["", tunnel_install_hint()]
    lines.append(line)
    return lines


def print_connection_info(token: str, port: int, public_url: str = "", **kwargs) -> None:
    for line in connection_lines(token, port, public_url, **kwargs):
        print(line, flush=True)


def vercel_request(
    method: str,
    path: str,
    payload: dict | None = None,
    token: str = "",
    team_id: str = "",
    timeout: float = 10.0,
) -> tuple[int, dict]:
    """One Vercel REST call with urllib (stdlib only)."""
    url = VERCEL_API + path
    if team_id:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"teamId": team_id})
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method.upper())
    request.add_header("Authorization", f"Bearer {token}")
    request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body or "{}")
        except json.JSONDecodeError:
            parsed = {}
        return response.status, parsed if isinstance(parsed, dict) else {"data": parsed}


def sync_vercel_env(
    backend_url: str,
    token: str,
    project_id: str = "",
    vercel_token: str = "",
    team_id: str = "",
) -> list[dict]:
    """Best-effort: write NEOOS_BACKEND_URL / NEOOS_API_TOKEN into Vercel.

    Only runs when both a project id and a Vercel token are available; any
    failure is returned as data so the server keeps running (a broken tunnel
    URL must never stop the panel from listening).
    """
    project = (project_id or os.environ.get("VERCEL_PROJECT_ID", "")).strip()
    auth = (vercel_token or os.environ.get("VERCEL_TOKEN", "")).strip()
    team = (team_id or os.environ.get("VERCEL_TEAM_ID", "")).strip()
    if not project or not auth:
        return []
    results = []
    for key, value in (("NEOOS_BACKEND_URL", backend_url), ("NEOOS_API_TOKEN", token)):
        payload = {
            "key": key,
            "value": value,
            "type": "encrypted",
            "target": ["production", "preview", "development"],
        }
        try:
            status, _ = vercel_request(
                "POST",
                f"/v10/projects/{urllib.parse.quote(project, safe='')}/env?upsert=true",
                payload,
                token=auth,
                team_id=team,
            )
            results.append({"key": key, "ok": 200 <= int(status) < 300, "status": status})
        except (urllib.error.URLError, OSError, ValueError) as exc:
            results.append({"key": key, "ok": False, "error": type(exc).__name__})
    return results


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="NeoOS Podroid VPS API — 파이썬만 실행하면 토큰·터널·연결 정보까지 자동으로 준비합니다."
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="(기본값) 토큰·cloudflared 터널·연결 정보를 자동으로 준비합니다.",
    )
    parser.add_argument(
        "--no-tunnel",
        action="store_true",
        help="cloudflared 공개 터널을 켜지 않습니다(토큰·연결 정보는 그대로 준비).",
    )
    parser.add_argument(
        "--print-only",
        action="store_true",
        help="서버를 띄우지 않고 연결 정보(토큰)만 보여 줍니다.",
    )
    return parser.parse_args(argv)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def origin_allowed(origin: str) -> bool:
    """True only for the console origin and local previews (never '*')."""
    candidate = (origin or "").strip().rstrip("/")
    if not candidate:
        return False
    if candidate in BASE_ORIGINS or candidate in EXTRA_ORIGINS:
        return True
    return bool(LOCAL_ORIGIN_RE.fullmatch(candidate))


def docker(args: list, timeout: int = 20) -> subprocess.CompletedProcess:
    """Run one docker command with an argument list (never a shell)."""
    return subprocess.run(
        ["docker", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def parse_labels(raw: str) -> dict:
    """`neoos.managed=guest,neoos.expires_at=17..` -> dict."""
    labels = {}
    for item in (raw or "").split(","):
        key, separator, value = item.partition("=")
        key = key.strip()
        if separator and key:
            labels[key] = value.strip()
    return labels


def normalize_ports(raw: str) -> str:
    """`0.0.0.0:8101->80/tcp, :::8101->80/tcp` -> `8101->80/tcp`."""
    seen = []
    for host_port, container_port, proto in PORT_MAPPING_RE.findall(raw or ""):
        item = f"{host_port}->{container_port}/{proto}"
        if item not in seen:
            seen.append(item)
    return ", ".join(seen)


def parse_ps(output: str) -> list:
    """Split `docker ps --format` rows into field lists."""
    rows = []
    for line in (output or "").splitlines():
        if not line.strip():
            continue
        parts = line.split("|")
        if len(parts) < 7:
            continue
        rows.append([part.strip() for part in parts[:8]])
    return rows


def list_containers() -> list:
    """Every container on the phone, running or not."""
    result = docker(["ps", "-a", "--format", PS_FORMAT], timeout=20)
    return parse_ps(result.stdout)


def container_stats() -> dict:
    """Live CPU/RAM per container id.

    `docker stats` can fail or be slow while a container is starting, so a
    failure here degrades to empty numbers instead of breaking the list.
    """
    try:
        result = docker(
            ["stats", "--no-stream", "--format", STATS_FORMAT],
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    stats = {}
    for line in (result.stdout or "").splitlines():
        parts = line.split("|")
        if len(parts) != 3:
            continue
        container_id = parts[0].strip()
        if not container_id:
            continue
        stats[container_id] = {
            "cpu": parts[1].strip() or "—",
            "mem": parts[2].strip() or "—",
        }
    return stats


def row_labels(row: list) -> dict:
    return parse_labels(row[7] if len(row) > 7 else "")


def used_host_ports(rows: list) -> set:
    ports = set()
    for row in rows:
        for host_port, _container_port, _proto in PORT_MAPPING_RE.findall(row[6] if len(row) > 6 else ""):
            ports.add(int(host_port))
    return ports


def pick_host_port(used: set) -> int | None:
    """First free host port in 8101..8199 (free in Docker and on the host)."""
    for port in PORT_RANGE:
        if port in used:
            continue
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # No SO_REUSEPORT: an active listener must make the bind fail.
            probe.bind(("0.0.0.0", port))
        except OSError:
            continue
        finally:
            probe.close()
        return port
    return None


def protection_reason(row: list) -> str | None:
    """Why this container must not be stopped, deleted or expired (or None)."""
    name = row[1]
    if name in PROTECTED_CONTAINERS:
        return "protected_container"
    if PROTECTED_PREFIXES and name.startswith(PROTECTED_PREFIXES):
        return "protected_prefix"
    if row_labels(row).get(MANAGED_LABEL) != MANAGED_VALUE:
        return "unmanaged_container"
    return None


def ttl_store_path() -> str:
    """Where extended deadlines live (env override first, then a temp file)."""
    configured = os.environ.get("NEOOS_TTL_STORE", "").strip()
    if configured:
        return configured
    return os.path.join(tempfile.gettempdir(), "neoos-ttl-overrides.json")


def load_ttl_overrides() -> dict:
    """container id -> extended deadline (unix seconds). Never raises."""
    try:
        with open(ttl_store_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    clean = {}
    for key, value in data.items():
        try:
            deadline = int(value)
        except (TypeError, ValueError):
            continue
        if deadline > 0:
            clean[str(key)] = deadline
    return clean


def save_ttl_overrides(data: dict) -> None:
    """Write the override table atomically; a failure must not break the API."""
    path = ttl_store_path()
    temporary = path + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(temporary, path)
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass


def ttl_override(container_id: str) -> int | None:
    with TTL_STORE_LOCK:
        return load_ttl_overrides().get(str(container_id))


def set_ttl_override(container_id: str, deadline: int) -> None:
    with TTL_STORE_LOCK:
        data = load_ttl_overrides()
        data[str(container_id)] = int(deadline)
        save_ttl_overrides(data)


def clear_ttl_override(container_id: str) -> None:
    with TTL_STORE_LOCK:
        data = load_ttl_overrides()
        if str(container_id) in data:
            del data[str(container_id)]
            save_ttl_overrides(data)


def memory_label(mb: int) -> str:
    """512 -> '512MB', 1024 -> '1GB', 2048 -> '2GB'."""
    try:
        value = int(mb)
    except (TypeError, ValueError):
        return str(mb)
    if value >= 1024 and value % 1024 == 0:
        return f"{value // 1024}GB"
    return f"{value}MB"


def cpu_label(cpu: float) -> str:
    """2.0 -> '2', 0.5 -> '0.5'."""
    try:
        value = float(cpu)
    except (TypeError, ValueError):
        return str(cpu)
    return str(int(value)) if value == int(value) else f"{value:g}"


def resolve_preset(instance_type: str) -> dict | None:
    """Requested size clamped to the node's safe ceiling (or None if unknown)."""
    preset = INSTANCE_PRESETS.get((instance_type or "").strip())
    if preset is None:
        return None
    cpu = min(float(preset["cpu"]), SAFE_MAX_CPU)
    mem = min(int(preset["memory_mb"]), int(SAFE_MAX_MEMORY_MB))
    return {
        "requested_cpu": float(preset["cpu"]),
        "requested_memory_mb": int(preset["memory_mb"]),
        "cpu": cpu,
        "memory_mb": mem,
        "clamped": cpu < float(preset["cpu"]) or mem < int(preset["memory_mb"]),
    }


def expires_at(row: list) -> int | None:
    override = ttl_override(row[0])
    if override:
        return override
    raw = row_labels(row).get(EXPIRES_LABEL, "")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def instance_view(row: list, stats: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    container_id, name, state, image, running_for, status, ports = row[:7]
    labels = row_labels(row)
    image_key = (image or "").split(":")[0].split("/")[-1]
    os_label, icon = OS_LABELS.get(image_key, (image or "Linux", "🧱"))
    metrics = stats.get(container_id, {})
    deadline = expires_at(row)
    ttl_left = max(0, int(deadline - now)) if deadline else None
    cpu = labels.get(CPU_LABEL) or CPU_LIMIT
    memory_mb = labels.get(MEM_LABEL)
    memory = memory_label(memory_mb) if memory_mb else MEMORY_LABEL
    volume = labels.get(VOLUME_LABEL)
    return {
        "id": container_id,
        "name": name,
        "state": STATE_MAP.get((state or "").lower(), "unknown"),
        "docker_state": state,
        "os": os_label,
        "icon": icon,
        "instance_type": labels.get(TYPE_LABEL, ""),
        "spec": f"{cpu_label(cpu)} vCPU / {memory} RAM",
        "ip": "할당 없음 (Podroid 로컬)",
        "ports": normalize_ports(ports) or "—",
        "region": NODE_NAME,
        "storage": f"{volume}GB 저장공간" if volume and volume.isdigit() else "컨테이너 레이어",
        "volume_gb": int(volume) if volume and volume.isdigit() else None,
        "uptime": running_for or status or "알 수 없음",
        "cpu": metrics.get("cpu", "—"),
        "mem": metrics.get("mem", "—"),
        "managed": labels.get(MANAGED_LABEL, ""),
        "expires_at": deadline,
        "ttl_seconds": ttl_left,
        "protected": protection_reason(row) is not None,
        "isReal": True,
    }


def resolve_container(rows: list, ref: str) -> list | None:
    """Find one container by exact name or by a unique id prefix."""
    by_name = [row for row in rows if row[1] == ref]
    if by_name:
        return by_name[0]
    by_id = [row for row in rows if row[0] == ref or row[0].startswith(ref)]
    if len(by_id) == 1:
        return by_id[0]
    return None


def clip_output(text) -> tuple:
    """Cap terminal output at EXEC_MAX_OUTPUT characters."""
    value = text or ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if len(value) <= EXEC_MAX_OUTPUT:
        return value, False
    return value[:EXEC_MAX_OUTPUT] + "\n…(출력 8192자 초과로 잘림)", True


def cleanup_expired_containers(now: float | None = None) -> list:
    """Remove guest containers whose TTL has passed; returns removed names."""
    now = time.time() if now is None else now
    removed = []
    try:
        rows = list_containers()
    except (OSError, subprocess.SubprocessError):
        return removed
    for row in rows:
        deadline = expires_at(row)
        if deadline is None or deadline > now:
            continue
        if row_labels(row).get(MANAGED_LABEL) != MANAGED_VALUE:
            continue
        if protection_reason(row) is not None:
            continue
        try:
            docker(["rm", "-f", row[1]], timeout=45)
        except (OSError, subprocess.SubprocessError):
            continue
        clear_ttl_override(row[0])
        removed.append(row[1])
    return removed


def reaper_loop(interval: int = REAPER_INTERVAL) -> None:
    """Background janitor: expired guest containers never outlive their TTL."""
    while True:
        time.sleep(interval)
        try:
            removed = cleanup_expired_containers()
        except Exception:  # a janitor must never take the API down
            continue
        for name in removed:
            print(f"[neoos] ttl_expired: removed {name}")


# --------------------------------------------------------------------------- #
# HTTP handler
# --------------------------------------------------------------------------- #
class Handler(BaseHTTPRequestHandler):
    server_version = "NeoOS-Podroid-VPS/3.0"

    def log_message(self, fmt: str, *args: object) -> None:
        # Keep logs useful without echoing request headers or bearer tokens.
        super().log_message(fmt, *args)

    # -- response helpers ---------------------------------------------------
    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self) -> None:
        # Echo an allowed origin only; never answer with "*".
        origin = self.headers.get("Origin", "").rstrip("/")
        if origin and origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        super().end_headers()

    def request_path(self) -> str:
        path = (self.path or "/").split("?", 1)[0]
        return path.rstrip("/") or "/"

    def docker_failed(self, exc: Exception) -> None:
        """Log the Docker failure on the phone; answer with a generic message."""
        detail = ""
        stderr = getattr(exc, "stderr", "") or ""
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        if stderr.strip():
            detail = stderr.strip().splitlines()[-1][:300]
        self.log_error("docker_error: %s: %s", type(exc).__name__, detail or "(no stderr)")
        payload = {
            "error": "docker_error",
            "message": "도커 명령을 실행하지 못했어. Podroid에서 Docker가 켜져 있는지 확인해 줘.",
            "reason": type(exc).__name__,
        }
        returncode = getattr(exc, "returncode", None)
        if isinstance(returncode, int):
            payload["exit_code"] = returncode
        if detail:
            payload["detail"] = detail
        self.send_json(500, payload)

    def authorized(self) -> bool:
        """Bearer token check. When NEOOS_API_TOKEN is empty the API is open."""
        if not TOKEN:
            return True
        scheme, separator, supplied = self.headers.get("Authorization", "").partition(" ")
        if (
            not separator
            or scheme.lower() != "bearer"
            or not hmac.compare_digest(supplied.strip(), TOKEN)
        ):
            self.send_json(401, {"error": "unauthorized"})
            return False
        return True

    def read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("invalid_content_length")
        if length < 1:
            return {}
        if length > 16384:
            raise ValueError("body_too_large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("invalid_json")
        if not isinstance(data, dict):
            raise ValueError("json_object_required")
        return data

    # -- routes -------------------------------------------------------------
    def do_OPTIONS(self) -> None:
        origin = self.headers.get("Origin", "").rstrip("/")
        if origin and not origin_allowed(origin):
            self.send_json(403, {"error": "origin_not_allowed"})
            return
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_GET(self) -> None:
        path = self.request_path()
        if path == "/health":
            # Public on purpose: only says that the panel process is alive.
            self.send_json(200, {"status": "ok", "provider": "podroid"})
            return
        if path != "/api/instances":
            self.send_json(404, {"error": "not_found"})
            return
        if not self.authorized():
            return
        try:
            rows = list_containers()
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return
        stats = container_stats()
        now = time.time()
        guests = [row for row in rows if row_labels(row).get(MANAGED_LABEL) == MANAGED_VALUE]
        self.send_json(
            200,
            {
                "provider": "podroid",
                "node": NODE_NAME,
                "region": NODE_NAME,
                "max_containers": MAX_CONTAINERS,
                # Slots count guest containers only: the phone's own containers
                # must not eat a visitor's slot.
                "capacity": {"used": len(guests), "max": MAX_CONTAINERS},
                "containers": len(rows),
                "instances": [instance_view(row, stats, now) for row in rows],
            },
        )

    def do_POST(self) -> None:
        path = self.request_path()
        if path == "/api/instances":
            if not self.authorized():
                return
            self.create_container()
            return
        if path == CLEANUP_PATH:
            if not self.authorized():
                return
            self.cleanup_guests()
            return
        match = re.fullmatch(r"/api/instances/([^/]+)/(" + ACTION_PATTERN + r")", path)
        if not match:
            if re.fullmatch(r"/api/instances/[^/]+", path):
                self.send_json(405, {"error": "method_not_allowed"})
            else:
                self.send_json(404, {"error": "not_found"})
            return
        if not self.authorized():
            return
        ref, action = match.groups()
        if action == "exec":
            self.exec_in_container(ref)
        elif action == "extend":
            self.extend_container(ref)
        else:
            self.container_action(ref, action)

    def do_DELETE(self) -> None:
        path = self.request_path()
        if path == "/api/instances":
            self.send_json(405, {"error": "method_not_allowed"})
            return
        match = re.fullmatch(r"/api/instances/([^/]+)", path)
        if not match:
            self.send_json(404, {"error": "not_found"})
            return
        if not self.authorized():
            return
        self.delete_container(match.group(1))

    def do_PUT(self) -> None:
        self.send_json(405, {"error": "method_not_allowed"})

    def do_PATCH(self) -> None:
        self.send_json(405, {"error": "method_not_allowed"})

    # -- operations ---------------------------------------------------------
    def create_container(self) -> None:
        try:
            data = self.read_body()
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
            return

        name = str(data.get("name", "")).strip()
        if not NAME_RE.fullmatch(name):
            self.send_json(
                400,
                {
                    "error": "invalid_name",
                    "message": "이름은 영문/숫자로 시작하는 2~31자(영문·숫자·_ . -)여야 해.",
                },
            )
            return

        os_choice = str(data.get("os", "ubuntu")).strip().lower()
        image = OS_IMAGES.get(os_choice)
        if not image:
            self.send_json(
                400,
                {
                    "error": "unsupported_os",
                    "message": "지원 OS: alpine, ubuntu, debian",
                    "supported": sorted(OS_IMAGES),
                },
            )
            return

        instance_type = str(data.get("instance_type") or DEFAULT_INSTANCE_TYPE).strip()
        preset = resolve_preset(instance_type)
        if preset is None:
            self.send_json(
                400,
                {
                    "error": "unsupported_instance_type",
                    "message": "지원 사양: " + ", ".join(sorted(INSTANCE_PRESETS)),
                    "supported": sorted(INSTANCE_PRESETS),
                },
            )
            return

        try:
            volume_gb = int(data.get("volume_gb", 8))
        except (TypeError, ValueError):
            self.send_json(400, {"error": "invalid_volume_gb"})
            return
        if volume_gb < 1 or volume_gb > 64:
            self.send_json(
                400, {"error": "invalid_volume_gb", "message": "volume_gb는 1~64 사이여야 해."}
            )
            return

        try:
            rows = list_containers()
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return

        guests = [row for row in rows if row_labels(row).get(MANAGED_LABEL) == MANAGED_VALUE]
        if len(guests) >= MAX_CONTAINERS:
            # Slot model: every visitor shares a fixed number of guests.
            self.send_json(
                429,
                {
                    "error": "capacity_full",
                    "message": "현재 서버 슬롯이 가득 찼습니다. 잠시 후 다시 시도해 주세요.",
                    "capacity": {"used": len(guests), "max": MAX_CONTAINERS},
                },
            )
            return
        if any(row[1] == name for row in rows):
            self.send_json(
                409,
                {"error": "container_name_taken", "name": name, "message": "이미 같은 이름의 컨테이너가 있어."},
            )
            return

        host_port = pick_host_port(used_host_ports(rows))
        if host_port is None:
            self.send_json(
                409,
                {"error": "no_free_port", "message": "8101~8199 사이에 남는 포트가 없어."},
            )
            return

        expires = int(time.time()) + TTL_SECONDS
        cpu_applied = preset["cpu"]
        mem_applied = preset["memory_mb"]
        # Fixed limits and isolation: the phone's kernel is shared with the
        # guest's neighbours, so capabilities are dropped entirely and the
        # requested size is clamped to what the node can safely spare.
        command = [
            "run",
            "-d",
            "--name",
            name,
            "-p",
            f"{host_port}:{CONTAINER_PORT}",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--memory={mem_applied}m",
            f"--cpus={cpu_label(cpu_applied)}",
            f"--pids-limit={PIDS_LIMIT}",
            "--label",
            f"{MANAGED_LABEL}={MANAGED_VALUE}",
            "--label",
            f"{EXPIRES_LABEL}={expires}",
            "--label",
            f"{TYPE_LABEL}={instance_type}",
            "--label",
            f"{VOLUME_LABEL}={volume_gb}",
            "--label",
            f"{CPU_LABEL}={cpu_label(cpu_applied)}",
            "--label",
            f"{MEM_LABEL}={mem_applied}",
            image,
            "sleep",
            "infinity",
        ]
        try:
            docker(command, timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return

        # Report what Docker actually shows, so ports and state are real.
        try:
            reloaded = list_containers()
        except (OSError, subprocess.SubprocessError):
            reloaded = []
        fresh = [row for row in reloaded if row[1] == name]
        used = len([row for row in reloaded if row_labels(row).get(MANAGED_LABEL) == MANAGED_VALUE]) or len(guests) + 1
        if fresh:
            view = instance_view(fresh[0], container_stats())
        else:
            os_label, icon = OS_LABELS[os_choice]
            view = {
                "id": name,
                "name": name,
                "state": "running",
                "docker_state": "running",
                "os": os_label,
                "icon": icon,
                "instance_type": instance_type,
                "spec": f"{cpu_label(cpu_applied)} vCPU / {memory_label(mem_applied)} RAM",
                "ip": "할당 없음 (Podroid 로컬)",
                "ports": f"{host_port}->{CONTAINER_PORT}/tcp",
                "region": NODE_NAME,
                "storage": f"{volume_gb}GB 저장공간",
                "volume_gb": volume_gb,
                "uptime": "방금 시작",
                "cpu": "—",
                "mem": "—",
                "managed": MANAGED_VALUE,
                "expires_at": expires,
                "ttl_seconds": TTL_SECONDS,
                "protected": False,
                "isReal": True,
            }
        self.send_json(
            202,
            {
                "accepted": True,
                "provider": "podroid",
                "instance": view,
                "volume_gb": volume_gb,
                "instance_type": instance_type,
                "ttl_seconds": TTL_SECONDS,
                "requested": {
                    "cpu": preset["requested_cpu"],
                    "memory_mb": preset["requested_memory_mb"],
                    "volume_gb": volume_gb,
                },
                "applied": {"cpu": cpu_applied, "memory_mb": mem_applied},
                "clamped": preset["clamped"],
                "capacity": {"used": used, "max": MAX_CONTAINERS},
            },
        )

    def container_action(self, ref: str, action: str) -> None:
        if not REF_RE.fullmatch(ref):
            self.send_json(400, {"error": "invalid_container_id"})
            return
        try:
            rows = list_containers()
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return
        target = resolve_container(rows, ref)
        if target is None:
            self.send_json(404, {"error": "container_not_found", "id": ref})
            return
        name = target[1]
        reason = protection_reason(target)
        if action == "stop" and reason is not None:
            self.send_json(
                403,
                {
                    "error": "protected_container",
                    "id": name,
                    "reason": reason,
                    "message": "NeoOS가 관리하지 않는 컨테이너는 중지할 수 없어.",
                },
            )
            return
        try:
            docker([ACTIONS[action], name], timeout=45)
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return
        self.send_json(
            202,
            {"accepted": True, "id": name, "action": action, "container_id": target[0]},
        )

    def cleanup_guests(self) -> None:
        """POST /api/instances/cleanup — remove every expired guest at once.

        Same protection rules as the janitor: only NeoOS guests past their TTL,
        never the control plane or a container NeoOS did not create.
        """
        try:
            rows = list_containers()
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return
        now = time.time()
        expired = []
        skipped = []
        for row in rows:
            deadline = expires_at(row)
            if deadline is None or deadline > now:
                continue
            if protection_reason(row) is not None:
                skipped.append(row[1])
                continue
            expired.append(row)
        removed = []
        for row in expired:
            try:
                docker(["rm", "-f", row[1]], timeout=45)
            except (OSError, subprocess.SubprocessError):
                continue
            clear_ttl_override(row[0])
            removed.append(row[1])
        try:
            remaining = [row for row in list_containers() if row_labels(row).get(MANAGED_LABEL) == MANAGED_VALUE]
        except (OSError, subprocess.SubprocessError):
            remaining = []
        self.send_json(
            200,
            {
                "accepted": True,
                "action": "cleanup",
                "removed": removed,
                "count": len(removed),
                "skipped": skipped,
                "capacity": {"used": len(remaining), "max": MAX_CONTAINERS},
            },
        )

    def extend_container(self, ref: str) -> None:
        """POST /api/instances/{id}/extend — push a guest's TTL deadline out.

        Only containers NeoOS created (and is allowed to remove) may be
        extended; the control plane and anything else is refused exactly like
        stop/delete, so this cannot be used to keep a foreign container alive.
        """
        if not REF_RE.fullmatch(ref):
            self.send_json(400, {"error": "invalid_container_id"})
            return
        try:
            data = self.read_body()
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
            return
        seconds = data.get("ttl_seconds", data.get("seconds", EXTEND_SECONDS))
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            self.send_json(400, {"error": "invalid_ttl_seconds"})
            return
        if seconds < 60 or seconds > MAX_TTL_SECONDS:
            self.send_json(
                400,
                {
                    "error": "invalid_ttl_seconds",
                    "message": f"ttl_seconds는 60~{MAX_TTL_SECONDS} 사이여야 해.",
                    "max_ttl_seconds": MAX_TTL_SECONDS,
                },
            )
            return

        try:
            rows = list_containers()
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return
        target = resolve_container(rows, ref)
        if target is None:
            self.send_json(404, {"error": "container_not_found", "id": ref})
            return
        name = target[1]
        reason = protection_reason(target)
        if reason is not None:
            self.send_json(
                403,
                {
                    "error": "protected_container",
                    "id": name,
                    "reason": reason,
                    "message": "NeoOS가 관리하는 게스트 컨테이너만 만료를 연장할 수 있어.",
                },
            )
            return

        now = time.time()
        current = expires_at(target) or int(now)
        deadline = min(max(current, int(now)) + seconds, int(now) + MAX_TTL_SECONDS)
        set_ttl_override(target[0], deadline)
        view = instance_view(target, container_stats(), now)
        self.send_json(
            200,
            {
                "accepted": True,
                "id": name,
                "action": "extend",
                "container_id": target[0],
                "expires_at": deadline,
                "ttl_seconds": max(0, int(deadline - now)),
                "extended_seconds": seconds,
                "max_ttl_seconds": MAX_TTL_SECONDS,
                "instance": view,
            },
        )

    def exec_in_container(self, ref: str) -> None:
        if not REF_RE.fullmatch(ref):
            self.send_json(400, {"error": "invalid_container_id"})
            return
        try:
            data = self.read_body()
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
            return
        command = str(data.get("cmd", "")).strip()
        if not command:
            self.send_json(400, {"error": "invalid_command", "message": "cmd가 비어 있어."})
            return
        if len(command) > EXEC_MAX_COMMAND:
            self.send_json(
                400,
                {"error": "command_too_long", "message": f"cmd는 {EXEC_MAX_COMMAND}자까지야."},
            )
            return
        if "\x00" in command:
            self.send_json(400, {"error": "invalid_command"})
            return

        try:
            rows = list_containers()
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return
        target = resolve_container(rows, ref)
        if target is None:
            self.send_json(404, {"error": "container_not_found", "id": ref})
            return
        name = target[1]
        if STATE_MAP.get((target[2] or "").lower()) != "running":
            self.send_json(409, {"error": "container_not_running", "id": name})
            return

        # `sh -c` keeps shell features (pipes, env, &&) working like a terminal.
        # Guest containers mount nothing from the phone, so a command's reach
        # stops at the container boundary.
        try:
            result = docker(["exec", name, "sh", "-c", command], timeout=EXEC_TIMEOUT)
            code = result.returncode
            raw_out, raw_err = result.stdout, result.stderr
        except subprocess.CalledProcessError as exc:
            code = exc.returncode
            raw_out, raw_err = exc.stdout, exc.stderr
        except subprocess.TimeoutExpired as exc:
            stdout, stdout_cut = clip_output(exc.stdout)
            stderr, stderr_cut = clip_output(exc.stderr)
            self.send_json(
                504,
                {
                    "error": "exec_timeout",
                    "message": f"{EXEC_TIMEOUT}초 안에 끝나지 않았어. 긴 작업은 백그라운드로 돌려 줘.",
                    "id": name,
                    "cmd": command,
                    "exit_code": None,
                    "stdout": stdout,
                    "stderr": stderr,
                    "truncated": stdout_cut or stderr_cut,
                },
            )
            return
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return

        stdout, stdout_cut = clip_output(raw_out)
        stderr, stderr_cut = clip_output(raw_err)
        self.send_json(
            200,
            {
                "id": name,
                "cmd": command,
                "exit_code": code,
                "stdout": stdout,
                "stderr": stderr,
                "truncated": stdout_cut or stderr_cut,
            },
        )

    def delete_container(self, ref: str) -> None:
        if not REF_RE.fullmatch(ref):
            self.send_json(400, {"error": "invalid_container_id"})
            return
        try:
            rows = list_containers()
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return
        target = resolve_container(rows, ref)
        if target is None:
            self.send_json(404, {"error": "container_not_found", "id": ref})
            return
        name = target[1]
        reason = protection_reason(target)
        if reason is not None:
            # Hard guard: the control plane and anything NeoOS did not create.
            self.send_json(
                403,
                {
                    "error": "protected_container",
                    "id": name,
                    "reason": reason,
                    "message": "NeoOS가 관리하는 게스트 컨테이너만 삭제할 수 있어.",
                },
            )
            return
        try:
            docker(["rm", "-f", name], timeout=45)
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return
        clear_ttl_override(target[0])
        self.send_json(
            202,
            {"accepted": True, "id": name, "action": "delete", "container_id": target[0]},
        )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    global TOKEN

    # 1) Bearer token: an env value wins, otherwise reuse the saved file, otherwise
    #    generate once and keep it — the Vercel side must not change on every run.
    token, token_source = load_or_create_token(TOKEN_FILE)
    TOKEN = token
    if token_source == "new":
        print(f"[neoos] 새 API 토큰을 만들어 저장했어: {TOKEN_FILE} (권한 600)", flush=True)
    elif token_source == "file":
        print(f"[neoos] 지난번에 저장한 API 토큰을 그대로 써: {TOKEN_FILE}", flush=True)
    elif token_source == "memory":
        print(
            f"[neoos] 경고: {TOKEN_FILE} 에 토큰을 저장하지 못했어. 이번 실행에서만 쓰는 토큰이야.",
            file=sys.stderr,
            flush=True,
        )

    if args.print_only:
        print_connection_info(token, PORT, "", token_source=token_source, tunnel_reason="disabled")
        return 0

    # 2) Serve. Bind first so a tunnel started below reaches a live port.
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        print(
            f"[neoos] {HOST}:{PORT} 를 열 수 없어요 ({exc}). "
            "PORT 환경변수로 다른 포트를 골라 주세요.",
            file=sys.stderr,
        )
        return 1
    for sig in (signal.SIGTERM,):
        try:
            signal.signal(sig, handle_stop_signal)
        except (ValueError, OSError):
            pass

    print(f"NeoOS Podroid VPS API listening on {HOST}:{PORT} (node: {NODE_NAME})")
    print(
        f"Slots: {MAX_CONTAINERS} · guest TTL: {TTL_SECONDS}s · "
        f"protected: {', '.join(sorted(PROTECTED_CONTAINERS)) or 'none'}"
        + (f" · prefixes: {', '.join(PROTECTED_PREFIXES)}" if PROTECTED_PREFIXES else "")
    )
    janitor = threading.Thread(target=reaper_loop, name="neoos-ttl-reaper", daemon=True)
    janitor.start()

    # 3) Public https address, so the deployed site can reach the phone.
    tunnel = None
    public_url = ""
    tunnel_reason = "disabled" if args.no_tunnel else ""
    if not args.no_tunnel:
        print("[neoos] cloudflared 공개 터널을 준비하는 중이야…", flush=True)
        tunnel, public_url, tunnel_reason = start_quick_tunnel(PORT)
        if tunnel_reason != "ok":
            print(f"[neoos] 공개 터널 없이 계속해({tunnel_reason}).", file=sys.stderr, flush=True)
        else:
            print(f"[neoos] 공개 주소: {public_url}", flush=True)

    print_connection_info(
        token,
        PORT,
        public_url,
        token_source=token_source,
        tunnel_reason=tunnel_reason,
    )

    # 4) Optional: keep the Vercel project's two variables in sync. Never fatal.
    if public_url:
        results = sync_vercel_env(public_url, token)
        if results:
            updated = [item["key"] for item in results if item["ok"]]
            if updated:
                print(
                    "[neoos] Vercel 환경변수 자동 갱신: " + ", ".join(updated)
                    + " — 적용하려면 Vercel에서 Redeploy 한 번이 필요해.",
                    flush=True,
                )
            for item in results:
                if not item["ok"]:
                    print(
                        f"[neoos] Vercel 환경변수 갱신 실패: {item['key']} "
                        f"({item.get('error') or 'HTTP ' + str(item.get('status'))})",
                        file=sys.stderr,
                        flush=True,
                    )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping NeoOS Podroid VPS API.")
    finally:
        server.server_close()
        stop_process(tunnel)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
