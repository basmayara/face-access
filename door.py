"""Simulated door lock with automatic re-lock.

To drive a real lock later (relay on a Raspberry Pi GPIO pin, a smart lock
API, ...), subclass DoorController and override _hw_unlock / _hw_lock.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import config

LOCKED = "LOCKED"
OPEN = "OPEN"


class DoorController:
    def __init__(self, open_seconds: float = config.DOOR_OPEN_SECONDS,
                 on_change: Callable[[str], None] | None = None):
        self.open_seconds = open_seconds
        self.on_change = on_change
        self.state = LOCKED
        self._relock_at = 0.0
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    # Hardware hooks: no-ops in the simulation.
    def _hw_unlock(self):
        pass

    def _hw_lock(self):
        pass

    def unlock(self):
        """Open the door and (re)start the auto re-lock countdown."""
        with self._lock:
            if self._timer:
                self._timer.cancel()
            was_locked = self.state == LOCKED
            self.state = OPEN
            self._relock_at = time.monotonic() + self.open_seconds
            self._hw_unlock()
            self._timer = threading.Timer(self.open_seconds, self.lock)
            self._timer.daemon = True
            self._timer.start()
        if was_locked and self.on_change:
            self.on_change(OPEN)

    def lock(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            changed = self.state != LOCKED
            self.state = LOCKED
            self._hw_lock()
        if changed and self.on_change:
            self.on_change(LOCKED)

    def seconds_until_relock(self) -> float:
        if self.state != OPEN:
            return 0.0
        return max(0.0, self._relock_at - time.monotonic())

    @property
    def is_open(self) -> bool:
        return self.state == OPEN
