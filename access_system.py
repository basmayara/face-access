"""The access-control brain, independent of any UI.

Feed it camera frames with process_frame(); it recognizes faces, votes over
a short window of frames, and when it reaches a decision it opens the door
(and logs the entry) or keeps it locked, saves a snapshot and logs an alert.
The Tkinter app and the tests both drive this class.
"""
from __future__ import annotations

import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Callable

import cv2
import numpy as np

import config
from door import DoorController
from liveness import BlinkTracker, EyeDetector, HeadMovementTracker
from face_engine import (BaseEngine, FaceResult, check_engine_matches,
                         create_engine, write_engine_tag)
from storage import EVENT_DENIED, EVENT_GRANTED, EVENT_REVIEW, Storage

UNKNOWN = -1   # vote value for an unrecognized face


@dataclass
class Decision:
    event: str                  # EVENT_GRANTED / EVENT_DENIED
    employee_id: int | None
    name: str
    score: float
    snapshot: str | None = None
    logged: bool = True         # False when suppressed as a repeat


@dataclass
class FrameOutcome:
    faces: list[FaceResult] = field(default_factory=list)
    decision: Decision | None = None
    status: str = "Waiting for a face"
    eyes_open: bool | None = None       # None when liveness is off / no face
    blinked: bool = False               # a blink was completed on this frame
    awaiting_blink: bool = False        # recognized, waiting for a blink
    head_moved: bool = False


