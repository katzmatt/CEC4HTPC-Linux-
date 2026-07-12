"""
CEC adapter controller — wraps a persistent libCEC connection via the
native python-libcec bindings ("cec" module, provided by libcec's Python
bindings — see install-deps.sh).
All public methods are thread-safe. Shared by cec4htpc.py (the automation
service) and virtual_remote.py (the manual GUI remote) so only one process
ever holds the adapter open at a time — libCEC takes an exclusive flock on
the serial port, so a second connection attempt while one is already open
fails outright (this is what "port busy" / "couldn't lock" errors mean).
"""

import logging
import threading
import time

import cec

_log = logging.getLogger("cec4htpc.cec")

_DEVICE_NAME = "CEC4HTPC"


class CECController:
    def __init__(self, adapter_hdmi_port: int = 0):
        # The physical HDMI port the adapter is actually wired into (1-4).
        # libCEC normally self-detects this via EDID from the port it's
        # plugged into, but on hardware where that detection is unreliable
        # (e.g. behind a switch/splitter that doesn't relay EDID/CEC physical
        # address correctly) it silently falls back to port 1, so the adapter
        # always reports itself as HDMI1 regardless of which port it's really
        # on. 0 means "let libCEC auto-detect" (its own default).
        self._adapter_hdmi_port = adapter_hdmi_port
        self._lib   = None
        self._port  = None
        self._lock  = threading.Lock()
        # Guards the whole connect/disconnect/reconnect lifecycle. Without
        # this, two callers racing (e.g. a resume event overlapping the
        # initial startup sequence) could each try to open the adapter at
        # the same time. RLock because reconnect() calls disconnect() then
        # connect() on the same thread.
        self._lifecycle_lock = threading.RLock()

    # ── lifecycle ──────────────────────────────────────────────────────────────

    def _make_config(self):
        cfg = cec.libcec_configuration()
        cfg.strDeviceName = _DEVICE_NAME
        cfg.bActivateSource = 0
        cfg.deviceTypes.Add(cec.CEC_DEVICE_TYPE_RECORDING_DEVICE)
        cfg.clientVersion = cec.LIBCEC_VERSION_CURRENT
        if self._adapter_hdmi_port:
            cfg.iHDMIPort = self._adapter_hdmi_port
            cfg.baseDevice = cec.CECDEVICE_TV
        return cfg

    def connect(self) -> tuple:
        with self._lifecycle_lock:
            try:
                lib = cec.ICECAdapter.Create(self._make_config())
                adapters = lib.DetectAdapters()
                if not adapters:
                    _log.error("No CEC adapter detected")
                    return False, "No CEC adapter detected (is it plugged in?)"
                port = adapters[0].strComName
                if not lib.Open(port):
                    _log.error("Failed to open adapter on %s", port)
                    return False, f"Failed to open adapter on {port}"
                self._lib = lib
                self._port = port
                _log.info("Adapter connected on %s", port)
                return True, f"Adapter connected on {port}"
            except Exception as exc:
                _log.exception("Exception while connecting to adapter")
                return False, str(exc)

    def disconnect(self):
        with self._lifecycle_lock, self._lock:
            # Also take self._lock (the one _do() holds while a command is
            # actually in flight) so we can't null out self._lib mid-send —
            # e.g. a sleep event's standby()+disconnect() racing an
            # in-flight resume sequence's tv_on()/switch_input() calls,
            # which previously left the resume loop silently failing every
            # remaining retry with "adapter not connected".
            if self._lib is not None:
                _log.info("Disconnecting from adapter")
                try:
                    self._lib.Close()
                except Exception:
                    _log.exception("Error closing adapter connection")
            self._lib = None
            self._port = None

    def reconnect(self) -> tuple:
        with self._lifecycle_lock:
            _log.info("Reconnecting to adapter")
            self.disconnect()
            time.sleep(1.0)
            return self.connect()

    def is_connected(self) -> bool:
        return self._lib is not None

    # ── internal ───────────────────────────────────────────────────────────────

    def _do(self, fn, label, delay=0.0):
        if not self.is_connected():
            _log.warning("Cannot send %r — adapter not connected", label)
            return False, "Not connected"
        try:
            with self._lock:
                fn()
                if delay:
                    time.sleep(delay)
            return True, label
        except Exception as exc:
            _log.exception("Unexpected error sending %r", label)
            self._lib = None
            return False, str(exc)

    # ── CEC commands ───────────────────────────────────────────────────────────

    def tv_on(self) -> tuple:
        """Power on the TV directly (CEC 'Image View On'), addressed to the
        TV's logical address — not a physical address, so unlike
        power_on()/ActiveSource it can never send the TV to the wrong HDMI
        port."""
        return self._do(lambda: self._lib.PowerOnDevices(cec.CECDEVICE_TV),
                         "TV On", delay=1.5)

    def power_on(self) -> tuple:
        """ActiveSource broadcast — wakes TV and announces our presence at
        the adapter's own (auto-negotiated) physical address."""
        return self._do(lambda: self._lib.SetActiveSource(), "Power On")

    def standby(self) -> tuple:
        """Send standby to the TV (logical address 0)."""
        return self._do(lambda: self._lib.StandbyDevices(cec.CECDEVICE_TV),
                         "Standby", delay=0.6)

    def volume_up(self) -> tuple:
        return self._do(lambda: self._lib.VolumeUp(), "Vol +")

    def volume_down(self) -> tuple:
        return self._do(lambda: self._lib.VolumeDown(), "Vol -")

    def mute_toggle(self) -> tuple:
        return self._do(lambda: self._lib.AudioToggleMute(), "Mute")

    def switch_input(self, phys_hex: str) -> tuple:
        """
        Tell the TV to switch to the device at physical address phys_hex
        (e.g. "2000" = HDMI 2). Sends a raw ActiveSource frame directly, so
        the TV switches without us changing our own reported physical
        address (which would broadcast ReportPhysicalAddress and bounce the
        input back on LG SIMPLINK sets — see README).
        """
        addr = int(phys_hex, 16)
        hi = (addr >> 8) & 0xFF
        lo = addr & 0xFF
        label = f"Switch → {phys_hex}"

        def send():
            command = self._lib.CommandFromString(f"1F:82:{hi:02X}:{lo:02X}")
            if not self._lib.Transmit(command):
                raise RuntimeError("Transmit failed")

        return self._do(send, label, delay=0.5)

    def scan(self) -> tuple:
        """Scan the CEC bus and return a summary of active devices."""
        result = []

        def do_scan():
            addresses = self._lib.GetActiveDevices()
            lines = []
            for addr in range(15):
                if not addresses.IsSet(addr):
                    continue
                phys = self._lib.GetDevicePhysicalAddress(addr)
                phys_str = "{:X}.{:X}.{:X}.{:X}".format(
                    (phys >> 12) & 0xF, (phys >> 8) & 0xF,
                    (phys >> 4) & 0xF, phys & 0xF)
                active = " (*)" if self._lib.IsActiveSource(addr) else ""
                vendor = self._lib.VendorIdToString(self._lib.GetDeviceVendorId(addr))
                osd = self._lib.GetDeviceOSDName(addr)
                lines.append(
                    f"{self._lib.LogicalAddressToString(addr)}{active}: "
                    f"{osd} @ {phys_str} ({vendor})")
            result.append("\n".join(lines) if lines else "No active devices found")

        ok, _ = self._do(do_scan, "Scan complete")
        return ok, (result[0] if ok else "Scan failed")

    # ── high-level sequences ───────────────────────────────────────────────────

    def startup_sequence(self, phys_hex: str, retries: int = 5,
                          interval: float = 8.0, cancel_event=None):
        """
        Wake TV and claim the HDMI input, retrying to beat aggressive
        devices (e.g. Apple TV, game consoles) that assert ActiveSource
        during their own startup.

        NOTE: we intentionally never call power_on() (ActiveSource / 'as')
        in an automatic code path. It broadcasts the adapter's own
        negotiated physical address rather than the port config.json says
        the PC is actually on. tv_on() wakes the display via a command
        addressed directly to the TV's logical address (no physical address
        involved, so it can't misdirect input); switch_input() claims the
        correct port via a raw ActiveSource frame carrying the configured
        physical address, never the adapter's own. Only manual "set HDMI
        port" controls (tray menu, CECRemote's input picker) are exempt —
        they already work this same safe way.

        cancel_event, if given, is checked between every step and used for
        the inter-step waits (Event.wait instead of time.sleep) so a caller
        can interrupt an in-flight sequence promptly — e.g. a sleep event
        arriving mid-resume should stop this loop immediately rather than
        have it keep retrying against a connection that's about to close.

        Timeline: [tv_on → wait → switch_input → interval] × retries
        """
        _log.info("Startup sequence: phys=%s retries=%d interval=%.1fs",
                   phys_hex, retries, interval)

        def cancelled(timeout=0):
            return cancel_event is not None and cancel_event.wait(timeout)

        for i in range(retries):
            if cancelled():
                _log.info("Startup sequence cancelled (superseded by a newer event)")
                return
            self.tv_on()
            if cancelled(3.0):   # TV needs time to wake before it accepts input commands
                _log.info("Startup sequence cancelled (superseded by a newer event)")
                return
            self.switch_input(phys_hex)
            if i < retries - 1 and cancelled(interval):
                _log.info("Startup sequence cancelled (superseded by a newer event)")
                return
        _log.info("Startup sequence complete")
