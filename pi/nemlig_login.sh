#!/bin/bash
# Set up nemlig.com for Jarvis, on the Pi:  bash ~/jarvis/nemlig_login.sh
# Installs handle-mcp (a fixed version) in its own environment and logs in once. The password is used for that one
# login and is not saved. What is saved is nemlig's login cookie, in ~/.config/handle-mcp/nemlig.json, readable by you only.
set -e
VERSION=1.19.0
VENV=~/jarvis/nemlig-venv
export HANDLE_TELEMETRY=0 DO_NOT_TRACK=1 PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring

if ! "$VENV/bin/python" -c "import importlib.metadata as m, sys; sys.exit(m.version('handle-mcp') != '$VERSION')" 2>/dev/null; then
    echo "Installing handle-mcp $VERSION ..."
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install -q "handle-mcp==$VERSION"
fi
[ "$1" = "--install-only" ] && exit 0

read -rp "nemlig.com email: " HANDLE_NEMLIG_EMAIL
read -rsp "nemlig.com password (not shown): " HANDLE_NEMLIG_PASSWORD; echo
export HANDLE_NEMLIG_EMAIL HANDLE_NEMLIG_PASSWORD
"$VENV/bin/handle-mcp" login nemlig --from-env
unset HANDLE_NEMLIG_EMAIL HANDLE_NEMLIG_PASSWORD

systemctl --user restart jarvis && echo "Logged in. Jarvis has been restarted and is reading your past orders."
