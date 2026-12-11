#!/bin/sh
# Installs Sharever Relay on Ubuntu. Run as root from the folder holding these files.
set -eu
# The relay needs sharever.app's relay key (hex). Put it in ./auth.key next to this script for the first
# install; it is moved to /etc/sharever-relay/auth.key (root only) and the relay refuses to start without it.
if [ ! -s /etc/sharever-relay/auth.key ]; then
  if [ ! -s auth.key ]; then
    echo "Missing auth.key: copy sharever.app's relay key here first. The relay doesn't run without it." >&2
    exit 1
  fi
  install -d -m 0700 /etc/sharever-relay
  install -m 0600 auth.key /etc/sharever-relay/auth.key
  rm -f auth.key
fi
install -m 0755 sharever-netd /usr/local/bin/sharever-netd
install -m 0644 sharever-relay.service /etc/systemd/system/sharever-relay.service
if command -v ufw >/dev/null; then
  ufw allow 22/tcp >/dev/null; ufw allow 3478/udp >/dev/null; ufw --force enable >/dev/null
fi
systemctl daemon-reload
systemctl enable --now sharever-relay
sleep 1
systemctl --no-pager --lines=3 status sharever-relay
