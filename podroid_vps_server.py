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
"""
from __future__ import annotations

import base64
import hmac
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TOKEN = os.environ.get("NEOOS_API_TOKEN", "").strip()
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8080"))
NODE_NAME = os.environ.get("NEOOS_NODE_NAME", "서울").strip() or "서울"

MAX_CONTAINERS = int(os.environ.get("MAX_CONTAINERS", "8"))
BACKEND = os.environ.get("NEOOS_BACKEND", "docker").strip().lower()  # docker | lxc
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

# Guests run one of three prepared images, all built locally on the phone (a
# local tag cannot be pulled): `neoos-guest-alpine` (Alpine, the smallest and
# fastest build — and the default for new guests), `neoos-guest` (Ubuntu
# 26.04 LTS, minimal) and `neoos-guest-debian` (Debian 13 Trixie, minimal).
# All three are stripped to what the panel itself needs — sshd on 2222,
# curl, ip/ping/ps — because a build that also installs a dev stack
# (Node.js, npm, Python, git) takes far longer than the console's request
# timeout on a phone (see docker/guest/Dockerfile,
# docker/guest-alpine/Dockerfile and docker/guest-debian/Dockerfile).
#
# `alpine`, `ubuntu` and `debian` each resolve to their own image (the
# console lists all three). All tags can be overridden for unusual layouts.
GUEST_IMAGE = os.environ.get("NEOOS_GUEST_IMAGE", "neoos-guest:latest").strip() or "neoos-guest:latest"
GUEST_ALPINE_IMAGE = (
    os.environ.get("NEOOS_GUEST_ALPINE_IMAGE", "neoos-guest-alpine:latest").strip()
    or "neoos-guest-alpine:latest"
)
GUEST_DEBIAN_IMAGE = (
    os.environ.get("NEOOS_GUEST_DEBIAN_IMAGE", "neoos-guest-debian:latest").strip()
    or "neoos-guest-debian:latest"
)
OS_IMAGES = {
    "alpine": GUEST_ALPINE_IMAGE,
    "ubuntu": GUEST_IMAGE,
    "debian": GUEST_DEBIAN_IMAGE,
}
# Which bundled build context each tag is built from. Built in this order so
# that if tags are overridden to the same name, the Ubuntu image's context
# wins (GUEST_IMAGE is the fallback tag the no-arg helpers use).
GUEST_IMAGE_CONTEXTS = {GUEST_ALPINE_IMAGE: "docker/guest-alpine"}
GUEST_IMAGE_CONTEXTS[GUEST_DEBIAN_IMAGE] = "docker/guest-debian"
GUEST_IMAGE_CONTEXTS[GUEST_IMAGE] = "docker/guest"
OS_LABELS = {
    "alpine": ("Alpine Linux", "🏔️"),
    "ubuntu": ("Ubuntu 26.04 LTS", "🐧"),
    "debian": ("Debian 13 Trixie", "🌀"),
    # Image-tag keys: the console's OS choice maps to an image, and a guest's
    # row only carries the image tag — so these name the base that actually
    # runs.
    "neoos-guest": ("Ubuntu 26.04 LTS", "🐧"),
    "neoos-guest-alpine": ("Alpine Linux", "🏔️"),
    "neoos-guest-debian": ("Debian 13 Trixie", "🌀"),
}

# The public free slot: one vCPU and 512MB of RAM per guest. The console and
# the docs advertise exactly these numbers, so they are the single source here.
MEMORY_LIMIT = "512m"
MEMORY_LABEL = "512MB"
CPU_LIMIT = "1"
PIDS_LIMIT = "64"
# The published host port (8101..8199) reaches the guest's SSH server:
# the guest image runs key-only sshd on 2222 (see docker/guest/).
CONTAINER_PORT = 2222
PORT_RANGE = range(8101, 8200)

# Sizes a visitor may ask for. Whatever is requested is clamped to the node's
# ceiling below, so a guest can never take more than the phone can spare —
# the panel still shows both what was asked and what was actually applied.
INSTANCE_PRESETS = {
    "podroid-guest": {"cpu": 1, "memory_mb": 512},  # legacy default / free slot
    "free": {"cpu": 1, "memory_mb": 512},
    "starter": {"cpu": 1, "memory_mb": 1024},
    "balanced": {"cpu": 2, "memory_mb": 1024},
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


def guest_build_context(image: str | None = None) -> str:
    """Directory holding the Dockerfile for a guest image tag.

    Each guest image is built from its own bundled context (docker/guest/,
    docker/guest-alpine/, docker/guest-debian/) — which is also where it
    lands inside the backend image — and either can be overridden for
    unusual layouts with NEOOS_GUEST_CONTEXT / NEOOS_GUEST_ALPINE_CONTEXT /
    NEOOS_GUEST_DEBIAN_CONTEXT.
    """
    tag = (image or GUEST_IMAGE).strip() or GUEST_IMAGE
    directory = GUEST_IMAGE_CONTEXTS.get(tag, "docker/guest")
    if directory.endswith("guest-alpine"):
        variable = "NEOOS_GUEST_ALPINE_CONTEXT"
    elif directory.endswith("guest-debian"):
        variable = "NEOOS_GUEST_DEBIAN_CONTEXT"
    else:
        variable = "NEOOS_GUEST_CONTEXT"
    configured = os.environ.get(variable, "").strip()
    if configured:
        return configured
    return str(Path(__file__).resolve().parent / directory)


# -- guest image readiness ---------------------------------------------------
# Guest images are local-only tags: they cannot be pulled, so a missing image
# is built from its bundled context. That build is slow on the phone — far
# past the console's request timeout — so create must never build inline: a
# create that "waits" for the build dies at the gateway long before the
# container runs, and the guest simply never appears. Instead the build runs
# in a background thread and create refuses fast until the image is ready.
#
# Each tag keeps its own state, because the images build (and fail)
# separately: the Alpine image finishing must not make the Ubuntu one look
# ready, and a broken Ubuntu build must not block Alpine.
#
# A failed build is recorded as 'failed' with its reason and is not retried
# for GUEST_IMAGE_FAILED_COOLDOWN seconds. Without that, every create
# restarted the same failing build and the console spun in a
# rebuild-503-rebuild loop that never told anyone what broke.

GUEST_IMAGE_CHECK_TTL = 30.0
GUEST_IMAGE_FAILED_COOLDOWN = float(os.environ.get("NEOOS_GUEST_BUILD_COOLDOWN", "300"))
_guest_image_lock = threading.Lock()
_guest_images: dict = {}


def _guest_image_tag(image: str | None = None) -> str:
    return (image or GUEST_IMAGE).strip() or GUEST_IMAGE


def _guest_image_slot_locked(tag: str) -> dict:
    slot = _guest_images.get(tag)
    if slot is None:
        slot = {"state": "unknown", "error": None, "at": 0.0}
        _guest_images[tag] = slot
    return slot


def _guest_image_slot(image: str | None = None) -> dict:
    tag = _guest_image_tag(image)
    with _guest_image_lock:
        return _guest_image_slot_locked(tag)


def _guest_image_inspect_ok(image: str | None = None) -> bool:
    try:
        docker(["image", "inspect", _guest_image_tag(image)], timeout=15)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def guest_image_state(image: str | None = None) -> str:
    """'ready' | 'building' | 'missing' | 'failed' — cached inspect, never builds."""
    tag = _guest_image_tag(image)
    with _guest_image_lock:
        slot = _guest_image_slot_locked(tag)
        state = slot["state"]
        age = time.time() - slot["at"]
    if state == "building":
        return "building"
    if state == "failed" and age < GUEST_IMAGE_FAILED_COOLDOWN:
        return "failed"
    if state in ("ready", "missing") and age < GUEST_IMAGE_CHECK_TTL:
        return state
    ok = _guest_image_inspect_ok(tag)
    with _guest_image_lock:
        slot = _guest_image_slot_locked(tag)
        # A build may have started while the inspect ran; don't undo it.
        if slot["state"] == "building":
            return "building"
        slot["state"] = "ready" if ok else "missing"
        slot["at"] = time.time()
        if ok:
            slot["error"] = None
        return slot["state"]


def guest_image_error(image: str | None = None) -> str | None:
    """Why the last build of this image failed (None when it did not)."""
    with _guest_image_lock:
        return _guest_image_slot_locked(_guest_image_tag(image)).get("error")


def guest_image_retry_after(image: str | None = None) -> int:
    """Seconds until a failed build may be attempted again."""
    with _guest_image_lock:
        slot = _guest_image_slot_locked(_guest_image_tag(image))
        if slot["state"] != "failed":
            return 0
        wait = GUEST_IMAGE_FAILED_COOLDOWN - (time.time() - slot["at"])
    return max(0, int(wait + 0.999))


def _describe_build_error(exc: Exception) -> str:
    """One short line from a failed `docker build`, for the console/admin.

    Python's own message is just the command repr, so when the failure
    carries stderr (Docker's last lines: the real reason) that is what the
    console shows instead.
    """
    text = str(exc).strip() or exc.__class__.__name__
    stderr = getattr(exc, "stderr", "") or ""
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", "replace")
    tail = " ".join(stderr.strip().splitlines()[-3:])
    if tail and tail not in text:
        if text.startswith("Command "):
            # The command repr says nothing; Docker's stderr is the reason.
            text = tail
        else:
            text = f"{text} — {tail}"
    return " ".join(text.split())[:400]


def _build_guest_image_worker(image: str) -> None:
    tag = _guest_image_tag(image)
    try:
        docker(["build", "-t", tag, guest_build_context(tag)], timeout=1800)
        error = None
    except (OSError, subprocess.SubprocessError) as exc:
        error = _describe_build_error(exc)
    except Exception as exc:  # a dying thread must not leave "building" forever
        error = _describe_build_error(exc)
    with _guest_image_lock:
        slot = _guest_image_slot_locked(tag)
        slot["state"] = "ready" if error is None else "failed"
        slot["error"] = error
        slot["at"] = time.time()


def ensure_guest_image_async(image: str | None = None) -> str:
    """'ready' to proceed, 'building' while the phone builds, 'failed' to stop.

    Starts the one-time background build when the image is missing. A failed
    build stays 'failed' (with its reason) for GUEST_IMAGE_FAILED_COOLDOWN
    seconds, so a create storm cannot turn one broken Dockerfile into an
    endless rebuild-503 loop. After the cooldown a create tries once more,
    and a manual `docker build` on the phone is picked up by the inspect
    that runs before that retry.
    """
    tag = _guest_image_tag(image)
    if guest_image_state(tag) == "ready":
        return "ready"
    with _guest_image_lock:
        slot = _guest_image_slot_locked(tag)
        if slot["state"] == "building":
            return "building"
        if slot["state"] == "failed" and time.time() - slot["at"] < GUEST_IMAGE_FAILED_COOLDOWN:
            return "failed"
        slot["state"] = "building"
        slot["error"] = None
        slot["at"] = time.time()
    threading.Thread(
        target=_build_guest_image_worker,
        args=(tag,),
        name="neoos-guest-build",
        daemon=True,
    ).start()
    return "building"


def guest_image_report() -> dict:
    """Per-OS guest image state for /api/instances (console + admin page)."""
    report = {}
    for os_choice in sorted(OS_IMAGES):
        tag = OS_IMAGES[os_choice]
        state = guest_image_state(tag)
        entry = {"image": tag, "state": state}
        if state == "failed":
            entry["error"] = guest_image_error(tag) or ""
            entry["retry_after"] = guest_image_retry_after(tag)
        report[os_choice] = entry
    return report


# The default image's state dict, kept as a module attribute for callers (and
# tests) that reach for it directly.
_guest_image = _guest_image_slot(GUEST_IMAGE)


def container_ips(rows: list) -> dict:
    """Internal bridge IP per container id (12-char short form).

    `docker ps` never shows IPs, so this is one extra inspect call for
    every listed container. Best effort like container_stats(): any
    failure degrades to {} and the views fall back to the "no address"
    label instead of breaking the list. Host-network containers (the
    control plane) have no bridge IP and stay unmapped on purpose.
    """
    ids = [row[0] for row in rows if row and row[0]]
    if not ids:
        return {}
    fmt = "{{.Id}}|{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"
    try:
        result = docker(["inspect", "--format", fmt, *ids], timeout=15)
    except (OSError, subprocess.SubprocessError):
        return {}
    ips = {}
    for line in (result.stdout or "").splitlines():
        cid, separator, ip = line.partition("|")
        cid = cid.strip()
        ip = ip.strip()
        if separator and cid and ip:
            ips[cid[:12]] = ip
    return ips


# -- list metrics cache ------------------------------------------------------
# `docker stats` costs ~10s on the phone and the inspect for IPs adds more,
# so the list endpoint must not pay that price on every request. Stats and
# IPs refresh in a background thread and the list serves the last snapshot;
# numbers can lag one refresh behind, which the UI already tolerates (it
# renders "—" for a container with no stats yet).

METRICS_TTL_SECONDS = 15.0
_metrics_lock = threading.Lock()
_metrics_cache = {"stats": {}, "ips": {}, "at": 0.0}
_metrics_refreshing = False


def _refresh_metrics(rows: list) -> None:
    global _metrics_refreshing
    try:
        stats = container_stats()
        ips = container_ips(rows)
        with _metrics_lock:
            _metrics_cache["stats"] = stats
            _metrics_cache["ips"] = ips
            _metrics_cache["at"] = time.time()
    finally:
        with _metrics_lock:
            _metrics_refreshing = False


def metrics_snapshot(rows: list) -> tuple:
    """Last known (stats, ips); starts a background refresh when stale."""
    global _metrics_refreshing
    with _metrics_lock:
        stale = time.time() - _metrics_cache["at"] > METRICS_TTL_SECONDS
        start = stale and not _metrics_refreshing
        if start:
            _metrics_refreshing = True
        stats = _metrics_cache["stats"]
        ips = _metrics_cache["ips"]
    if start:
        threading.Thread(
            target=_refresh_metrics,
            args=(rows,),
            name="neoos-metrics-refresh",
            daemon=True,
        ).start()
    return stats, ips


def row_labels(row: list) -> dict:
    return parse_labels(row[7] if len(row) > 7 else "")


COMPOSE_PROJECT_LABEL = "com.docker.compose.project"


def panel_visible(row: list) -> bool:
    """Whether the console list shows this container at all.

    The list used to show every container on the phone, which meant
    image builds leaked in: each build step runs in a short-lived,
    auto-named container, so the list churned on every refresh and
    junk like 'peaceful_fermi' looked like a server. The console is a
    VPS panel, not a Docker dashboard — it shows guests and the
    compose stack that runs the panel itself, nothing else. Hidden
    containers still exist on the phone; actions and the reaper keep
    working off the full list.
    """
    labels = row_labels(row)
    return labels.get(MANAGED_LABEL) == MANAGED_VALUE or COMPOSE_PROJECT_LABEL in labels


def container_diagnostic(row: list) -> dict:
    """One raw row for the admin diagnostics view: every container on the
    phone, whether the panel list shows it, and the label facts behind
    that decision. The console list hides non-guest, non-stack containers
    on purpose — but then "my server is not in the list" is unanswerable
    from the site, because the hidden ones are invisible everywhere.
    This is the window into the phone's actual Docker state; it carries
    names/states/images only, never env or secrets."""
    labels = row_labels(row)
    return {
        "id": row[0],
        "name": row[1],
        "docker_state": row[2],
        "image": row[3],
        "managed": labels.get(MANAGED_LABEL, ""),
        "compose": COMPOSE_PROJECT_LABEL in labels,
        "visible": panel_visible(row),
    }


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


def instance_view(row: list, stats: dict, now: float | None = None, ips: dict | None = None) -> dict:
    now = time.time() if now is None else now
    container_id, name, state, image, running_for, status, ports = row[:7]
    labels = row_labels(row)
    image_key = (image or "").split(":")[0].split("/")[-1]
    os_label, icon = OS_LABELS.get(image_key, (image or "Linux", "🧱"))
    metrics = stats.get(container_id, {})
    internal_ip = (ips or {}).get(container_id)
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
        # The guest's real bridge IP when Docker reports one; only
        # host-network containers (the control plane itself) have none.
        # It is a phone-local address — reachable from the phone/LAN via
        # the published host port, never a public IP (carrier CGNAT).
        "ip": internal_ip or "할당 없음 (Podroid 로컬)",
        # Public SSH endpoint (bore.pub:<port>) while the guest's tunnel
        # is up; None until the tunnel reports its port, and always None
        # when tunnels are disabled. This is the only guest address
        # reachable from the open internet.
        "ssh_public": public_ssh_address(name),
        # Guests run as root inside their own container (the Docker
        # default — the guest image has no USER directive). That root is
        # contained by the create-time isolation: cap-drop=ALL,
        # no-new-privileges and the CPU/memory/PID caps. Anything that
        # is not a NeoOS guest gets no such promise (None).
        "user": "root" if labels.get(MANAGED_LABEL) == MANAGED_VALUE else None,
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


# ---------------------------------------------------------------------------
# Persistent web-terminal sessions
#
# The web terminal used to run every command in a brand-new `sh -c`, so
# `cd`, `export` and everything else a real terminal remembers evaporated
# between commands. Now each guest gets one long-lived shell
# (`docker exec -i <name> sh`) brokered by the backend: a command goes to
# the shell's stdin, then a sentinel printf carrying the exit code marks
# the end of its output. Shell state (cwd, env, variables) survives
# across commands like a real terminal. Still not a PTY — full-screen
# interactive programs (vim, top) cannot run — and stdout/stderr arrive
# merged, exactly as a terminal shows them.
# ---------------------------------------------------------------------------
TERM_TIMEOUT = 25  # seconds per terminal command before the shell is reset


class TermTimeout(Exception):
    def __init__(self, partial: str):
        super().__init__("terminal command timed out")
        self.partial = partial


class TermSession:
    def __init__(self, container: str):
        self.container = container
        self.proc = subprocess.Popen(
            ["docker", "exec", "-i", container, "sh"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.lock = threading.Lock()
        self.cond = threading.Condition()
        self.buf = ""
        self.counter = 0
        self.dead = False
        self.reader = threading.Thread(target=self._pump, daemon=True)
        self.reader.start()

    def _pump(self) -> None:
        try:
            while True:
                chunk = os.read(self.proc.stdout.fileno(), 4096)
                if not chunk:
                    break
                with self.cond:
                    self.buf += chunk.decode("utf-8", "replace")
                    self.cond.notify_all()
        except OSError:
            pass
        with self.cond:
            self.dead = True
            self.cond.notify_all()

    def close(self) -> None:
        try:
            self.proc.kill()
        except OSError:
            pass

    def run(self, command: str, timeout: int) -> tuple:
        with self.lock:
            if self.dead or self.proc.poll() is not None:
                raise OSError("terminal shell is not running")
            self.counter += 1
            marker = f"__NEOOS_END_{self.counter}__:"
            try:
                self.proc.stdin.write(
                    (command + "\nprintf '\\n" + marker + "%s\\n' \"$?\"\n").encode()
                )
                self.proc.stdin.flush()
            except (OSError, ValueError) as exc:
                self.dead = True
                raise OSError("terminal shell write failed") from exc
            deadline = time.monotonic() + timeout
            with self.cond:
                while True:
                    idx = self.buf.find(marker)
                    if idx >= 0:
                        end = self.buf.find("\n", idx)
                        code_text = self.buf[
                            idx + len(marker): end if end >= 0 else len(self.buf)
                        ]
                        output = self.buf[:idx]
                        self.buf = self.buf[end + 1:] if end >= 0 else ""
                        if output.endswith("\n"):
                            output = output[:-1]
                        try:
                            code = int(code_text.strip())
                        except ValueError:
                            code = 0
                        return output, code
                    if self.dead:
                        raise OSError("terminal shell exited")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        partial = self.buf
                        self.buf = ""
                        self.close()
                        self.dead = True
                        raise TermTimeout(partial)
                    self.cond.wait(remaining)


_term_sessions: dict = {}
_term_sessions_lock = threading.Lock()


def get_term_session(name: str) -> TermSession:
    with _term_sessions_lock:
        session = _term_sessions.get(name)
        if session is not None and (
            session.dead or session.proc.poll() is not None
        ):
            _term_sessions.pop(name, None)
            session = None
        if session is None:
            session = TermSession(name)
            _term_sessions[name] = session
        return session


def drop_term_session(name: str) -> None:
    with _term_sessions_lock:
        session = _term_sessions.pop(name, None)
    if session is not None:
        session.close()


# ---------------------------------------------------------------------------
# SSH key injection at create time
#
# Guests are key-only and ship with no authorized key, so SSH used to be
# unreachable until the owner hand-installed a key through the web
# terminal — too many steps for the panel's audience. The panel now
# offers an optional public-key field (remembered by the browser), and
# the backend writes it into the guest right after `docker run`. The key
# is strictly shape-checked and base64-wrapped into the guest, so it can
# never break out of the echo it travels in.
# ---------------------------------------------------------------------------
SSH_KEY_RE = re.compile(
    r"(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256|ecdsa-sha2-nistp384|ecdsa-sha2-nistp521)"
    r" [A-Za-z0-9+/=]{40,}( .*)?"
)


def install_ssh_key(name: str, key: str) -> bool:
    encoded = base64.b64encode(key.encode()).decode()
    script = (
        "mkdir -p /home/ubuntu/.ssh && "
        f"echo {encoded} | base64 -d >> /home/ubuntu/.ssh/authorized_keys && "
        "chown -R ubuntu:ubuntu /home/ubuntu/.ssh && "
        "chmod 700 /home/ubuntu/.ssh && "
        "chmod 600 /home/ubuntu/.ssh/authorized_keys && "
        # A freshly created account is password-locked ('!' in shadow),
        # which some sshd builds treat as a locked account and refuse
        # even for key login. '*' keeps password login impossible while
        # marking the account usable.
        "(sed -i 's/^ubuntu:!:/ubuntu:*:/' /etc/shadow || true)"
    )
    try:
        docker(["exec", name, "sh", "-c", script], timeout=20)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


# ---------------------------------------------------------------------------
# Public SSH tunnels (bore)
#
# Guests publish their SSH port on the phone only — carrier CGNAT means
# there is no public route in. ngrok's TCP endpoints need credit-card
# verification, so each guest instead gets a public TCP endpoint from
# bore.pub: no account, no card, one `bore` process per guest forwarding
# its published host port. The address is random per tunnel and lives
# exactly as long as the guest does. SSH stays key-only, so the open
# port exposes nothing beyond the login prompt. Set SSH_TUNNEL=off (or
# ship an image without the bore binary) and everything degrades to the
# phone-local behaviour.
# ---------------------------------------------------------------------------
BORE_BIN = shutil.which("bore")
BORE_SERVER = os.environ.get("BORE_SERVER", "bore.pub").strip() or "bore.pub"
SSH_TUNNEL_ENABLED = os.environ.get("SSH_TUNNEL", "on").strip().lower() not in ("0", "off", "no")
BORE_PORT_RE = re.compile(r"(?:remote_port=|listening at [^ :]+:)(\d{2,5})")

_tunnels: dict = {}
_tunnels_lock = threading.Lock()


def start_ssh_tunnel(name: str, host_port: int) -> None:
    if not SSH_TUNNEL_ENABLED or not BORE_BIN:
        return
    with _tunnels_lock:
        current = _tunnels.get(name)
        if current is not None and current["proc"].poll() is None:
            return
        try:
            proc = subprocess.Popen(
                [BORE_BIN, "local", str(host_port), "--to", BORE_SERVER],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except OSError:
            return
        entry = {"proc": proc, "public": None}
        _tunnels[name] = entry

    def watch() -> None:
        try:
            for line in proc.stdout or []:
                match = BORE_PORT_RE.search(line)
                if match:
                    with _tunnels_lock:
                        if _tunnels.get(name) is entry:
                            entry["public"] = f"{BORE_SERVER}:{match.group(1)}"
        except (OSError, ValueError):
            pass

    threading.Thread(target=watch, name=f"bore-{name}", daemon=True).start()


def stop_ssh_tunnel(name: str) -> None:
    with _tunnels_lock:
        entry = _tunnels.pop(name, None)
    if entry is not None:
        try:
            entry["proc"].terminate()
        except OSError:
            pass


def stop_all_ssh_tunnels() -> None:
    with _tunnels_lock:
        names = list(_tunnels)
    for tunnel_name in names:
        stop_ssh_tunnel(tunnel_name)


def public_ssh_address(name: str) -> str | None:
    with _tunnels_lock:
        entry = _tunnels.get(name)
        return entry["public"] if entry else None


def sweep_ssh_tunnels() -> None:
    """(Re)start tunnels for managed guests that are already running.

    Used at boot: the backend container restarts far more often than the
    guests do, and a guest without its tunnel silently loses its public
    SSH address until the next create.
    """
    if not SSH_TUNNEL_ENABLED or not BORE_BIN:
        return
    try:
        rows = list_containers()
    except (OSError, subprocess.SubprocessError):
        return
    for row in rows:
        if row_labels(row).get(MANAGED_LABEL) != MANAGED_VALUE:
            continue
        if (row[2] or "").lower() != "running":
            continue
        for host_port, container_port, _proto in PORT_MAPPING_RE.findall(
            row[6] if len(row) > 6 else ""
        ):
            if int(container_port) == CONTAINER_PORT:
                start_ssh_tunnel(row[1], int(host_port))
                break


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
        stop_ssh_tunnel(row[1])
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
        visible = [row for row in rows if panel_visible(row)]
        stats, ips = metrics_snapshot(visible)
        now = time.time()
        guests = [row for row in rows if row_labels(row).get(MANAGED_LABEL) == MANAGED_VALUE]
        self.send_json(
            200,
            {
                "provider": "podroid",
                "node": NODE_NAME,
                "region": NODE_NAME,
                # `guest_image` / `guest_image_error` describe the Ubuntu
                # image, which older consoles read; `guest_images` carries
                # the state of every image the console can pick, so a
                # failed build can be shown with its reason instead of a
                # vague "preparing".
                "guest_image": guest_image_state(),
                "guest_image_error": guest_image_error(),
                "guest_images": guest_image_report(),
                "max_containers": MAX_CONTAINERS,
                # Slots count guest containers only: the phone's own containers
                # must not eat a visitor's slot.
                "capacity": {"used": len(guests), "max": MAX_CONTAINERS},
                "containers": len(visible),
                "instances": [instance_view(row, stats, now, ips) for row in visible],
                # Admin-only surface in practice (the /cloud page ignores
                # it): the phone's full container list, so "not in the
                # list" can be diagnosed from the admin page instead of
                # needing a terminal on the phone.
                "diagnostics": {
                    "containers_total": len(rows),
                    "containers": [container_diagnostic(row) for row in rows],
                },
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

        ssh_public_key = str(data.get("ssh_public_key", "")).strip()
        if ssh_public_key and not SSH_KEY_RE.fullmatch(ssh_public_key):
            self.send_json(
                400,
                {
                    "error": "invalid_ssh_key",
                    "message": "SSH 공개키 형식이 아니야. ssh-ed25519 또는 ssh-rsa 로 시작하는 공개키 한 줄이어야 해.",
                },
            )
            return

        os_choice = str(data.get("os", "alpine")).strip().lower()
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
            # sshd needs to become the login user (setuid/setgid), and
            # file ownership fixes need chown — with literally every
            # capability dropped, sshd accepted the connection and then
            # died setting up the session ("connection reset"). Add back
            # only the identity/ownership set; the dangerous ones
            # (SYS_ADMIN, NET_ADMIN, NET_RAW, MKNOD, SYS_PTRACE...) stay
            # dropped.
            "--cap-add=SETUID,SETGID,CHOWN,FOWNER,DAC_OVERRIDE",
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
        build_state = ensure_guest_image_async(image)
        if build_state != "ready":
            if build_state == "failed":
                detail = guest_image_error(image) or ""
                self.send_json(
                    503,
                    {
                        "error": "guest_image_build_failed",
                        "image": image,
                        "os": os_choice,
                        "detail": detail,
                        "retry_after": guest_image_retry_after(image),
                        "message": (
                            "게스트 이미지를 폰에서 만들다가 실패했어요. "
                            + (detail[:200] + " " if detail else "")
                            + "잠시 뒤 다시 시도하거나, 폰 터미널에서 docker build -t "
                            + image
                            + " "
                            + GUEST_IMAGE_CONTEXTS.get(image, "docker/guest")
                            + " 를 직접 실행해 원인을 확인해 줘."
                        ),
                    },
                )
                return
            self.send_json(
                503,
                {
                    "error": "guest_image_building",
                    "image": image,
                    "os": os_choice,
                    "message": "게스트 이미지를 폰에서 만드는 중이에요. 처음 한 번만 시간이 걸려요. 잠시 뒤 다시 눌러 주세요.",
                },
            )
            return
        # Podroid's dockerd runs restricted: it may reject --cap-add (the
        # 98a83cd hardening) even though the same flags work on a normal
        # host — creation worked until that commit and has failed with
        # docker_error since. Retry once without the cap-add so the guest
        # still starts; only the sshd session hardening is lost on hosts
        # that cannot grant the caps. A failure here is never a name
        # clash (that is checked above), so a retry cannot mask one.
        run_error = None
        try:
            docker(command, timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            run_error = exc
        if run_error is not None:
            self.log_error(
                "docker run with --cap-add failed (%s); retrying without it",
                type(run_error).__name__,
            )
            reduced = [arg for arg in command if not arg.startswith("--cap-add=")]
            try:
                docker(reduced, timeout=180)
                run_error = None
            except (OSError, subprocess.SubprocessError) as exc:
                run_error = exc
        if run_error is not None:
            self.docker_failed(run_error)
            return

        # Report what Docker actually shows, so ports and state are real.
        try:
            reloaded = list_containers()
        except (OSError, subprocess.SubprocessError):
            reloaded = []
        fresh = [row for row in reloaded if row[1] == name]
        used = len([row for row in reloaded if row_labels(row).get(MANAGED_LABEL) == MANAGED_VALUE]) or len(guests) + 1
        if not fresh:
            # docker run reported success but the container is not there.
            # The old code fabricated a "running" view here, so the
            # console celebrated a guest that did not exist — and it
            # "vanished" on the next refresh. Fail loudly instead, so
            # the real cause surfaces where the user can see it.
            self.send_json(
                502,
                {
                    "error": "create_unverified",
                    "message": "서버를 만들라고 했는데 실제로 생기지 않았어요. 폰 터미널에서 docker ps -a 로 상태를 확인해 주세요.",
                },
            )
            return
        # No stats here: `docker stats` costs ~10s on the phone and the
        # console re-syncs the list (with live numbers) right after a
        # create anyway. Metrics read "—" in this one response.
        view = instance_view(fresh[0], {}, None, container_ips(reloaded))
        ssh_key_installed = False
        if ssh_public_key:
            ssh_key_installed = install_ssh_key(name, ssh_public_key)
        start_ssh_tunnel(name, host_port)
        self.send_json(
            202,
            {
                "accepted": True,
                "provider": "podroid",
                "instance": view,
                "ssh_key_installed": ssh_key_installed,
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
        if reason is not None:
            # Every action is guarded, not just stop: start/restart used to
            # skip this check, so the control plane (this backend, the
            # tunnel) could be bounced through the panel by anyone with a
            # login — taking the whole service down with one call.
            self.send_json(
                403,
                {
                    "error": "protected_container",
                    "id": name,
                    "reason": reason,
                    "message": "NeoOS가 관리하지 않는 컨테이너는 시작·중지·재시작할 수 없어.",
                },
            )
            return
        try:
            docker([ACTIONS[action], name], timeout=45)
        except (OSError, subprocess.SubprocessError) as exc:
            self.docker_failed(exc)
            return
        if action in ("stop", "reboot"):
            drop_term_session(name)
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
        # Stats skipped for the same reason as in create: the deadline is
        # what this response is about, and `docker stats` is ~10s of phone
        # time. The console's next list sync carries live numbers again.
        view = instance_view(target, {}, now, container_ips(rows))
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
        reason = protection_reason(target)
        if reason is not None:
            # The web terminal is a guest-only door, exactly like
            # stop/delete/extend: the control plane and any container
            # NeoOS did not create stay unreachable from here.
            self.send_json(
                403,
                {
                    "error": "protected_container",
                    "id": name,
                    "reason": reason,
                    "message": "NeoOS가 관리하는 게스트 컨테이너에서만 명령을 실행할 수 있어.",
                },
            )
            return
        if STATE_MAP.get((target[2] or "").lower()) != "running":
            self.send_json(409, {"error": "container_not_running", "id": name})
            return

        # One persistent shell per guest (see TermSession above): shell
        # state survives between commands like a real terminal. Guest
        # containers mount nothing from the phone, so a command's reach
        # still stops at the container boundary.
        try:
            session = get_term_session(name)
            raw_out, code = session.run(command, timeout=TERM_TIMEOUT)
        except TermTimeout as exc:
            stdout, stdout_cut = clip_output(exc.partial)
            self.send_json(
                504,
                {
                    "error": "exec_timeout",
                    "message": f"{TERM_TIMEOUT}초 안에 끝나지 않았어. 터미널을 새로 시작했으니 긴 작업은 백그라운드로 돌려 줘.",
                    "id": name,
                    "cmd": command,
                    "exit_code": None,
                    "stdout": stdout,
                    "stderr": "",
                    "truncated": stdout_cut,
                },
            )
            return
        except (OSError, subprocess.SubprocessError) as exc:
            drop_term_session(name)
            self.docker_failed(exc)
            return

        stdout, stdout_cut = clip_output(raw_out)
        self.send_json(
            200,
            {
                "id": name,
                "cmd": command,
                "exit_code": code,
                "stdout": stdout,
                "stderr": "",
                "truncated": stdout_cut,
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
        drop_term_session(name)
        stop_ssh_tunnel(name)
        clear_ttl_override(target[0])
        # Verify, like create does: report only what Docker shows now.
        # Without this, a removal that did not actually take would still
        # answer success, and the console would keep listing a guest the
        # user believes is deleted.
        try:
            remaining = list_containers()
        except (OSError, subprocess.SubprocessError):
            remaining = None
        if remaining is None or any(row[1] == name for row in remaining):
            self.send_json(
                502,
                {
                    "error": "delete_unverified",
                    "message": "서버를 지우라고 했는데 아직 남아 있어요. 폰 터미널에서 docker ps -a 로 상태를 확인해 주세요.",
                },
            )
            return
        self.send_json(
            202,
            {"accepted": True, "id": name, "action": "delete", "container_id": target[0]},
        )


def main() -> int:
    if not TOKEN:
        print(
            "[neoos] NEOOS_API_TOKEN is not set: the panel answers without a bearer token.\n"
            "        Set it (e.g. export NEOOS_API_TOKEN=$(python3 -c 'import secrets;"
            "print(secrets.token_urlsafe(32))')) before exposing the port."
        )
    print(f"NeoOS Podroid VPS API listening on {HOST}:{PORT} (node: {NODE_NAME})")
    print(
        f"Slots: {MAX_CONTAINERS} · guest TTL: {TTL_SECONDS}s · "
        f"protected: {', '.join(sorted(PROTECTED_CONTAINERS)) or 'none'}"
        + (f" · prefixes: {', '.join(PROTECTED_PREFIXES)}" if PROTECTED_PREFIXES else "")
    )
    janitor = threading.Thread(target=reaper_loop, name="neoos-ttl-reaper", daemon=True)
    janitor.start()
    # Start the one-time guest image build at boot, not on first create:
    # a create that arrives while the image builds is refused with 503,
    # so having the build already running (or done) makes that rare.
    ensure_guest_image_async()
    sweep_ssh_tunnels()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping NeoOS Podroid VPS API.")
    finally:
        stop_all_ssh_tunnels()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
