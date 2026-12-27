"""Blink-based liveness check (basic anti-spoofing).

A printed photo or a still image on a phone never blinks. Before the door
opens, the person must blink at least once while standing in front of the
camera.

How it works: OpenCV's Haar eye detector finds OPEN eyes well and usually
misses closed ones. So each frame is labelled "eyes open" (at least one eye
found in the upper half of the face) or "eyes closed". A blink is:

    eyes open for a few frames -> closed for a short moment -> open again

Limits: a video of the employee played on a phone (which blinks) can still
pass, and strong glasses glare or very low light can make blinks hard to see.
Real deployments use depth/IR cameras or a trained anti-spoofing model.
"""
from __future__ import annotations

from pathlib import Path

import cv2

import config


class EyeDetector:
    """Says whether eyes look open in a face box. Engine independent."""

    def __init__(self):
        base = Path(cv2.data.haarcascades)
        self.cascades = [cv2.CascadeClassifier(str(base / n)) for n in
                         ("haarcascade_eye.xml", "haarcascade_eye_tree_eyeglasses.xml")]
        self.cascades = [c for c in self.cascades if not c.empty()]
        if not self.cascades:
            raise RuntimeError("Could not load the Haar eye cascades")

    def eyes_open(self, frame, box) -> bool:
        x, y, w, h = box
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        H, W = gray.shape[:2]
        # eyes sit in the upper ~55% of the face box
        x0, y0 = max(0, x), max(0, y + h // 8)
        x1, y1 = min(W, x + w), min(H, y + int(h * 0.55))
        roi = gray[y0:y1, x0:x1]
        if roi.size == 0:
            return False
        roi = cv2.equalizeHist(roi)
        min_eye = max(8, w // 9)
        for c in self.cascades:
            if len(c.detectMultiScale(roi, 1.1, 4, minSize=(min_eye, min_eye))):
                return True
        return False


class BlinkTracker:
    """Turns a stream of eyes-open / eyes-closed frames into blink events."""

    def __init__(self, min_open=config.BLINK_MIN_OPEN_FRAMES,
                 max_closed=config.BLINK_MAX_CLOSED_FRAMES):
        self.min_open = min_open
        self.max_closed = max_closed
        self.reset()

    def reset(self):
        self.open_run = 0          # consecutive open frames
        self.closed_run = 0        # consecutive closed frames
        self.open_before = 0       # open frames seen before the current closure
        self.last_blink: float | None = None
        self.blinks = 0

    def update(self, eyes_open: bool, now: float) -> bool:
        """Feed one frame. Returns True when this frame completes a blink."""
        blinked = False
        if eyes_open:
            if self.closed_run and self.open_before >= self.min_open \
                    and self.closed_run <= self.max_closed:
                blinked = True
                self.blinks += 1
                self.last_blink = now
            if self.closed_run:
                self.open_run = 0
            self.closed_run = 0
            self.open_run += 1
        else:
            if self.closed_run == 0:
                self.open_before = self.open_run
            self.closed_run += 1
            if self.closed_run > self.max_closed:
                # eyes "closed" too long: looking away / detection lost,
                # not a blink. Start over.
                self.open_before = 0
                self.open_run = 0
        return blinked

    def blinked_since(self, t: float) -> bool:
        return self.last_blink is not None and self.last_blink >= t


class HeadMovementTracker:
    """Detects meaningful movement that distinguishes a live person from a still photo."""

    def __init__(self, min_movement_px=config.HEAD_MOVEMENT_MIN_PX):
        self.min_movement_px = min_movement_px
        self.reset()

    def reset(self):
        self.origin = None
        self.last_movement: float | None = None
        self.max_distance = 0.0

    def update(self, box, now: float) -> bool:
        x, y, w, h = box
        center = (x + w / 2.0, y + h / 2.0)
        if self.origin is None:
            self.origin = center
        dx = center[0] - self.origin[0]
        dy = center[1] - self.origin[1]
        distance = (dx * dx + dy * dy) ** 0.5
        self.max_distance = max(self.max_distance, distance)
        if distance >= self.min_movement_px:
            self.last_movement = now
            return True
        return False

    def movement_since(self, t: float) -> bool:
        return self.last_movement is not None and self.last_movement >= t
