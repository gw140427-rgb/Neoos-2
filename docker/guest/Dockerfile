# NeoOS guest image — what every guest container on the phone runs.
#
# Ubuntu 26.04 LTS plus what a fresh little server is expected to have:
# an SSH server (key-only, port 2222), curl, iproute2, ping and DNS
# tools — and a dev base (Node.js, Python 3, git) so today's CLI agent
# tools can be installed inside the guest right away, instead of the
# panel pre-installing any specific one. The entrypoint starts sshd
# and then runs the command the panel passes (sleep infinity), so the
# container stays up for the web terminal and, where the network
# allows it, SSH.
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

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        openssh-server \
        curl \
        ca-certificates \
        iproute2 \
        iputils-ping \
        dnsutils \
        procps \
        git \
        nodejs \
        npm \
        python3 \
        python3-pip \
        python3-venv \
        pipx \
    && rm -rf /var/lib/apt/lists/* \
    && printf '%s\n' \
        'NeoOS 게스트 서버예요. 이 서버 안에서는 루트(root) 권한으로 실행됩니다.' \
        > /etc/motd

# Key-only SSH on an unprivileged port: password login stays off, and
# 2222 keeps sshd working under the panel's drop-all-capabilities rule
# (binding a low port would need CAP_NET_BIND_SERVICE). Keys can be
# dropped into ~/.ssh/authorized_keys through the web terminal.
RUN mkdir -p /var/run/sshd /etc/ssh/sshd_config.d \
    && printf '%s\n' \
        'Port 2222' \
        'PasswordAuthentication no' \
        'PermitRootLogin no' \
        'PubkeyAuthentication yes' \
        > /etc/ssh/sshd_config.d/neoos-guest.conf \
    && (id ubuntu >/dev/null 2>&1 || useradd --create-home --shell /bin/bash ubuntu)

COPY entrypoint.sh /usr/local/bin/neoos-entrypoint.sh
RUN chmod +x /usr/local/bin/neoos-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/neoos-entrypoint.sh"]
CMD ["sleep", "infinity"]
