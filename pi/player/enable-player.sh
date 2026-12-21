#!/bin/bash
# Run once on the Jarvis Pi, with sudo:   sudo bash ~/jarvis/player/enable-player.sh
#
# 1. HDMI sound through the firmware driver instead of KMS (the KMS one gave gaps on the Pioneer),
#    with sound sent even when the receiver reports no screen, and CEC left alone so the TV is not woken.
# 2. Lets user pi's own services run from boot without anyone logged in (linger), and switches on
#    the three services in ~/.config/systemd/user: Spotify player, volume bridge, Jarvis.
# 3. Reboots.
# Undo: copy /boot/firmware/config.txt.bak-player back, `loginctl disable-linger pi`, reboot.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run it with sudo"; exit 1; }
U=pi; H=/home/$U; CFG=/boot/firmware/config.txt

[ -e $CFG.bak-player ] || cp $CFG $CFG.bak-player
sed -i 's/^dtoverlay=vc4-kms-v3d.*/#dtoverlay=vc4-kms-v3d  # Jarvis: firmware HDMI audio instead of KMS/' $CFG
if ! grep -q '^hdmi_force_edid_audio=1' $CFG; then
    cat >> $CFG <<'CFGEOF'

[all]
# Jarvis: HDMI audio to the receiver even when nothing reports a screen, never wake the TV over CEC
hdmi_ignore_cec_init=1
hdmi_force_hotplug=1
hdmi_drive=2
hdmi_force_edid_audio=1
hdmi_blanking=1
CFGEOF
fi

W=$H/.config/systemd/user/default.target.wants
runuser -u $U -- mkdir -p $W
for s in jarvis-player jarvis-volume jarvis; do
    [ -f $H/.config/systemd/user/$s.service ] || { echo "missing $s.service"; exit 1; }
    runuser -u $U -- ln -sf ../$s.service $W/$s.service
done
loginctl enable-linger $U

echo "config.txt changed (backup: $CFG.bak-player), services switched on, linger on. Rebooting in 5 s."
sleep 5
reboot
