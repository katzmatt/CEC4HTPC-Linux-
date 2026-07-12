"""
Centralized logging for CEC4HTPC.

Everything funnels into $XDG_STATE_HOME/cec4htpc/cec4htpc.log (rotated at
2 MB, 3 backups) so sleep/resume/adapter issues that only show up hours
later can be diagnosed after the fact instead of needing a terminal
attached at the time.
"""

import logging
import logging.handlers
import os
import sys
from pathlib import Path

_STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "cec4htpc"
_LOG_PATH = _STATE_DIR / "cec4htpc.log"

_FMT = logging.Formatter(
    "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def setup_logging(level=logging.DEBUG) -> logging.Logger:
    logger = logging.getLogger("cec4htpc")
    if logger.handlers:
        return logger  # already configured

    logger.setLevel(level)

    _STATE_DIR.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        _LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(_FMT)
    logger.addHandler(file_handler)

    # A systemd user service normally has no console; only attach one when
    # it actually exists (e.g. running via `python cec4htpc.py` interactively).
    if sys.stdout is not None:
        try:
            console = logging.StreamHandler(sys.stdout)
            console.setFormatter(_FMT)
            logger.addHandler(console)
        except Exception:
            pass

    return logger
