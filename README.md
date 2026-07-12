# CEC4HTPC-Linux

![CEC Virtual Remote](screenshot.PNG)

Linux port of CECRemote / CEC4HTPC: HDMI-CEC control and automation for an
HTPC over a libCEC-enabled adapter. Works on **Arch Linux** and on
**Debian and Debian-based distributions** (Ubuntu, Linux Mint, etc.) — 
`install-deps.sh` auto-detects which one you're on.

Two apps, sharing one CEC connection:

- **`virtual_remote.py`** — the manual "virtual remote" GUI (ported from
  CECRemote): power, volume, HDMI input switching, bus scan.
- **`cec4htpc.py`** — the background automation service (ported from
  CEC4HTPC): powers the TV on and claims the right HDMI input at startup,
  standbys it on shutdown/sleep, wakes it on resume, with a tray icon for
  manual overrides.

Both use libCEC's native Python bindings (the `cec` module) directly —
no `cec-client` subprocess, no log-scraping — unlike the Windows version,
which had to shell out to `cec-client.exe` since the Windows Python
bindings only ever supported Python 2.

---

## Prerequisites

- **Pulse-Eight USB-CEC Adapter** (or another libCEC-compatible device)
- **libcec's Python bindings** and **tk** (for `virtual_remote.py`'s
  `tkinter` GUI)
- **pystray**, **Pillow**, an **appindicator** library, **dbus**, and
  **gobject** bindings (for `cec4htpc.py`'s tray icon and systemd-logind
  integration)
- Your user account in the adapter's serial-access group, so it can open
  `/dev/ttyACM*` without root

Exact package and group names differ by distro:

| | Arch Linux | Debian / Ubuntu / Mint |
|---|---|---|
| Package manager | `pacman` | `apt` |
| libcec bindings + tk | `libcec`, `tk` | `python3-cec`, `python3-tk` |
| Tray deps | `python-pystray`, `python-pillow`, `libayatana-appindicator`, `python-dbus`, `python-gobject` | `python3-pystray`, `python3-pil`, `gir1.2-ayatanaappindicator3-0.1`, `python3-dbus`, `python3-gi` |
| Serial group | `uucp` | `dialout` |

Install everything with:

```sh
./install-deps.sh
```

It detects your distro (`pacman` vs `apt-get`), installs the right
packages from the table above, adds you to the right serial group if
needed (log out/back in — a full session restart, not just a new
terminal — for that to take effect), and verifies each Python import
works.

