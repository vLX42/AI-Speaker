#!/bin/bash
# Take the login text and the blinking cursor off the Pi's HDMI picture, so an OLED TV does not get burn-in. The signal
# stays on, because the music goes out over it. player/jarvis-screen.service can bounce a logo round on the black. Log in over SSH, or press Alt+F2 on a keyboard for a text screen.
#     sudo bash black-screen.sh          # undo: sudo bash black-screen.sh undo
set -e
[ "$(id -u)" = 0 ] || { echo "run it with sudo"; exit 1; }
F=/boot/firmware/cmdline.txt
if [ "$1" = undo ]; then
    sed -i 's/console=tty3/console=tty1/; s/ vt.global_cursor_default=0//; s/ logo.nologo//' $F
    systemctl enable --now getty@tty1
    echo "Text is back, fully after the next restart."
    exit
fi
[ -e $F.before-black ] || cp $F $F.before-black
sed -i '1s/console=tty1/console=tty3/' $F                              # start-up messages go to a screen nobody sees
grep -q vt.global_cursor_default $F || sed -i '1s/$/ vt.global_cursor_default=0 logo.nologo/' $F
systemctl disable --now getty@tty1                                     # the login text
TERM=linux setterm --cursor off --clear all > /dev/tty1
echo "The screen is black now, and stays black after a restart."
