"""
Power event monitor — listens for sleep/resume and shutdown via systemd-logind
over D-Bus, in place of Windows' WM_POWERBROADCAST/WM_QUERYENDSESSION.

logind emits PrepareForSleep(true) just before suspend and PrepareForSleep(false)
just after resume; PrepareForShutdown works the same way around shutdown/reboot.
Callbacks are invoked from a background GLib main loop thread; keep them short
or hand off to threads, same rule as the Windows version.

A "delay" inhibitor lock is taken at startup and re-taken after every resume.
While held, logind blocks the actual sleep/shutdown for up to
InhibitDelayMaxSec (systemd-logind.conf, default 5s) so our standby command
has time to go out over CEC before the machine actually suspends or powers
off — this is the Linux analogue of the ~5s grace WM_ENDSESSION gives on
Windows. We release the lock (close the fd) as soon as our handler finishes,
so we don't hold up shutdown/sleep past what we actually need.
"""

import logging
import threading

_log = logging.getLogger("cec4htpc.power")

try:
    import dbus
    import dbus.mainloop.glib
    from gi.repository import GLib
    _DBUS_OK = True
except ImportError:
    _DBUS_OK = False

_LOGIND_BUS_NAME  = "org.freedesktop.login1"
_LOGIND_PATH      = "/org/freedesktop/login1"
_LOGIND_INTERFACE = "org.freedesktop.login1.Manager"


class PowerMonitor:
    """
    Subscribes to logind's PrepareForSleep/PrepareForShutdown signals on a
    background GLib main loop thread. Invokes on_sleep / on_resume /
    on_shutdown at the appropriate events.
    """

    def __init__(self, on_sleep=None, on_resume=None, on_shutdown=None):
        self._on_sleep    = on_sleep    or (lambda: None)
        self._on_resume   = on_resume   or (lambda: None)
        self._on_shutdown = on_shutdown or (lambda: None)
        self._bus         = None
        self._manager     = None
        self._inhibit_fd  = None
        self._loop        = None
        self._thread       = threading.Thread(
            target=self._run, name="PowerMonitor", daemon=True
        )
        self._ready = threading.Event()

    def start(self):
        if not _DBUS_OK:
            _log.warning("python-dbus / python-gobject not installed — "
                         "power events will not be detected")
            return
        self._thread.start()
        if not self._ready.wait(timeout=3.0):
            _log.error("Power monitor D-Bus loop failed to initialize within 3s")
        else:
            _log.info("Power monitor ready (logind signals subscribed)")

    def stop(self):
        if self._loop:
            _log.info("Stopping power monitor")
            self._loop.quit()
        self._release_inhibitor()

    # ── D-Bus main loop thread ─────────────────────────────────────────────────

    def _run(self):
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        self._bus = dbus.SystemBus()
        self._manager = self._bus.get_object(_LOGIND_BUS_NAME, _LOGIND_PATH)

        self._manager.connect_to_signal(
            "PrepareForSleep", self._on_prepare_for_sleep,
            dbus_interface=_LOGIND_INTERFACE)
        self._manager.connect_to_signal(
            "PrepareForShutdown", self._on_prepare_for_shutdown,
            dbus_interface=_LOGIND_INTERFACE)

        self._take_inhibitor()

        self._loop = GLib.MainLoop()
        self._ready.set()
        self._loop.run()

    # ── inhibitor lock ─────────────────────────────────────────────────────────

    def _take_inhibitor(self):
        if self._inhibit_fd is not None:
            return
        try:
            fd = self._manager.Inhibit(
                "sleep:shutdown", "CEC4HTPC",
                "Send standby to the TV over CEC before sleep/shutdown",
                "delay",
                dbus_interface=_LOGIND_INTERFACE,
            )
            self._inhibit_fd = fd.take()
            _log.debug("Inhibitor lock acquired (fd=%s)", self._inhibit_fd)
        except Exception:
            _log.exception("Failed to acquire sleep/shutdown inhibitor lock — "
                           "standby-on-sleep/shutdown may race the real event")

    def _release_inhibitor(self):
        import os
        if self._inhibit_fd is not None:
            try:
                os.close(self._inhibit_fd)
            except Exception:
                pass
            _log.debug("Inhibitor lock released")
            self._inhibit_fd = None

    # ── signal handlers ────────────────────────────────────────────────────────

    def _on_prepare_for_sleep(self, starting):
        _log.info("PrepareForSleep(%s)", bool(starting))
        if starting:
            self._run_then_release(self._on_sleep)
        else:
            threading.Thread(target=self._on_resume, daemon=True,
                              name="CEC-resume").start()
            self._take_inhibitor()

    def _on_prepare_for_shutdown(self, starting):
        _log.info("PrepareForShutdown(%s)", bool(starting))
        if starting:
            self._run_then_release(self._on_shutdown)

    def _run_then_release(self, handler):
        """Run a handler synchronously (it must be quick — logind only waits
        up to InhibitDelayMaxSec), then release the lock so the real
        sleep/shutdown can proceed."""
        try:
            handler()
        except Exception:
            _log.exception("Power event handler raised")
        finally:
            self._release_inhibitor()
