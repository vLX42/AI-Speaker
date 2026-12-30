#!/bin/bash
# Run the Pi's processor slower, so it stays cooler in the closed case:  sudo bash ~/jarvis/cool-cpu.sh [MHz]
# Not below 1400 for Jarvis: at 1000 he was clearly harder to talk to. Slower works at once, faster needs a restart. Back to normal:  sudo bash ~/jarvis/cool-cpu.sh 1500
set -e
MHZ=${1:-1400}
CONFIG=/boot/firmware/config.txt
[ "$(id -u)" = 0 ] || { echo "Run it with sudo."; exit 1; }
[[ "$MHZ" =~ ^[0-9]+$ ]] && [ "$MHZ" -ge 600 ] && [ "$MHZ" -le 1500 ] || { echo "Give a speed from 600 to 1500."; exit 1; }

cp -n "$CONFIG" "$CONFIG.before-cool-cpu"
sed -i '/^# Jarvis: cooler$/,/^arm_freq=/d' "$CONFIG"
[ "$MHZ" = 1500 ] || printf '# Jarvis: cooler\n[all]\narm_freq=%s\n' "$MHZ" >> "$CONFIG"
MAX=$(cat /sys/devices/system/cpu/cpufreq/policy0/cpuinfo_max_freq)
[ "$MAX" -ge "${MHZ}000" ] || { echo "Saved. $MHZ MHz works after a restart:  sudo reboot"; exit 0; }
for f in /sys/devices/system/cpu/cpufreq/policy*/scaling_max_freq; do echo "${MHZ}000" > "$f"; done
echo "The processor now runs at $(($(cat /sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq) / 1000)) MHz at most. It is at $(vcgencmd measure_temp | tr -d "temp='C") C, give it 20 minutes."
