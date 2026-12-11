# NeoOS Debian guest image — the familiar Debian base, kept minimal.
#
# debian:trixie-slim (Debian 13, the current stable) plus only what the
# panel needs from a guest: an SSH server (key-only, port 2222), bash,
# curl, ca-certificates and iproute2 / iputils-ping / procps so `ip`,
# `ping`, `ps` and `top` work. Nothing else is preinstalled.
#
# Debian used to share the Ubuntu image (see OS_IMAGES in
# podroid_vps_server.py); it now has its own slim base, so each OS builds
# (and fails) on its own and the console's three choices are really three
# images. Like the Ubuntu image, Python 3, git, Node.js and the like are
# deliberately absent: a guest is the user's own machine, and they install
# what they need (`apt-get update && apt-get install -y <패키지>`) from the
# web terminal.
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
#   docker build -t neoos-guest-debian:latest docker/guest-debian
# The panel also builds it on demand if it is missing (first create
# then takes as long as the build does).
FROM debian:trixie-slim

ENV DEBIAN_FRONTEND=noninteractive

# One small layer: base network tools + the SSH server. The SSH server is
# key-only on an unprivileged port: password login stays off, and 2222 keeps
# sshd working under the panel's drop-all-capabilities rule (binding a low
# port would need CAP_NET_BIND_SERVICE). Keys can be dropped into
# ~/.ssh/authorized_keys through the web terminal.
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends \
        bash \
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
    && (grep -q 'sshd_config.d' /etc/ssh/sshd_config \
        || printf '%s\n' 'Include /etc/ssh/sshd_config.d/*.conf' >> /etc/ssh/sshd_config) \
    && (id ubuntu >/dev/null 2>&1 || useradd --create-home --shell /bin/bash ubuntu) \
    && printf '%s\n' \
        'NeoOS 게스트 서버예요 (Debian 13). 이 서버 안에서는 루트(root) 권한으로 실행됩니다.' \
        '필요한 프로그램은 직접 설치하면 돼요: apt-get update && apt-get install -y <패키지>' \
        > /etc/motd

COPY entrypoint.sh /usr/local/bin/neoos-entrypoint.sh
RUN chmod +x /usr/local/bin/neoos-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/neoos-entrypoint.sh"]
CMD ["sleep", "infinity"]
