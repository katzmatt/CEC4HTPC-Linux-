#!/usr/bin/env bash
# Installs the system packages CECRemote / CEC4HTPC need, on either Arch
# Linux (pacman) or Debian and Debian-based distributions (Ubuntu, Mint,
# etc. — apt). Auto-detects which one you're on:
#   - libcec's Python bindings   the "cec" module
#   - tk                         Tcl/Tk libs needed for Python's tkinter GUI
#                                (virtual_remote.py)
#   - pystray                    tray icon (cec4htpc.py)
#   - Pillow                     draws the tray icon
#   - the appindicator lib       lets pystray's tray icon register with the
#                                desktop (KDE Plasma and most DEs host these
#                                natively; GNOME needs the "AppIndicator and
#                                KStatusNotifierItem Support" Shell extension)
#   - dbus, gobject bindings     talk to systemd-logind for sleep/resume/
#                                shutdown events (power_monitor.py)
# Also makes sure the current user can access the CEC adapter's serial
# device without root (each distro's udev rules grant that to a group —
# "uucp" on Arch, "dialout" on Debian/Ubuntu).
set -euo pipefail

# The user to grant device access to. If this script is invoked as
# `sudo bash install-deps.sh` (whole-script sudo) rather than the intended
# `./install-deps.sh` (per-command sudo), $USER resolves to "root" inside
# it — silently adding root, not the real login user, to the serial group.
# $SUDO_USER is set by sudo to the invoking user in both cases, so prefer it.
TARGET_USER="${SUDO_USER:-$USER}"

if command -v pacman >/dev/null 2>&1; then
    DISTRO=arch
    SERIAL_GROUP=uucp
elif command -v apt-get >/dev/null 2>&1; then
    DISTRO=debian
    SERIAL_GROUP=dialout
else
    echo "ERROR: no pacman or apt-get found — this script supports Arch" >&2
    echo "Linux and Debian-based distributions only." >&2
    exit 1
fi

echo "==> Detected distro family: $DISTRO"
echo

echo "==> Installing packages..."
if [ "$DISTRO" = arch ]; then
    sudo pacman -S --needed libcec tk python-pystray python-pillow \
        libayatana-appindicator python-dbus python-gobject
else
    sudo apt update
    sudo apt install -y python3-cec python3-tk python3-pystray python3-pil \
        gir1.2-ayatanaappindicator3-0.1 python3-dbus python3-gi
fi

echo
echo "==> Checking libcec's Python bindings..."
if python3 -c "import cec" 2>/dev/null; then
    echo "OK: 'import cec' works."
elif [ "$DISTRO" = arch ]; then
    echo "WARNING: 'import cec' failed. The libcec package optionally builds"
    echo "the Python bindings only if python was present when it was built;"
    echo "on the official Arch repos this is prebuilt, so try:"
    echo "  sudo pacman -S --needed libcec tk"
    echo "again, and confirm with: python3 -c 'import cec'"
else
    echo "WARNING: 'import cec' failed even after installing python3-cec."
    echo "python3-cec isn't available on every Debian/Ubuntu release (it needs"
    echo "bullseye/bookworm/sid or Ubuntu jammy+); on older releases you may"
    echo "need to build libcec from source with --enable-python. See:"
    echo "  https://github.com/Pulse-Eight/libcec"
fi

echo
echo "==> Checking serial access group membership ($SERIAL_GROUP)..."
if id -nG "$TARGET_USER" | grep -qw "$SERIAL_GROUP"; then
    echo "OK: $TARGET_USER is already in the '$SERIAL_GROUP' group."
else
    echo "Adding $TARGET_USER to the '$SERIAL_GROUP' group (required to access"
    echo "the CEC adapter's /dev/ttyACM* device without root)..."
    sudo usermod -aG "$SERIAL_GROUP" "$TARGET_USER"
    echo "Done. Log out and back in for the new group membership to take effect."
fi

echo
echo "==> Checking cec4htpc.py's Python dependencies..."
for mod in pystray PIL dbus gi.repository.GLib; do
    if python3 -c "import $mod" 2>/dev/null; then
        echo "OK: 'import $mod' works."
    else
        echo "WARNING: 'import $mod' failed — cec4htpc.py's tray automation may not run."
    fi
done

echo
echo "==> Dependency check complete."
