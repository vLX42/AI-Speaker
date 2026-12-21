#!/bin/bash
# Run once on the Jarvis Pi, with sudo:   sudo bash ~/jarvis/disable-radios.sh
#
# Wi-Fi and Bluetooth are already soft-blocked (radios off). This goes one step further, the same way
# Stuen Deluxe was set up: the firmware never starts the two radios, so no driver loads for them,
# and the Bluetooth services are switched off. The Pi stays on the network cable. Then it reboots.
# Undo: remove the two dtoverlay=disable-... lines from /boot/firmware/config.txt and reboot.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run it with sudo"; exit 1; }
CFG=/boot/firmware/config.txt
ip -br addr show eth0 | grep -q "UP.*[0-9]\." || { echo "eth0 has no address: not turning Wi-Fi off, the Pi would be unreachable"; exit 1; }

[ -e $CFG.bak-radios ] || cp $CFG $CFG.bak-radios
if ! grep -q '^dtoverlay=disable-wifi' $CFG; then
    printf '\n[all]\n# Jarvis: wired only, no radios\ndtoverlay=disable-wifi\ndtoverlay=disable-bt\n' >> $CFG
fi
systemctl disable --now bluetooth.service hciuart.service 2>/dev/null || true

echo "Wi-Fi and Bluetooth are off from the next boot (backup: $CFG.bak-radios). Rebooting in 5 s."
sleep 5
reboot
