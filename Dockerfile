# syntax=docker/dockerfile:1
#
# NeoOS-2 backend image — one image, four services, one port.
#
#   NEOOS_SERVICE=podroid  /api/instances 게이트웨이 뒤의 컨테이너 패널  (도커 소켓 필요)
#   NEOOS_SERVICE=status   읽기 전용 도커 상태 API                      (도커 소켓 필요)
#   NEOOS_SERVICE=mcp      NeoOS MCP 서버 (streamable-http + SQLite)
#   NEOOS_SERVICE=ai       /ai 채팅 백엔드 (OpenAI 호환 API 프록시)
#
# 포트는 어디서나 $PORT 로 정해진다: EC2·Render·docker compose 는 8000,
# Hugging Face Space 는 7860 (컨테이너에 SPACE_ID 가 있고 PORT 가 비어 있을 때).
#
#   docker build -t neoos-2 .
#   docker run --network host --env-file .env -v /var/run/docker.sock:/var/run/docker.sock neoos-2
#
FROM python:3.12-slim-bookworm

ARG DOCKER_CLI_VERSION=28.5.2
ARG TARGETARCH

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/home/neoos \
    NEOOS_SERVICE=podroid \
    HOST=0.0.0.0 \
    PORT=8000 \
    NEOOS_DATA_DIR=/data

# podroid_vps_server.py / vps_server.py 는 호스트의 Docker 데몬을 `docker` CLI 로
# 조종한다. 공식 정적 CLI 바이너리만 골라 넣어 데몬은 이미지에 넣지 않는다
# (amd64·arm64 모두 같은 Dockerfile 로 빌드된다). 다운로드·압축 해제는 이미지에
# 들어 있는 python3 로 해서 curl·tar 같은 추가 패키지를 설치하지 않는다.
RUN python3 - <<'PY'
import io, os, tarfile, urllib.request

arch = {"amd64": "x86_64", "arm64": "aarch64", "arm": "armhf"}.get(os.environ.get("TARGETARCH") or "amd64")
if arch is None:
    raise SystemExit("unsupported TARGETARCH: " + (os.environ.get("TARGETARCH") or "?"))
version = os.environ.get("DOCKER_CLI_VERSION", "28.5.2")
url = f"https://download.docker.com/linux/static/stable/{arch}/docker-{version}.tgz"
blob = urllib.request.urlopen(url, timeout=180).read()
with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
    source = archive.extractfile("docker/docker")
    with open("/usr/local/bin/docker", "wb") as target:
        target.write(source.read())
os.chmod("/usr/local/bin/docker", 0o755)
PY

# 게스트 SSH 공개 터널용 bore 클라이언트 (ekzhang/bore). ngrok TCP는 카드
# 인증이 필요해서, 가입·카드 없는 bore.pub 릴레이로 게스트 포트를 연다.
# 바이너리가 없으면 백엔드는 터널 없이(폰 로컬 접속만) 동작한다.
ARG BORE_VERSION=0.6.0
RUN python3 - <<'PY'
import io, os, tarfile, urllib.request

arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(os.environ.get("TARGETARCH") or "amd64")
if arch is None:
    raise SystemExit("unsupported TARGETARCH for bore: " + (os.environ.get("TARGETARCH") or "?"))
version = os.environ.get("BORE_VERSION", "0.6.0")
url = f"https://github.com/ekzhang/bore/releases/download/v{version}/bore-v{version}-{arch}-unknown-linux-musl.tar.gz"
blob = urllib.request.urlopen(url, timeout=180).read()
with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
    member = next(
        m for m in archive.getmembers()
        if m.isfile() and m.name.rstrip("/").rsplit("/", 1)[-1] == "bore"
    )
    source = archive.extractfile(member)
    with open("/usr/local/bin/bore", "wb") as target:
        target.write(source.read())
os.chmod("/usr/local/bin/bore", 0o755)
PY

# UID 1000: Hugging Face Spaces 가 컨테이너를 이 uid 로 실행한다.
RUN docker --version \
    && useradd --create-home --uid 1000 --shell /usr/sbin/nologin neoos \
    && mkdir -p /app /data \
    && chown -R neoos:neoos /data

WORKDIR /app

# mcp 서비스만 의존성이 필요하다. podroid·status·ai 는 표준 라이브러리만 쓴다.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=neoos:neoos . .
RUN chmod +x /app/docker/entrypoint.sh /app/docker/healthcheck.py

USER 1000:1000
WORKDIR /app

# 8000: EC2 · Render · compose 기본값 / 7860: Hugging Face Spaces 기본값
EXPOSE 8000 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python3", "/app/docker/healthcheck.py"]

ENTRYPOINT ["/app/docker/entrypoint.sh"]
