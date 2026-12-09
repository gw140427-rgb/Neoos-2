# NeoOS guest image — what every guest container on the phone runs.
#
# Deliberately minimal: Ubuntu 26.04 LTS plus only what the panel itself
# needs from a guest — an SSH server (key-only, port 2222), curl for
# downloading things inside the guest, and iproute2 / ping / procps so
# `ip`, `ping`, `ps` and `top` work. Nothing else is preinstalled.
#
# This used to also install Node.js, npm, Python 3 (+pip/venv/pipx), git and
# dnsutils. On the phone that build ran past ten minutes and the console's
# create request timed out (HTTP 503) long before the image existed, so no
# server ever appeared. A guest belongs to its user: they install what they
# need inside it (`apt-get install -y python3` and so on) from the web
# terminal, which is always there. The small Alpine image
# (docker/guest-alpine/) is the fastest option; this one is the familiar
# Ubuntu base.
#
# The entrypoint starts sshd and then runs the command the panel passes
# (sleep infinity), so the container stays up for the web terminal and,
# where the network allows it, SSH.
#
# No USER directive on purpose: inside the guest you are root (the
# Docker default). That root is contained — the panel runs guests
# with all capabilities dropped, no-new-privileges and hard CPU /
# memory / PID limits, so it never reaches the phone itself.
#
# Build it on the phone once (and after changing this file):
#   docker build -t neoos-guest:latest docker/guest
# The panel also builds it on demand if it is missing (first create
# then takes as long as the build does).
FROM ubuntu:26.04

ENV DEBIAN_FRONTEND=noninteractive

# One small layer: base network tools + the SSH server. The SSH server is
# key-only on an unprivileged port: password login stays off, and 2222 keeps
# sshd working under the panel's drop-all-capabilities rule (binding a low
# port would need CAP_NET_BIND_SERVICE). Keys can be dropped into
# ~/.ssh/authorized_keys through the web terminal.
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends \
        curl \
        ca-certificates \
        iproute2 \
        iputils-ping \
        procps \
        openssh-server \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /var/run/sshd /etc/ssh/sshd_config.d \
    && printf '%s\n' \
        'Port 2222' \
        'PasswordAuthentication no' \
        'PermitRootLogin no' \
        'PubkeyAuthentication yes' \
        > /etc/ssh/sshd_config.d/neoos-guest.conf \
    && (id ubuntu >/dev/null 2>&1 || useradd --create-home --shell /bin/bash ubuntu) \
    && printf '%s\n' \
        'NeoOS 게스트 서버예요. 이 서버 안에서는 루트(root) 권한으로 실행됩니다.' \
        '필요한 프로그램은 직접 설치하면 돼요: apt-get update && apt-get install -y <패키지>' \
        > /etc/motd

COPY entrypoint.sh /usr/local/bin/neoos-entrypoint.sh
RUN chmod +x /usr/local/bin/neoos-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/neoos-entrypoint.sh"]
CMD ["sleep", "infinity"]
