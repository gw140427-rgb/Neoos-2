#!/bin/sh
# NeoOS guest entrypoint: bring sshd up, then become the panel's command.
set -e

# Host keys are per-container: generate them on first start instead of
# shipping shared ones inside the image.
if [ ! -f /etc/ssh/ssh_host_ed25519_key ]; then
    ssh-keygen -A >/dev/null 2>&1 || true
fi
mkdir -p /var/run/sshd

# sshd is best-effort. The panel drops every capability, and if sshd
# cannot run under those rules the container — and with it the web
# terminal, the always-available way in — must still come up.
if [ -x /usr/sbin/sshd ]; then
    /usr/sbin/sshd || true
fi

exec "$@"
