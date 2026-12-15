#!/bin/sh
# Run inside Alpine LXC guest: install sshd, key-only.
set -e
apk add --no-cache openssh
ssh-keygen -A
mkdir -p /root/.ssh && chmod 700 /root/.ssh
# Put the guest public key in /root/.ssh/authorized_keys before starting.
sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config
rc-update add sshd default || true
rc-service sshd start || /usr/sbin/sshd
ip -4 addr show scope global
