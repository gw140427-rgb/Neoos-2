# NeoOS Alpine guest image — the ultra-light guest for a phone.
#
# alpine:3.25 (current stable, supported until 2028) plus only what the panel
# needs from a guest: an SSH server (key-only, port 2222), bash, curl,
# ca-certificates and iproute2. The whole image is a few MB and builds in
# seconds on Podroid, where the Ubuntu image's `apt-get update` + install
# was slow enough to time out the console.
#
# `ps` / `top` / `free` / `ping` come from BusyBox, which is already in the
# base image — Alpine 3.25 has no `procps` package at all (checked against
# the main and community indexes), so installing it would fail the build.
#
# Python 3, git, Node.js and the like are deliberately absent: a guest is the
# user's own machine, and they install what they need (`apk add python3`)
# from the web terminal.
#
# `sleep infinity` (the command the panel passes) works here: Alpine 3.25
# ships BusyBox 1.38, whose sleep understands GNU's "infinity" argument.
#
# No USER directive: inside the guest you are root (the Docker default). The
# panel contains that root with --cap-drop=ALL, no-new-privileges and hard
# CPU / memory / PID limits.
#
# Build it on the phone once (and after changing this file):
#   docker build -t neoos-guest-alpine:latest docker/guest-alpine
# The panel builds it on demand too (see ensure_guest_image_async in
# podroid_vps_server.py).
FROM alpine:3.25

RUN apk add --no-cache \
        openssh-server \
        bash \
        curl \
        ca-certificates \
        iproute2 \
    && mkdir -p /var/run/sshd /etc/ssh/sshd_config.d \
    && printf '%s\n' \
        'Port 2222' \
        'PasswordAuthentication no' \
        'PermitRootLogin no' \
        'PubkeyAuthentication yes' \
        > /etc/ssh/sshd_config.d/neoos-guest.conf \
    && (grep -q 'sshd_config.d' /etc/ssh/sshd_config \
        || printf '%s\n' 'Include /etc/ssh/sshd_config.d/*.conf' >> /etc/ssh/sshd_config) \
    && (id ubuntu >/dev/null 2>&1 || adduser -D -s /bin/bash ubuntu) \
    && printf '%s\n' \
        'NeoOS 게스트 서버예요 (Alpine Linux). 이 서버 안에서는 루트(root) 권한으로 실행됩니다.' \
        '필요한 프로그램은 직접 설치하면 돼요: apk add <패키지>' \
        > /etc/motd

COPY entrypoint.sh /usr/local/bin/neoos-entrypoint.sh
RUN chmod +x /usr/local/bin/neoos-entrypoint.sh

ENTRYPOINT ["/usr/local/bin/neoos-entrypoint.sh"]
CMD ["sleep", "infinity"]