On Debian/Ubuntu, `python3-cec` (libcec's Python bindings) ships in Debian
bullseye/bookworm/sid and Ubuntu jammy and newer. If you're on an older
release where it isn't packaged (on either distro), you'll need to build
libcec from source with `--enable-python`; see the
[libcec repo](https://github.com/Pulse-Eight/libcec).

Tray icon note: the tray relies on your desktop hosting
`org.freedesktop.StatusNotifierItem` icons. KDE Plasma and most DEs do
this natively; **GNOME needs the "AppIndicator and KStatusNotifierItem
Support" Shell extension** or the icon won't appear (the service still runs
correctly either way — you just lose the menu).

---

## `virtual_remote.py` — manual remote

```sh
python3 virtual_remote.py
```

The app connects to the adapter on startup. The status indicator in the
top-left turns green when it's ready. Use **Reconnect** if the adapter is
unplugged and reconnected.

### Controls

| Section | Button | Action |
|---|---|---|
| Power | **Power On** | Broadcasts `ActiveSource` — wakes the TV and announces the adapter's presence |
| Power | **Standby** | Sends `standby` to the TV |
| Volume | **Vol +** / **Vol −** | Sends volume up / down to the audio system |
| Volume | **Mute** | Toggles mute on the audio system |
| HDMI Input | Dropdown | Select the target HDMI port by physical address |
| HDMI Input | **Switch to this input** | Switches the TV to the selected HDMI port |
| | **Scan Devices** | Scans the CEC bus and logs the devices found, with vendor/OSD name/physical address |

Select the target port from the **HDMI Input** dropdown (physical addresses
map as HDMI N → `N.0.0.0`), then press **Switch to this input**. This
transmits a raw `ActiveSource` CEC frame (`1F:82:HH:LL`) directly through
libCEC, without changing the adapter's own registered physical address —
see *Known Issues* below for why.

---

## `cec4htpc.py` — background automation

```sh
python3 cec4htpc.py
```

or, to run it automatically at login as a systemd user service:

```sh
./install-service.sh     # installs + starts it now
./uninstall-service.sh   # stops + removes it later
```

On startup it waits `startup_delay_seconds`, connects to the adapter, then
(if `power_on_at_startup`) sends `TV On` + claims `hdmi_input`, retrying
`startup_retry_count` times to beat aggressive devices (Apple TV, game
consoles) that assert `ActiveSource` during their own boot.

It listens for `systemd-logind` sleep/resume/shutdown signals over D-Bus
(the Linux analogue of the Win32 power-broadcast messages the Windows
version hooks) and, per `config.json`:
- standbys the TV before sleep/shutdown (holding a logind inhibitor lock so
  it has a few seconds to get the command out before the machine actually
  suspends/powers off),
- reconnects and reasserts the HDMI input on resume.

The tray icon has manual **Power On / Standby / HDMI Input / Reconnect
Adapter** controls and an **Open CEC Remote** item, which reuses the tray
app's live connection rather than opening a second one — libCEC holds an
exclusive lock on the adapter, so only one connection can exist at a time
(see *Known Issues*).

### Configuration

**Edit `~/.config/cec4htpc/config.json`** — that's the file the app
actually reads (created there with defaults on first run). This repo's
`config.example.json` is just a reference for the available keys; editing
it, or re-running `install-service.sh`/`uninstall-service.sh`, has no
effect on the live config. After changing it, restart the service
(`systemctl --user restart cec4htpc.service`) or use the tray's controls
where available (currently just HDMI input) for the change to take effect —
the running process only reads the file once, at startup.

| Key | Default | Meaning |
|---|---|---|
| `hdmi_input` | `"2000"` | Physical address to claim: HDMI N → `N000` |
| `adapter_hdmi_port` | `0` | Override which physical HDMI port the adapter itself is on (1-4); `0` = let libCEC auto-detect via EDID. Set this if the adapter sits behind a switch/splitter that breaks auto-detection |
| `startup_delay_seconds` | `2` | Wait after launch before doing anything. Just a small safety margin — the systemd unit's `After=graphical-session.target` already ensures the session is up before we start |
| `startup_retry_count` / `startup_retry_interval_seconds` | `2` / `3` | How many times, how far apart, to reassert the HDMI input on a **cold boot**. Each retry does a full wake (`tv_on`) + claim (`switch_input`). Raise if another CEC device on the bus — Apple TV, a game console — might also boot and grab the input around the same time |
| `resume_retry_count` / `resume_retry_interval_seconds` | `4` / `3` | Same, but for reasserting the HDMI input after waking from **sleep**. Kept separate and higher by default since resume can need a little more margin than a cold boot |
| `power_on_at_startup` | `true` | Power on + switch input when the service starts |
| `standby_on_shutdown` / `standby_on_sleep` | `true` | Standby the TV on those events |
| `wake_on_resume` | `true` | Reconnect + reassert HDMI input on resume |
| `allow_tv_to_wake_pc` | `false` | If false, disconnect from the adapter before sleep so it's idle on the bus (less likely to send a USB remote-wakeup when the TV powers on by hand). If true, leave it connected. This is the software-layer half of the setting — the hardware-layer control is the adapter's `/sys/bus/usb/devices/.../power/wakeup` attribute |

Logs go to `~/.local/state/cec4htpc/cec4htpc.log` (rotated at 2 MB, 3
backups), and to `journalctl --user -u cec4htpc.service` when running as a
service.

### Not ported (yet)

Windows CEC4HTPC also intercepts volume-up/down/mute keys system-wide via
`RegisterHotKey` and pins Windows' master volume at 100%, rerouting presses
to the TV/soundbar over CEC. There's no cross-desktop equivalent on Linux —
the closest is reading raw keyboard events via `evdev`, which means opening
the keyboard device and seeing every keystroke, plus adding your user to
the `input` group. Deliberately left out of this pass; use the tray/remote
controls for volume in the meantime.

---

## Known Issues

### Only one connection to the adapter at a time

libCEC takes an exclusive `flock()` on the adapter's serial port. If
`virtual_remote.py`, a second `cec4htpc.py`, or a leftover process from an
earlier `sudo` run is still holding it open, every other connection attempt
fails — commonly surfacing as `"Couldn't lock the serial port"` in the log.
If a connection won't open and you're sure the adapter is plugged in, check
for a stray process (`ps aux | grep -E "virtual_remote|cec4htpc"`) still
holding it and close it first. `cec4htpc.py`'s single-instance lock
(`$XDG_RUNTIME_DIR/cec4htpc.lock`) prevents a second copy of *itself* from
launching, but can't stop a separately-launched `virtual_remote.py` from
racing it — use the tray's **Open CEC Remote** instead of running
`virtual_remote.py` standalone while the service is up.

### Other CEC devices may briefly steal the input

If another CEC-capable device (e.g. Apple TV, game console) is powered on
and asserts `ActiveSource` within a few seconds of a switch command, the TV
will follow it and change inputs. This is standard CEC bus behaviour — any
device on the bus can claim active-source status at any time.
`cec4htpc.py`'s startup/resume retries exist specifically to fight this;
for a one-off manual switch, just press **Switch to this input** again
once the competing device has finished its startup sequence.

### `SetPhysicalAddress` / `pa` causes input bounce on LG SIMPLINK

Reporting a changed physical address triggers a `ReportPhysicalAddress`
broadcast. LG SIMPLINK TVs interpret this as a device moving ports and
auto-switch to the reported address, causing the TV to bounce back to the
previously active input. Both apps avoid this by sending a raw
`1F:82:HH:LL` frame instead of reconfiguring the adapter's address.

### Adapter shows as a recording device in the TV's input list

libCEC registers the adapter as a recording device at logical address
`1.0.0.0` regardless of which HDMI port it's physically plugged into. This
label is cosmetic and does not affect function.

---

## Roadmap

- **Login-screen support** (backburner): running before any user logs in
  would need a system-level service (not a systemd `--user` unit tied to a
  graphical session) and a way to reach the display manager's greeter
  session — bigger scope than the per-user automation above, revisit later.
- Volume-key interception via `evdev`, if wanted (see *Not ported* above).
