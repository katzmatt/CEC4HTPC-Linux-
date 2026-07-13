# CEC4HTPC (Linux)

Headless CEC automation for a Linux HTPC. Runs as a background service (plus an optional manual GUI remote) and automatically controls your TV over HDMI-CEC using the [Pulse-Eight USB-CEC Adapter](https://www.pulse-eight.com/p/104/usb-hdmi-cec-adapter). Linux port of CECRemote / CEC4HTPC (Windows) — works on **Arch Linux** and on **Debian and Debian-based distributions** (Ubuntu, Linux Mint, etc.); `install-deps.sh` auto-detects which one you're on.

Both apps use libCEC's native Python bindings (the `cec` module) directly — no `cec-client` subprocess, no log-scraping — unlike the Windows version, which has to shell out to `cec-client.exe` since the Windows Python bindings only ever supported Python 2.

> [!WARNING]
> Every part of this project _HEAVILY_ used LLMs. This project is by no means perfect, but it works very well in my own testing*

---

## Features

| Feature | Description |
|---|---|
| **Startup** | Powers on the TV and claims your configured HDMI input at service start, retrying to beat aggressive devices (Apple TV, game consoles) that assert `ActiveSource` during their own boot. |
| **Shutdown** | Standbys the TV before shutdown, holding a `systemd-logind` inhibitor lock so it has a few seconds to get the command out. |
| **Sleep / Resume** | Standbys the TV on sleep; reconnects and reclaims the input on resume. |
| **Manual Remote** | Standalone `virtual_remote.py` GUI for power, volume, HDMI input switching, and a bus scan — reuses the tray app's live connection when it's already running. |
| **System Tray** | Power On / Standby / HDMI Input / Reconnect Adapter controls and an **Open CEC Remote** shortcut. Relies on your desktop hosting `org.freedesktop.StatusNotifierItem` icons — see [Requirements](#requirements). |
| **Volume Control** | ⚠️ **Not ported** — see [Not Yet Ported](#not-yet-ported). Use the tray/remote's Vol +/−/Mute buttons instead. |

---

## Screenshots

| CEC Virtual Remote |
|---|
| ![CEC Virtual Remote](screenshot.PNG) |

---

## Requirements

- **Pulse-Eight USB-CEC Adapter** (or another libCEC-compatible device)
- **libcec's Python bindings** and **tk** (for `virtual_remote.py`'s `tkinter` GUI)
- **pystray**, **Pillow**, an **appindicator** library, **dbus**, and **gobject** bindings (for `cec4htpc.py`'s tray icon and systemd-logind integration)
- Your user account in the adapter's serial-access group, so it can open `/dev/ttyACM*` without root

Exact package and group names differ by distro:

| | Arch Linux | Debian / Ubuntu / Mint |
|---|---|---|
| Package manager | `pacman` | `apt` |
| libcec bindings + tk | `libcec`, `tk` | `python3-cec`, `python3-tk` |
| Tray deps | `python-pystray`, `python-pillow`, `libayatana-appindicator`, `python-dbus`, `python-gobject` | `python3-pystray`, `python3-pil`, `gir1.2-ayatanaappindicator3-0.1`, `python3-dbus`, `python3-gi` |
| Serial group | `uucp` | `dialout` |

On Debian/Ubuntu, `python3-cec` (libcec's Python bindings) ships in Debian bullseye/bookworm/sid and Ubuntu jammy and newer. If you're on an older release where it isn't packaged (on either distro), you'll need to build libcec from source with `--enable-python`; see the [libcec repo](https://github.com/Pulse-Eight/libcec).

Tray icon note: KDE Plasma and most DEs host status notifier icons natively; **GNOME needs the "AppIndicator and KStatusNotifierItem Support" Shell extension** or the icon won't appear (the service still runs correctly either way — you just lose the menu).

---

## Installation

### 1. Install dependencies

```sh
./install-deps.sh
```

It detects your distro (`pacman` vs `apt-get`), installs the packages from the [Requirements](#requirements) table, adds you to the right serial group if needed (log out/back in — a full session restart, not just a new terminal — for that to take effect), and verifies each Python import works.

### 2. Configure your HDMI input

Copy `config.example.json` for reference, then edit `~/.config/cec4htpc/config.json` (created there with defaults on first run) and set `hdmi_input` to the physical address of the HDMI port your PC is connected to:

| Value | Port |
|---|---|
| `"1000"` | HDMI 1 |
| `"2000"` | HDMI 2 |
| `"3000"` | HDMI 3 |
| `"4000"` | HDMI 4 |

If the adapter itself is misreporting its own physical address (e.g. it's behind a switch/splitter), also set `adapter_hdmi_port` to the port it's actually plugged into (`0` = let libCEC auto-detect via EDID).

### 3. Register the systemd service

```sh
./install-service.sh     # installs + starts it now
./uninstall-service.sh   # stops + removes it later
```

This installs `cec4htpc.py` as a `systemd --user` service (`cec4htpc.service`) that starts at login.

### 4. Test it

```sh
python3 virtual_remote.py
```

The status indicator in the top-left turns green when the adapter connection is ready. Use **Reconnect** if the adapter is unplugged and reconnected.

---

## Manual Remote Controls

| Section | Button | Action |
|---|---|---|
| Power | **Power On** | Broadcasts `ActiveSource` — wakes the TV and announces the adapter's presence |
| Power | **Standby** | Sends `standby` to the TV |
| Volume | **Vol +** / **Vol −** | Sends volume up / down to the audio system |
| Volume | **Mute** | Toggles mute on the audio system |
| HDMI Input | Dropdown | Select the target HDMI port by physical address |
| HDMI Input | **Switch to this input** | Switches the TV to the selected HDMI port |
| | **Scan Devices** | Scans the CEC bus and logs the devices found, with vendor/OSD name/physical address |

Select the target port from the **HDMI Input** dropdown (physical addresses map as HDMI N → `N.0.0.0`), then press **Switch to this input**. This transmits a raw `ActiveSource` CEC frame (`1F:82:HH:LL`) directly through libCEC, without changing the adapter's own registered physical address — see [Known Issues](#known-issues) for why.

---

## Configuration

**Edit `~/.config/cec4htpc/config.json`** — that's the file the app actually reads. This repo's `config.example.json` is just a reference for the available keys; editing it, or re-running `install-service.sh`/`uninstall-service.sh`, has no effect on the live config. After changing it, restart the service (`systemctl --user restart cec4htpc.service`) or use the tray's controls where available (currently just HDMI input) — the running process only reads the file once, at startup.

```json
{
  "hdmi_input": "3000",
  "adapter_hdmi_port": 3,
  "startup_delay_seconds": 2,
  "startup_retry_count": 2,
  "startup_retry_interval_seconds": 3,
  "resume_retry_count": 4,
  "resume_retry_interval_seconds": 3,
  "power_on_at_startup": true,
  "standby_on_shutdown": true,
  "standby_on_sleep": true,
  "wake_on_resume": true,
  "allow_tv_to_wake_pc": false
}
```

| Key | Default | Description |
|---|---|---|
| `hdmi_input` | `"2000"` | Physical address to claim: HDMI N → `N000` |
| `adapter_hdmi_port` | `0` | Override which physical HDMI port the adapter itself is on (1-4); `0` = let libCEC auto-detect via EDID. Set this if the adapter sits behind a switch/splitter that breaks auto-detection |
| `startup_delay_seconds` | `2` | Wait after launch before doing anything. Just a small safety margin — the systemd unit's `After=graphical-session.target` already ensures the session is up before we start |
| `startup_retry_count` / `startup_retry_interval_seconds` | `2` / `3` | How many times, how far apart, to reassert the HDMI input on a **cold boot**. Each retry does a full wake (`tv_on`) + claim (`switch_input`). Raise if another CEC device on the bus might also boot and grab the input around the same time |
| `resume_retry_count` / `resume_retry_interval_seconds` | `4` / `3` | Same, but for reasserting the HDMI input after waking from **sleep**. Kept separate and higher by default since resume can need a little more margin than a cold boot |
| `power_on_at_startup` | `true` | Power on + switch input when the service starts |
| `standby_on_shutdown` / `standby_on_sleep` | `true` | Standby the TV on those events |
| `wake_on_resume` | `true` | Reconnect + reassert HDMI input on resume |
| `allow_tv_to_wake_pc` | `false` | If false, disconnect from the adapter before sleep so it's idle on the bus (less likely to send a USB remote-wakeup when the TV powers on by hand). If true, leave it connected. This is the software-layer half of the setting — the hardware-layer control is the adapter's `/sys/bus/usb/devices/.../power/wakeup` attribute |

Changes to `config.json` take effect the next time `cec4htpc.service` is restarted. HDMI input can also be switched live from the tray menu.

---

## Known Issues

- **Only one connection to the adapter at a time.** libCEC takes an exclusive `flock()` on the adapter's serial port — see [details below](#only-one-connection-to-the-adapter-at-a-time).
- **Other CEC devices may briefly steal the input** if they assert `ActiveSource` right after a switch command — see [Beating Aggressive Devices](#beating-aggressive-devices-apple-tv).
- **`SetPhysicalAddress` / `pa` causes input bounce on LG SIMPLINK.** Both apps avoid this by sending a raw `1F:82:HH:LL` frame instead of reconfiguring the adapter's address.
- **Adapter shows as a recording device in the TV's input list.** libCEC registers it at logical address `1.0.0.0` regardless of which HDMI port it's physically plugged into. Cosmetic only, doesn't affect function.

### Only one connection to the adapter at a time

If `virtual_remote.py`, a second `cec4htpc.py`, or a leftover process from an earlier `sudo` run is still holding the adapter's serial port open, every other connection attempt fails — commonly surfacing as `"Couldn't lock the serial port"` in the log. If a connection won't open and you're sure the adapter is plugged in, check for a stray process (`ps aux | grep -E "virtual_remote|cec4htpc"`) still holding it and close it first. `cec4htpc.py`'s single-instance lock (`$XDG_RUNTIME_DIR/cec4htpc.lock`) prevents a second copy of *itself* from launching, but can't stop a separately-launched `virtual_remote.py` from racing it — use the tray's **Open CEC Remote** instead of running `virtual_remote.py` standalone while the service is up.

---

## Beating Aggressive Devices (Apple TV)

When the PC boots or resumes, an Apple TV (or similar device) on the same CEC bus may also wake and broadcast `ActiveSource`, stealing the TV's active input. `cec4htpc.py` counters this by repeatedly re-asserting its input after startup/resume, using the `startup_retry_count`/`startup_retry_interval_seconds` (cold boot) and `resume_retry_count`/`resume_retry_interval_seconds` (resume) keys in [Configuration](#configuration). If a competing device is still winning, raise the retry count or increase the interval; for a one-off manual switch, just press **Switch to this input** again once the competing device has finished its startup sequence.

---

## Not Yet Ported

Windows CEC4HTPC also intercepts volume-up/down/mute keys system-wide via `RegisterHotKey` and pins Windows' master volume at 100%, rerouting presses to the TV/soundbar over CEC. There's no cross-desktop equivalent on Linux — the closest is reading raw keyboard events via `evdev`, which means opening the keyboard device and seeing every keystroke, plus adding your user to the `input` group. Deliberately left out of this pass; use the tray/remote controls for volume in the meantime.

---

## File Overview

```
CEC4HTPC-Linux/
├── cec4htpc.py            # Main app — tray icon and orchestration
├── cec_controller.py      # Thread-safe CEC wrapper (native libCEC Python bindings)
├── power_monitor.py       # systemd-logind D-Bus listener for sleep/resume/shutdown events
├── virtual_remote.py      # Standalone CEC Virtual Remote (Tkinter GUI); shares the tray app's connection
├── logging_setup.py       # Rotating file logger shared by all modules
├── config.example.json    # Reference for available config keys (not read directly)
├── install-deps.sh        # Detects distro, installs packages, fixes serial group membership
├── install-service.sh     # Registers cec4htpc.py as a systemd --user service
└── uninstall-service.sh   # Removes the systemd --user service
```

---

## Logging & Troubleshooting

Logs go to `~/.local/state/cec4htpc/cec4htpc.log` (rotated at 2 MB, 3 backups), and to `journalctl --user -u cec4htpc.service` when running as a service. They record connect/disconnect/reconnect attempts, every CEC command sent, and every sleep/resume/shutdown event `systemd-logind` sends — useful for diagnosing adapter/resume issues after the fact.

Only one `cec4htpc.py` instance can run at a time — a second launch logs a warning and exits immediately rather than fighting the first instance over the adapter.

---

## Dependencies

| Package | Purpose |
|---|---|
| `cec` (libcec Python bindings) | Native CEC bus access |
| `tkinter` | `virtual_remote.py` GUI |
| `pystray` | System tray icon and menu |
| `Pillow` | Tray icon image generation |
| `dbus` | `systemd-logind` sleep/resume/shutdown signals |
| `gi` (PyGObject) | AppIndicator tray backend |

---

## Related

- `virtual_remote.py` — Standalone CEC Virtual Remote; launched from the tray menu and shares the existing CEC connection, or run directly (`python3 virtual_remote.py`).
- [libcec / Pulse-Eight](https://github.com/Pulse-Eight/libcec) — underlying CEC library.
- CEC4HTPC (Windows) — the original this was ported from.

---

## Roadmap

- **Login-screen support** (backburner): running before any user logs in would need a system-level service (not a systemd `--user` unit tied to a graphical session) and a way to reach the display manager's greeter session — bigger scope than the per-user automation above, revisit later.
- Volume-key interception via `evdev`, if wanted (see [Not Yet Ported](#not-yet-ported)).

## LLM Use*

Everything here was written in some form by Claude, I have a light backround in coding, so I have done my best to structure this to be as simple and clean as possible. 
The primary purpose of this project is to make use of the fantastic adapter by PulseEight and do my best to make a tool to control my TV from my computer.
If someone wants to help improve this project or make a organic home grown replacement, I would be overjoyed. 
Thanks for reading!
