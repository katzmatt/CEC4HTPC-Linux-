"""
CEC4HTPC — HTPC CEC Automation for Linux (Arch and Debian-based distros)
Tray app that:
  • Powers the TV on at startup and claims a configurable HDMI input (retried
    to beat aggressive devices like Apple TV).
  • Standbys the TV on system shutdown and sleep, wakes it on resume, via
    systemd-logind's D-Bus signals (power_monitor.py).
  • Provides a tray icon with quick controls and a shortcut to the CEC
    Virtual Remote, sharing its live adapter connection.

Volume-key interception (Windows' RegisterHotKey + pycaw volume pin) isn't
implemented here — there's no cross-desktop global-hotkey API on Linux, and
the closest equivalent (raw evdev keyboard reads) is a bigger ask than this
first pass warrants. Use the tray/remote controls for volume for now.

Requirements: see install-deps.sh — it auto-detects Arch (pacman) vs
Debian/Ubuntu (apt) and installs the right package names for libcec's
Python bindings, tk, pystray, Pillow, the appindicator tray backend,
D-Bus, and GObject.
"""

import fcntl
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

from cec_controller import CECController
from logging_setup   import setup_logging
from power_monitor   import PowerMonitor

_log = logging.getLogger("cec4htpc.app")

# ── paths ──────────────────────────────────────────────────────────────────────

_CONFIG_DIR  = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "cec4htpc"
_CONFIG_PATH = _CONFIG_DIR / "config.json"
_RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
_LOCK_PATH   = _RUNTIME_DIR / "cec4htpc.lock"

# ── defaults ───────────────────────────────────────────────────────────────────

_DEFAULTS = {
    # HDMI physical address: "1000"=HDMI1, "2000"=HDMI2, "3000"=HDMI3, "4000"=HDMI4
    "hdmi_input": "2000",

    # The physical TV HDMI port the adapter itself is plugged into (1-4).
    # libCEC normally auto-detects this via EDID, but some setups (e.g. an
    # HDMI switch/splitter between the adapter and the TV) don't relay that
    # correctly, so the adapter always negotiates as HDMI1 regardless of
    # which port it's really wired to. Set this to override — e.g. if the
    # adapter is physically on HDMI3, set this to 3 even though it currently
    # shows up as HDMI1. 0 = let libCEC auto-detect (its own default).
    "adapter_hdmi_port": 0,

    # Seconds to wait after launch before doing anything. The unit file
    # already orders us After=graphical-session.target, so this is just a
    # small safety margin, not the main settling mechanism.
    "startup_delay_seconds": 2,

    # How many times to assert our HDMI input on a cold boot (to beat other
    # CEC devices, e.g. Apple TV, that might also boot and grab the input).
    # If the HTPC is the only CEC device on the bus, 2 is plenty; raise this
    # (and the interval below) if something else contends for the input at
    # boot. Separate from resume_retry_count below — cold boot doesn't need
    # as wide a safety margin as resume does.
    "startup_retry_count": 2,

    # Seconds between each cold-boot retry assertion
    "startup_retry_interval_seconds": 3,

    # Same as startup_retry_count/interval, but for the reassert-input step
    # after resuming from sleep — kept separate and higher by default since
    # the TV/bus can take a little longer to be ready to accept commands
    # right after resume than it does on a fresh cold boot.
    "resume_retry_count": 4,
    "resume_retry_interval_seconds": 3,

    # Feature toggles
    "power_on_at_startup":   True,
    "standby_on_shutdown":   True,
    "standby_on_sleep":      True,
    "wake_on_resume":        True,

    # When false (default), the CEC connection is closed before sleep so the
    # adapter sits idle on the bus and is less likely to send a USB
    # remote-wakeup signal when the TV is turned on. Set true if you want the
    # TV power button to wake the PC. Note: the hardware-level control is the
    # adapter's /sys/bus/usb/devices/.../power/wakeup attribute (or `udevadm
    # info --attribute-walk` / a udev rule to set it); this toggle is the
    # software-layer companion, same idea as Windows Device Manager's "Allow
    # this device to wake the computer".
    "allow_tv_to_wake_pc":   False,
}

_HDMI_INPUTS = [
    ("HDMI 1", "1000"),
    ("HDMI 2", "2000"),
    ("HDMI 3", "3000"),
    ("HDMI 4", "4000"),
]


# ── config ─────────────────────────────────────────────────────────────────────

def _load_config() -> dict:
    if _CONFIG_PATH.exists():
        with open(_CONFIG_PATH, encoding="utf-8") as f:
            return {**_DEFAULTS, **json.load(f)}
    cfg = dict(_DEFAULTS)
    _save_config(cfg)
    return cfg


def _save_config(cfg: dict):
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


# ── tray icon image ────────────────────────────────────────────────────────────

