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
# The installs are split into one layer per tool group, heaviest last,
# on purpose: this image is built on the phone, where a build can be
# interrupted (app closed, phone asleep, network drop). With a single
# giant layer, an interruption near the end loses the whole build and
# the next attempt starts from zero — which is exactly how the first
# builds here kept "never finishing". Finished layers stay cached, so
# a resumed build only retries the group that was interrupted.
#
# Build it on the phone once (and after changing this file):
#   docker build -t neoos-guest:latest docker/guest
# The panel also builds it on demand if it is missing (first create
# then takes as long as the build does).
FROM ubuntu:26.04

ENV DEBIAN_FRONTEND=noninteractive

# 1) Base network tools.
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends \
        curl \
        ca-certificates \
        iproute2 \
        iputils-ping \
        dnsutils \
        procps \
    && rm -rf /var/lib/apt/lists/* \
    && printf '%s\n' \
        'NeoOS 게스트 서버예요. 이 서버 안에서는 루트(root) 권한으로 실행됩니다.' \
        > /etc/motd

# 2) SSH server. Key-only on an unprivileged port: password login stays
# off, and 2222 keeps sshd working under the panel's drop-all-
# capabilities rule (binding a low port would need CAP_NET_BIND_SERVICE).
# Keys can be dropped into ~/.ssh/authorized_keys through the web
# terminal.
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends \
        openssh-server \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /var/run/sshd /etc/ssh/sshd_config.d \
    && printf '%s\n' \
        'Port 2222' \
        'PasswordAuthentication no' \
        'PermitRootLogin no' \
        'PubkeyAuthentication yes' \
        > /etc/ssh/sshd_config.d/neoos-guest.conf \
    && (id ubuntu >/dev/null 2>&1 || useradd --create-home --shell /bin/bash ubuntu)

# 3) git + Python.
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends \
        git \
        python3 \
        python3-pip \
        python3-venv \
        pipx \
    && rm -rf /var/lib/apt/lists/*

# 4) Node.js + npm — the heaviest group, so it goes last: if this layer
# is interrupted, layers 1-3 are already cached and only Node retries.
RUN apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends \
        nodejs \
        npm \
    && rm -rf /var/lib/apt/lists/*

COPY entrypoint.sh /usr/local/bin/neoos-entrypoint.sh
RUN chmod +x /usr/local/bin/neoos-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/neoos-entrypoint.sh"]
CMD ["sleep", "infinity"]
