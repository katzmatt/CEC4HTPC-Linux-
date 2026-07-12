#!/usr/bin/env bash
# Stops and removes the cec4htpc systemd --user service installed by
# install-service.sh. Does not touch config.json or the CEC adapter itself.
set -euo pipefail

UNIT_PATH="$HOME/.config/systemd/user/cec4htpc.service"

if systemctl --user is-active --quiet cec4htpc.service 2>/dev/null; then
    systemctl --user disable --now cec4htpc.service
    echo "Stopped and disabled cec4htpc.service."
else
    systemctl --user disable cec4htpc.service 2>/dev/null || true
    echo "cec4htpc.service was not running."
fi

if [ -f "$UNIT_PATH" ]; then
    rm "$UNIT_PATH"
    systemctl --user daemon-reload
    echo "Removed $UNIT_PATH."
else
    echo "Unit file not found at $UNIT_PATH — nothing to remove."
fi
