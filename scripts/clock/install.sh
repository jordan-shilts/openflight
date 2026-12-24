#!/bin/sh
# Install the clock wrapper and its sudoers rule on the Pi (run as the kiosk's user, from this folder).
# Not run by anything automatically. Undo: sudo rm /usr/local/sbin/openflight-set-clock /etc/sudoers.d/010-openflight-clock
set -eu
cd "$(dirname "$0")"
user=${OPENFLIGHT_USER:-$(id -un)}
rule=$(mktemp)
trap 'rm -f "$rule"' EXIT
sed "s/OPENFLIGHT_USER/$user/" 010-openflight-clock > "$rule"
sudo visudo -cf "$rule"
sudo install -o root -g root -m 0755 openflight-set-clock /usr/local/sbin/openflight-set-clock
sudo install -o root -g root -m 0440 "$rule" /etc/sudoers.d/010-openflight-clock
sudo visudo -c
sudo -n -l /usr/local/sbin/openflight-set-clock
echo "installed for $user; restart openflight.service to start the clock guard"