def _make_icon(size: int = 64) -> Image.Image:
    """Draw a simple TV silhouette in the CECRemote green palette."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d   = ImageDraw.Draw(img)
    s   = size
    d.rectangle([s*.06, s*.10, s*.94, s*.72], fill=(31, 41, 55),
                outline=(22, 163, 74), width=max(2, s//24))
    d.rectangle([s*.12, s*.16, s*.88, s*.66], fill=(21, 128, 61))
    d.rectangle([s*.43, s*.72, s*.57, s*.86], fill=(55, 65, 81))
    d.rectangle([s*.25, s*.86, s*.75, s*.93], fill=(55, 65, 81))
    return img


# ── main application ───────────────────────────────────────────────────────────

class CEC4HTPC:
    def __init__(self):
        self._cfg = _load_config()
        self._cec = CECController(
            adapter_hdmi_port=self._cfg.get("adapter_hdmi_port", 0)
        )
        self._icon = None
        # logind fires PrepareForSleep(false) once per resume, but guard
        # against a resume overlapping the initial startup sequence (both
        # would try to reconnect and race for the adapter's serial port).
        self._resume_lock = threading.Lock()
        # Cancels an in-flight startup_sequence() retry loop. Cleared right
        # before starting one, set the instant a newer sleep/shutdown/manual
        # event arrives — otherwise a sleep landing mid-resume would let the
        # old retry loop keep running against a connection that's about to
        # be (or just got) disconnected, silently failing every remaining
        # attempt instead of actually getting the TV woken up.
        self._cancel_sequence = threading.Event()

        self._power_mon = PowerMonitor(
            on_sleep    = self._on_sleep,
            on_resume   = self._on_resume,
            on_shutdown = self._on_shutdown,
        )

    # ── entry point ────────────────────────────────────────────────────────────

    def run(self):
        self._power_mon.start()

        threading.Thread(
            target=self._startup_sequence, daemon=True, name="CEC-startup",
        ).start()

        self._icon = pystray.Icon(
            name  = "CEC4HTPC",
            icon  = _make_icon(),
            title = "CEC4HTPC",
            menu  = self._build_menu(),
        )
        self._icon.run()   # blocks until quit

    # ── tray menu ──────────────────────────────────────────────────────────────

    def _build_menu(self):
        def _input_item(label, addr):
            return pystray.MenuItem(
                label,
                action  = lambda icon, item: self._set_hdmi(addr),
                checked = lambda item: self._cfg["hdmi_input"] == addr,
                radio   = True,
            )

        return pystray.Menu(
            pystray.MenuItem("CEC4HTPC", None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Power On TV",
                lambda *_: self._bg(lambda: self._cec.startup_sequence(
                    self._cfg["hdmi_input"], retries=1, interval=0,
                )),
            ),
            pystray.MenuItem(
                "Standby TV",
                lambda *_: self._bg(self._cec.standby),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "HDMI Input",
                pystray.Menu(*[_input_item(l, a) for l, a in _HDMI_INPUTS]),
            ),
            pystray.MenuItem(
                "Switch to Selected Input Now",
                lambda *_: self._bg(
                    lambda: self._cec.switch_input(self._cfg["hdmi_input"])
                ),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open CEC Remote", self._open_remote),
            pystray.MenuItem("Reconnect Adapter",
                             lambda *_: self._bg(self._reconnect)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._quit),
        )

    # ── startup sequence ───────────────────────────────────────────────────────

    def _startup_sequence(self):
        delay = self._cfg.get("startup_delay_seconds", 5)
        _log.info("Startup sequence: waiting %ss for session to settle", delay)
        time.sleep(delay)

        ok, msg = self._cec.connect()
        _log.info("Initial connect: ok=%s msg=%s", ok, msg)

        if not ok:
            self._update_tray_title(f"CEC4HTPC — {msg}")
            return

        if self._cfg.get("power_on_at_startup", True):
            self._update_tray_title("CEC4HTPC — Powering on TV…")
            self._cancel_sequence.clear()
            self._cec.startup_sequence(
                phys_hex = self._cfg["hdmi_input"],
                retries  = self._cfg.get("startup_retry_count", 2),
                interval = self._cfg.get("startup_retry_interval_seconds", 3),
                cancel_event = self._cancel_sequence,
            )

        self._update_tray_title("CEC4HTPC — Ready")
        _log.info("Startup sequence complete")

    # ── power event handlers ───────────────────────────────────────────────────

    def _on_sleep(self):
        # Interrupt any in-flight startup/resume retry loop immediately —
        # otherwise it keeps running against a connection we're about to
        # tear down, silently failing every remaining retry instead of
        # actually getting the TV woken up (see cec_controller.py's
        # startup_sequence cancel_event for the full story).
        self._cancel_sequence.set()
        _log.info("Sleep event: standby_on_sleep=%s allow_tv_to_wake_pc=%s connected=%s",
                   self._cfg.get("standby_on_sleep", True),
                   self._cfg.get("allow_tv_to_wake_pc", False),
                   self._cec.is_connected())
        if self._cfg.get("standby_on_sleep", True) and self._cec.is_connected():
            self._cec.standby()
        if not self._cfg.get("allow_tv_to_wake_pc", False):
            # Disconnect so the adapter is idle on the CEC bus while the PC
            # sleeps — reduces the chance it fires a USB remote-wakeup when
            # the TV is turned on by hand.
            self._cec.disconnect()
        else:
            _log.info("Leaving adapter connected across sleep (allow_tv_to_wake_pc=true)")

    def _on_resume(self):
        if not self._resume_lock.acquire(blocking=False):
            _log.info("Resume event ignored — a resume sequence is already running")
            return
        try:
            self._handle_resume()
        finally:
            self._resume_lock.release()

    def _handle_resume(self):
        _log.info("Resume event: wake_on_resume=%s", self._cfg.get("wake_on_resume", True))
        if not self._cfg.get("wake_on_resume", True):
            return

        # The USB-CEC adapter can be power-cycled or re-enumerated across
        # sleep even if our process survives — always force a fresh
        # disconnect+reconnect on resume instead of trusting pre-sleep state.
        time.sleep(5.0)

        ok, msg = False, ""
        for attempt in range(1, 6):
            _log.info("Resume reconnect attempt %d/5", attempt)
            ok, msg = self._cec.reconnect()
            _log.info("Resume reconnect attempt %d result: ok=%s msg=%s", attempt, ok, msg)
            if ok:
                break
            time.sleep(3.0)

        if not ok:
            _log.error("Resume: failed to reconnect to adapter after 5 attempts (%s)", msg)
            self._update_tray_title("CEC4HTPC — Adapter reconnect failed")
            return

        time.sleep(2.0)

        _log.info("Resume: reasserting HDMI input %s", self._cfg["hdmi_input"])
        self._cancel_sequence.clear()
        self._cec.startup_sequence(
            phys_hex = self._cfg["hdmi_input"],
            retries  = self._cfg.get("resume_retry_count", 4),
            interval = self._cfg.get("resume_retry_interval_seconds", 3),
            cancel_event = self._cancel_sequence,
        )
        self._update_tray_title("CEC4HTPC — Ready")
        _log.info("Resume sequence complete")

    def _on_shutdown(self):
        # Called synchronously from PrepareForShutdown(true) — must be
        # quick; logind only waits up to InhibitDelayMaxSec (default 5s).
        self._cancel_sequence.set()
        _log.info("Shutdown event: standby_on_shutdown=%s connected=%s",
                   self._cfg.get("standby_on_shutdown", True), self._cec.is_connected())
        if self._cfg.get("standby_on_shutdown", True) and self._cec.is_connected():
            self._cec.standby()

    # ── helpers ────────────────────────────────────────────────────────────────

    def _bg(self, fn):
        threading.Thread(target=fn, daemon=True, name="CEC-manual").start()

    def _reconnect(self):
        _log.info("Manual reconnect requested from tray menu")
        self._cancel_sequence.set()
        self._cec.disconnect()
        time.sleep(0.5)
        ok, msg = self._cec.connect()
        _log.info("Manual reconnect result: ok=%s msg=%s", ok, msg)
        self._update_tray_title(f"CEC4HTPC — {'Ready' if ok else msg}")

    def _set_hdmi(self, addr: str):
        self._cfg["hdmi_input"] = addr
        _save_config(self._cfg)
        self._bg(lambda: self._cec.switch_input(addr))
        if self._icon:
            self._icon.update_menu()

    def _update_tray_title(self, text: str):
        if self._icon:
            self._icon.title = text

    def _open_remote(self, *_):
        if hasattr(self, "_remote_thread") and self._remote_thread.is_alive():
            return

        def _run():
            from virtual_remote import VirtualRemote
            remote = VirtualRemote(cec=self._cec)
            remote.mainloop()

        self._remote_thread = threading.Thread(
            target=_run, daemon=True, name="CECRemote"
        )
        self._remote_thread.start()

    def _quit(self, *_):
        # Quitting (e.g. to restart it) shouldn't standby the TV — the user
        # is presumably still sitting in front of it.
        _log.info("Quit requested from tray menu")
        self._cancel_sequence.set()
        self._power_mon.stop()
        self._cec.disconnect()
        if self._icon:
            self._icon.stop()


# ── single instance guard ────────────────────────────────────────────────────

def _acquire_single_instance_lock():
    """Prevent a second CEC4HTPC instance from launching alongside one
    that's already running. Two instances fighting over the same adapter
    connection is another way it ends up wedged until the offending process
    is found and killed manually — see the flock()-based exclusive access
    libCEC itself takes on the serial port."""
    _RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    lock_file = open(_LOCK_PATH, "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return lock_file  # keep a reference so the fd (and lock) stays open


# ── entry ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    setup_logging()
    _log.info("=" * 60)
    _log.info("CEC4HTPC starting (pid %s)", os.getpid())

    _lock = _acquire_single_instance_lock()
    if _lock is None:
        _log.warning("Another CEC4HTPC instance is already running — exiting.")
        sys.exit(0)

    try:
        app = CEC4HTPC()
        app.run()
    except Exception:
        _log.exception("CEC4HTPC crashed")
        raise
    finally:
        _log.info("CEC4HTPC exiting")
