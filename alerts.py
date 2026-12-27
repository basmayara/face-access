"""Audible alarm, cross-platform, without extra dependencies.

Windows: winsound beeps. macOS: afplay a system sound. Linux: paplay/aplay a
freedesktop sound if present. Fallback: the Tk bell (pass a Tk widget).
Sounds play on a background thread so the video never freezes.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import threading

_SYSTEM = platform.system()


def _alarm_command():
    """Return a function that plays the alarm, or None if no player exists."""
    if _SYSTEM == "Windows":
        def win():
            import winsound
            for _ in range(3):
                winsound.Beep(1400, 180)
                winsound.Beep(900, 180)
        return win
    if _SYSTEM == "Darwin":
        snd = "/System/Library/Sounds/Sosumi.aiff"
        if os.path.exists(snd) and shutil.which("afplay"):
            return lambda: [subprocess.run(["afplay", snd], check=False) for _ in range(2)]
    if _SYSTEM == "Linux":
        for player, snd in (
            ("paplay", "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"),
            ("paplay", "/usr/share/sounds/freedesktop/stereo/dialog-warning.oga"),
            ("aplay", "/usr/share/sounds/alsa/Front_Center.wav"),
        ):
            if shutil.which(player) and os.path.exists(snd):
                return lambda p=player, f=snd: subprocess.run(
                    [p, f], check=False,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return None


_ALARM = _alarm_command()


def sound_alarm(tk_widget=None):
    """Play the alarm. Call from the UI thread; sound plays in the background."""
    if _ALARM is not None:
        def run():
            try:
                _ALARM()
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()
    elif tk_widget is not None:           # last resort: the Tk bell
        for i in range(3):
            tk_widget.after(i * 250, tk_widget.bell)


def sound_ok():
    """Short confirmation chirp on access granted (Windows only; silent elsewhere)."""
    if _SYSTEM == "Windows":
        def _beep():
            try:
                import winsound
                winsound.Beep(1800, 120)
            except Exception:
                pass
        threading.Thread(target=_beep, daemon=True).start()