class AccessSystem:
    def __init__(self, storage: Storage | None = None,
                 engine: BaseEngine | None = None,
                 door: DoorController | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 liveness: bool | None = None, eye_detector=None,
                 alert_callback: Callable[[dict], None] | None = None):
        self.storage = storage or Storage()
        self.engine = engine or create_engine(self.storage.employees())
        self.engine.set_employees(self.storage.employees())
        self.door = door or DoorController()
        self.clock = clock
        self.votes: deque[tuple[int, float, FaceResult]] = deque(
            maxlen=config.DECISION_WINDOW)
        self._cooldown_until = 0.0
        self._last_logged: dict[int, float] = {}
        self._no_face_frames = 0
        self._undecided = 0          # frames voted since the last decision/reset
        self.liveness = config.LIVENESS_REQUIRED if liveness is None else liveness
        self.eyes = (eye_detector or EyeDetector()) if self.liveness else None
        self.blinks = BlinkTracker()
        self.head_movement = HeadMovementTracker()
        self.alert_callback = alert_callback
        self._presence_start = None       # when the current person showed up
        self._last_decision_at = -1e9
        self._awaiting_blink_since = None
        self._alerted_unknown = False
        self.engine_warning = check_engine_matches(self.engine,
                                                   self.storage.employees_dir)

    # ------------------------------------------------------------ registration
    def register(self, name: str, images: list[np.ndarray],
                 require_single_face: bool = False) -> tuple[int, int]:
        """Register images; optionally reject photos without exactly one face."""
        if self.engine.stores_face_images:
            raise RuntimeError(
                "Image-free enrollment requires SFace. The active LBPH engine "
                "uses saved face images; install the SFace models and restart."
            )
        samples = []
        for index, img in enumerate(images, start=1):
            dets = self.engine.detect(img)
            if require_single_face and len(dets) != 1:
                raise ValueError(
                    f"Photo {index} must contain exactly one face; found {len(dets)}."
                )
            if dets:
                samples.append(self.engine.registration_template(img, dets[0]))
        if not samples:
            raise ValueError("No face found in the provided image(s).")
        emp_id = self.storage.get_or_create_employee(name)
        self.storage.save_face_templates(emp_id, name, samples)
        self.reload()
        return emp_id, len(samples)

    def register_from_files(self, name: str, paths: list[str]) -> tuple[int, int, list[str]]:
        images, skipped = [], []
        for p in paths:
            img = cv2.imread(str(p))
            if img is None:
                skipped.append(str(p))
                continue
            if not self.engine.detect(img):
                skipped.append(str(p))
                continue
            images.append(img)
        if not images:
            raise ValueError("No face found in any of the selected photos.")
        emp_id, n = self.register(name, images)
        return emp_id, n, skipped

    def delete_employee(self, emp_id: int):
        self.storage.delete_employee(emp_id)
        self.reload()

    def reload(self):
        """Re-read employees and retrain the recognizer."""
        self.engine.set_employees(self.storage.employees())
        self.engine.retrain(self.storage.employees_dir)
        write_engine_tag(self.engine, self.storage.employees_dir)
        self.engine_warning = None
        self._reset_votes()

    # ------------------------------------------------------------ live loop
    def process_frame(self, frame: np.ndarray) -> FrameOutcome:
        now = self.clock()
        faces = self.engine.recognize(frame)
        out = FrameOutcome(faces=faces)

        if not faces:
            self._no_face_frames += 1
            if self._no_face_frames >= 3:       # person walked away
                self._reset_votes()
                self.blinks.reset()
                self.head_movement.reset()
                self._presence_start = None
                self._alerted_unknown = False
            out.status = ("Door open" if self.door.is_open else "Waiting for a face")
            return out
        self._no_face_frames = 0
        if self._presence_start is None:
            self._presence_start = now
        if self._alerted_unknown:
            out.status = "Unknown person already recorded"
            return out

        # The person closest to the camera (largest face) is the one deciding.
        main = faces[0]
        if self.liveness:
            out.eyes_open = self.eyes.eyes_open(frame, main.box)
            out.blinked = self.blinks.update(out.eyes_open, now)
            out.head_moved = self.head_movement.update(main.box, now)

        if now < self._cooldown_until:
            out.status = "Door open" if self.door.is_open else "Please wait..."
            return out

        self.votes.append((main.employee_id if main.known else UNKNOWN, now, main))
        self._undecided += 1
        out.status = f"Verifying... ({len(self.votes)}/{config.DECISION_WINDOW})"

        counts = Counter(v for v, _, _ in self.votes)
        top, top_n = counts.most_common(1)[0]

        if top != UNKNOWN and top_n >= config.GRANT_MIN_VOTES:
            latest = [r for v, _, r in self.votes if v == top][-1]
            if self._is_live(now):
                out.decision = self._grant(latest, now)
            else:
                # Face matches, but a photo can match too: wait for a blink.
                if self._awaiting_blink_since is None:
                    self._awaiting_blink_since = now
                waited = now - self._awaiting_blink_since
                if waited >= config.LIVENESS_TIMEOUT_S:
                    out.decision = self._deny(frame, latest, now,
                                              reason=("Liveness failed "
                                                      "(no blink or head movement)"),
                                              confirmed_unknown=False)
                else:
                    out.awaiting_blink = True
                    challenge = "blink and move your head" \
                        if config.HEAD_MOVEMENT_REQUIRED else "please blink"
                    out.status = (f"{latest.name}: {challenge} "
                                  f"({config.LIVENESS_TIMEOUT_S - waited:.0f}s)")
        elif counts.get(UNKNOWN, 0) >= config.DENY_MIN_VOTES:
            unknown_faces = [
                result for vote, _, result in self.votes if vote == UNKNOWN
            ]
            out.decision = self._deny(
                frame, unknown_faces[-1], now,
                reason="Unknown",
                confirmed_unknown=True,
            )
        elif self._awaiting_blink_since is None and \
                self._undecided >= config.VERIFY_MAX_FRAMES:
            out.status = "Recognition uncertain; please improve lighting and try again"
            self._reset_votes()
            self._cooldown_until = now + config.DECISION_COOLDOWN_S

        if out.decision:
            self._reset_votes()
            self._last_decision_at = now
            if out.decision.event == EVENT_GRANTED:
                out.status = "Access Granted"
            elif out.decision.event == EVENT_DENIED:
                out.status = "Unknown person confirmed"
            else:
                out.status = "Liveness check failed; please try again"
        return out

    def _is_live(self, now: float) -> bool:
        if not self.liveness:
            return True
        since = max(self._presence_start or now, self._last_decision_at)
        blink_ok = self.blinks.blinked_since(since)
        movement_ok = (not config.HEAD_MOVEMENT_REQUIRED
                       or self.head_movement.movement_since(since))
        return blink_ok and movement_ok

    def _reset_votes(self):
        self.votes.clear()
        self._undecided = 0
        self._awaiting_blink_since = None

    def _grant(self, face: FaceResult, now: float) -> Decision:
        self.door.unlock()
        self._cooldown_until = now + config.DECISION_COOLDOWN_S
        last = self._last_logged.get(face.employee_id, -1e9)
        logged = (now - last) >= config.SAME_PERSON_RELOG_S
        if logged:
            self.storage.log_event(EVENT_GRANTED, face.employee_id, face.name, face.score)
            self._last_logged[face.employee_id] = now
        return Decision(EVENT_GRANTED, face.employee_id, face.name, face.score,
                        logged=logged)

    def _deny(self, frame, face: FaceResult, now: float,
              reason: str = "Unknown",
              confirmed_unknown: bool = False) -> Decision:
        # A failed liveness check is kept as a review event without an image or email.
        self._cooldown_until = now + config.DECISION_COOLDOWN_S
        event_type = EVENT_DENIED if confirmed_unknown else EVENT_REVIEW
        snap = (self.storage.save_snapshot(frame, face.box, reason.upper())
                if confirmed_unknown else None)
        label = reason if face.name == "Unknown" else f"{reason}, looked like {face.name}"
        event = self.storage.log_event(event_type, None, label, face.score, snap)
        if confirmed_unknown and self.alert_callback:
            try:
                self.alert_callback(event)
            except Exception as exc:
                print(f"Alert callback failed: {exc}")
        if confirmed_unknown:
            self._alerted_unknown = True
        return Decision(event_type, None, label, face.score, snapshot=snap)
