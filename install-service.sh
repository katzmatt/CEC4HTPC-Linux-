#!/usr/bin/env bash
# Installs cec4htpc.py as a systemd --user service that starts with your
# graphical session (login), mirroring the Windows version's "Task
# Scheduler task at logon".
#
# Deliberately NOT PartOf=graphical-session.target: that would propagate
# every stop/restart of the target to this service too, and on at least
# KDE Plasma/Wayland, graphical-session.target itself gets briefly stopped
# and restarted around suspend/resume (and possibly shutdown) — which was
# killing this service mid-resume-sequence and delaying recovery by over a
# minute, and likely swallowing shutdown's standby command entirely.
# After= is enough for correct startup ordering.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
mkdir -p "$UNIT_DIR"

cat > "$UNIT_DIR/cec4htpc.service" <<EOF
[Unit]
Description=CEC4HTPC - HDMI-CEC automation for the HTPC
After=graphical-session.target

[Service]
Type=simple
WorkingDirectory=$HERE
ExecStart=/usr/bin/python3 $HERE/cec4htpc.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
EOF

echo "==> Wrote $UNIT_DIR/cec4htpc.service"

systemctl --user daemon-reload
systemctl --user enable --now cec4htpc.service

echo
echo "==> cec4htpc is installed and running as a systemd --user service."
echo "Status:  systemctl --user status cec4htpc.service"
echo "Logs:    journalctl --user -u cec4htpc.service -f"
echo "         (or the app's own rotating log, usually ~/.local/state/cec4htpc/cec4htpc.log)"
echo "Config:  ~/.config/cec4htpc/config.json"
echo
echo "To remove it later, run ./uninstall-service.sh"
