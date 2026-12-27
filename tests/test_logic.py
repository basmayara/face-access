"""Unit tests for door, logging and decision logic. No webcam or face photos
needed: a fake engine stands in for face recognition.

Run from the project folder:  python -m unittest discover tests -v
"""
import shutil
import sys
import tempfile
import time
import unittest
import os
from unittest.mock import patch
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from access_system import AccessSystem  # noqa: E402
from door import DoorController, LOCKED, OPEN  # noqa: E402
from face_engine import BaseEngine, FaceResult, SFaceEngine  # noqa: E402
from storage import EVENT_DENIED, EVENT_GRANTED, EVENT_REVIEW, Storage  # noqa: E402
from liveness import HeadMovementTracker  # noqa: E402


class FakeEngine(BaseEngine):
    """Returns whatever result the test queues up next."""
    name = "Fake"
    stores_face_images = False

    def __init__(self):
        super().__init__()
        self.next: list[FaceResult] = []

    def detect(self, frame):
        return [(10, 10, 100, 100)]

    def sample_from_detection(self, frame, det):
        return np.zeros((10, 10), np.uint8)

    def registration_template(self, frame, det):
        return np.zeros(128, dtype=np.float32)

    def recognize(self, frame):
        return list(self.next)

    def retrain(self, employees_dir):
        return 0


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def ken(emp_id):
    return FaceResult((10, 10, 100, 100), emp_id, "Ken", 40.0)


UNKNOWN_FACE = FaceResult((10, 10, 100, 100), None, "Unknown", 120.0,
                          confidently_unknown=True)
UNCERTAIN_FACE = FaceResult((10, 10, 100, 100), None, "Unknown", 0.38,
                            candidate_name="Ken")
FRAME = np.zeros((480, 640, 3), np.uint8)


class FakeEyes:
    """Eye detector whose answer the test sets."""
    def __init__(self):
        self.open = True

    def eyes_open(self, frame, box):
        return self.open


class LogicTests(unittest.TestCase):
    LIVENESS = False

    def setUp(self):
        self.eyes = FakeEyes()
        self.tmp = Path(tempfile.mkdtemp())
        self.storage = Storage(self.tmp / "a.db", self.tmp / "emp",
                               self.tmp / "alerts", self.tmp / "log.csv")
        self.engine = FakeEngine()
        self.clock = FakeClock()
        self.door = DoorController(open_seconds=0.3)
        self.sys = AccessSystem(self.storage, self.engine, self.door, clock=self.clock,
                               liveness=self.LIVENESS, eye_detector=self.eyes)
        self.ken_id = self.storage.get_or_create_employee("Ken")
        self.sys.engine.set_employees(self.storage.employees())

    def tearDown(self):
        self.door.lock()
        self.storage.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def feed(self, face, n):
        self.engine.next = [face] if face else []
        last = None
        for _ in range(n):
            out = self.sys.process_frame(FRAME)
            last = out.decision or last
            self.clock.t += 0.05
        return last

    def test_known_face_grants_and_opens_door(self):
        d = self.feed(ken(self.ken_id), config.GRANT_MIN_VOTES)
        self.assertIsNotNone(d)
        self.assertEqual(d.event, EVENT_GRANTED)
        self.assertEqual(self.door.state, OPEN)
        rows = self.storage.recent_events(EVENT_GRANTED)
        self.assertEqual(rows[0]["name"], "Ken")
        self.assertTrue((self.tmp / "log.csv").read_text().count("GRANTED") == 1)

    def test_strict_enrollment_rejects_photos_with_multiple_faces(self):
        self.engine.detect = lambda frame: [
            (10, 10, 100, 100), (130, 10, 100, 100)]

        with self.assertRaisesRegex(ValueError, "exactly one face"):
            self.sys.register("New employee", [FRAME], require_single_face=True)

        self.assertNotIn("New employee", self.storage.employees().values())

    def test_embedding_enrollment_saves_template_not_face_image(self):
        self.engine.stores_face_images = False
        self.engine.registration_template = lambda frame, det: np.ones(
            128, dtype=np.float32)

        emp_id, count = self.sys.register("Private profile", [FRAME])
        self.sys.register("Private profile", [FRAME])

        folder = next((self.tmp / "emp").glob(f"{emp_id}_*"))
        self.assertEqual(count, 1)
        self.assertEqual(list(folder.glob("*.png")), [])
        templates = np.load(folder / "sface_features.npy", allow_pickle=False)
        self.assertEqual(templates.shape, (2, 128))

    def test_employee_delete_keeps_database_record_if_folder_removal_fails(self):
        employee_dir = self.storage.employee_dir(self.ken_id, "Ken")
        (employee_dir / "sample.png").write_bytes(b"sample")

        with patch("storage.shutil.rmtree", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                self.storage.delete_employee(self.ken_id)

        self.assertIn(self.ken_id, self.storage.employees())
        self.assertTrue(employee_dir.exists())

    def test_lbph_enrollment_is_blocked_to_prevent_saving_face_images(self):
        self.engine.stores_face_images = True

        with self.assertRaisesRegex(RuntimeError, "requires SFace"):
            self.sys.register("Image-free profile", [FRAME])

        self.assertNotIn("Image-free profile", self.storage.employees().values())

    def test_sface_migrates_existing_face_images_to_templates(self):
        employee_dir = self.tmp / "emp" / "7_Legacy"
        employee_dir.mkdir()
        image_path = employee_dir / "0000.png"
        self.assertTrue(cv2.imwrite(
            str(image_path), np.zeros((112, 112, 3), dtype=np.uint8)))
        engine = SFaceEngine.__new__(SFaceEngine)
        engine.gallery = {}
        engine._feature = lambda aligned: np.ones(128, dtype=np.float32)

        used = engine.retrain(self.tmp / "emp")

        self.assertEqual(used, 1)
        self.assertFalse(image_path.exists())
        self.assertEqual(
            np.load(employee_dir / "sface_features.npy", allow_pickle=False).shape,
            (1, 128),
        )

    def test_door_relocks_automatically(self):
        self.feed(ken(self.ken_id), config.GRANT_MIN_VOTES)
        self.assertEqual(self.door.state, OPEN)
        time.sleep(0.5)
        self.assertEqual(self.door.state, LOCKED)

    def test_one_frame_is_not_enough(self):
        d = self.feed(ken(self.ken_id), 1)
        self.assertIsNone(d)
        self.assertEqual(self.door.state, LOCKED)

    def test_unknown_face_denied_with_snapshot(self):
        d = self.feed(UNKNOWN_FACE, config.DENY_MIN_VOTES)
        self.assertEqual(d.event, EVENT_DENIED)
        self.assertEqual(self.door.state, LOCKED)
        self.assertTrue(Path(d.snapshot).exists())
        self.assertEqual(len(self.storage.recent_events(EVENT_DENIED)), 1)

    def test_uncertain_non_match_is_denied_and_alerted(self):
        alerts = []
        self.sys.alert_callback = alerts.append

        decision = self.feed(UNCERTAIN_FACE, config.DENY_MIN_VOTES)

        self.assertEqual(decision.event, EVENT_DENIED)
        self.assertTrue(decision.snapshot)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["event"], EVENT_DENIED)
        self.assertEqual(len(self.storage.recent_events(EVENT_DENIED)), 1)
        self.assertEqual(self.storage.recent_events(EVENT_REVIEW), [])
        self.assertTrue(Path(decision.snapshot).exists())

    def test_uncertain_non_match_alerts_once_until_it_leaves(self):
        alerts = []
        self.sys.alert_callback = alerts.append

        self.feed(UNCERTAIN_FACE, config.DENY_MIN_VOTES)
        self.feed(UNCERTAIN_FACE, config.DECISION_WINDOW * 2)

        self.assertEqual(len(self.storage.recent_events(EVENT_DENIED)), 1)
        self.assertEqual(len(alerts), 1)

        self.feed(None, 3)
        self.clock.t += config.DECISION_COOLDOWN_S + 0.1
        self.feed(UNCERTAIN_FACE, config.DENY_MIN_VOTES)
        self.assertEqual(len(self.storage.recent_events(EVENT_DENIED)), 2)
        self.assertEqual(len(alerts), 2)

    def test_expired_snapshot_is_removed_but_event_time_remains(self):
        snapshot = Path(self.storage.save_snapshot(FRAME))
        event = self.storage.log_event(
            EVENT_DENIED, None, "Unknown person confirmed", 0.1, str(snapshot))
        old_time = time.time() - (config.SNAPSHOT_RETENTION_MINUTES * 60 + 1)
        os.utime(snapshot, (old_time, old_time))

        self.assertEqual(self.storage.expire_snapshots(), 1)

        row = self.storage.recent_events(EVENT_DENIED)[0]
        self.assertEqual(row["ts"], event["timestamp"])
        self.assertIsNone(row["snapshot"])
        self.assertFalse(snapshot.exists())
        self.assertEqual(self.storage.recent_events(EVENT_DENIED)[0]["ts"],
                         self.storage.dashboard_stats()["recent_denials"][0]["ts"])
        self.assertNotIn(str(snapshot), (self.tmp / "log.csv").read_text())

    def test_clear_events_keeps_employees_and_resets_csv(self):
        self.storage.log_event(EVENT_GRANTED, self.ken_id, "Ken", 40.0)

        self.storage.clear_events()

        self.assertEqual(self.storage.recent_events(), [])
        self.assertEqual(self.storage.dashboard_stats()["granted"], 0)
        self.assertEqual(self.storage.employees(), {self.ken_id: "Ken"})
        self.assertEqual((self.tmp / "log.csv").read_text().strip(),
                         "timestamp,event,employee_id,name,score,snapshot")

    def test_denial_invokes_alert_callback(self):
        alerts = []
        self.sys.alert_callback = alerts.append
        self.feed(UNKNOWN_FACE, config.DENY_MIN_VOTES)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["event"], EVENT_DENIED)
        self.assertTrue(Path(alerts[0]["snapshot"]).exists())

    def test_confirmed_unknown_alerts_once_until_person_leaves(self):
        alerts = []
        self.sys.alert_callback = alerts.append

        self.feed(UNKNOWN_FACE, config.DENY_MIN_VOTES)
        self.feed(UNKNOWN_FACE, config.DECISION_WINDOW * 2)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(len(self.storage.recent_events(EVENT_DENIED)), 1)

        self.feed(None, 3)
        self.clock.t += config.DECISION_COOLDOWN_S + 0.1
        self.feed(UNKNOWN_FACE, config.DENY_MIN_VOTES)
        self.assertEqual(len(alerts), 2)

    def test_flipping_recognition_fails_verification(self):
        self.engine.next = []
        decision = None
        for i in range(config.VERIFY_MAX_FRAMES):
            self.engine.next = [ken(self.ken_id) if i % 2 else UNKNOWN_FACE]
            out = self.sys.process_frame(FRAME)
            decision = out.decision or decision
            self.clock.t += 0.05
        self.assertIsNone(decision)
        self.assertEqual(self.storage.recent_events(EVENT_DENIED), [])
        self.assertEqual(self.door.state, LOCKED)

    def test_cooldown_and_no_duplicate_log(self):
        self.feed(ken(self.ken_id), config.GRANT_MIN_VOTES)
        # Still standing in front of the camera during cooldown: no new decision
        self.assertIsNone(self.feed(ken(self.ken_id), 10))
        # After cooldown, granted again but not logged twice within relog window
        self.clock.t += config.DECISION_COOLDOWN_S
        d = self.feed(ken(self.ken_id), config.GRANT_MIN_VOTES)
        self.assertEqual(d.event, EVENT_GRANTED)
        self.assertFalse(d.logged)
        self.assertEqual(len(self.storage.recent_events(EVENT_GRANTED)), 1)

    def test_person_change_still_decides_correctly(self):
        # Stranger frames followed by Ken: sliding window lets Ken through
        self.feed(UNKNOWN_FACE, 3)
        d = self.feed(ken(self.ken_id), config.GRANT_MIN_VOTES)
        self.assertEqual(d.event, EVENT_GRANTED)

    def test_walking_away_resets_votes(self):
        self.feed(ken(self.ken_id), config.GRANT_MIN_VOTES - 1)
        self.feed(None, 3)
        self.assertIsNone(self.feed(ken(self.ken_id), 1))
        self.assertEqual(self.door.state, LOCKED)



class LivenessTests(LogicTests):
    """Same fixtures, blink check switched on."""
    LIVENESS = True

    # the parent's grant tests assume no blink is needed; skip them here
    test_known_face_grants_and_opens_door = None
    test_door_relocks_automatically = None
    test_cooldown_and_no_duplicate_log = None
    test_person_change_still_decides_correctly = None

    def setUp(self):
        super().setUp()
        config.HEAD_MOVEMENT_REQUIRED = False

    def tearDown(self):
        config.HEAD_MOVEMENT_REQUIRED = True
        super().tearDown()

    def blink(self):
        self.eyes.open = False
        self.feed(ken(self.ken_id), 2)
        self.eyes.open = True

    def test_photo_that_never_blinks_is_refused(self):
        alerts = []
        self.sys.alert_callback = alerts.append
        self.eyes.open = True
        d = self.feed(ken(self.ken_id), config.GRANT_MIN_VOTES)
        self.assertIsNone(d)                       # waiting for a blink
        self.assertEqual(self.door.state, LOCKED)
        frames = int(config.LIVENESS_TIMEOUT_S / 0.05) + 2
        d = self.feed(ken(self.ken_id), frames)
        self.assertEqual(d.event, EVENT_REVIEW)
        self.assertIn("no blink", d.name)
        self.assertEqual(self.door.state, LOCKED)
        self.assertIsNone(d.snapshot)
        self.assertEqual(self.storage.recent_events(EVENT_DENIED), [])
        self.assertEqual(alerts, [])

    def test_blink_then_granted(self):
        self.feed(ken(self.ken_id), 3)             # eyes open
        self.assertEqual(self.door.state, LOCKED)
        self.blink()
        d = self.feed(ken(self.ken_id), 2)
        self.assertEqual(d.event, EVENT_GRANTED)
        self.assertEqual(self.door.state, OPEN)

    def test_blink_while_waiting_grants(self):
        self.feed(ken(self.ken_id), config.GRANT_MIN_VOTES + 3)
        self.assertEqual(self.door.state, LOCKED)
        self.blink()
        d = self.feed(ken(self.ken_id), 1)
        self.assertEqual(d.event, EVENT_GRANTED)

    def test_eyes_closed_too_long_is_not_a_blink(self):
        self.feed(ken(self.ken_id), 3)
        self.eyes.open = False
        self.feed(ken(self.ken_id), config.BLINK_MAX_CLOSED_FRAMES + 3)
        self.eyes.open = True
        self.feed(ken(self.ken_id), 3)
        self.assertEqual(self.door.state, LOCKED)

    def test_blink_does_not_carry_over_to_next_person(self):
        self.feed(ken(self.ken_id), 3)
        self.blink()
        self.feed(ken(self.ken_id), 2)
        self.assertEqual(self.door.state, OPEN)
        self.door.lock()
        self.clock.t += config.DECISION_COOLDOWN_S + 1
        self.feed(None, 3)                          # person leaves
        d = self.feed(ken(self.ken_id), config.GRANT_MIN_VOTES + 2)
        self.assertIsNone(d)                        # new visit needs a new blink
        self.assertEqual(self.door.state, LOCKED)


class HeadMovementTests(unittest.TestCase):
    def test_large_face_movement_is_detected(self):
        tracker = HeadMovementTracker(min_movement_px=18)
        self.assertFalse(tracker.update((10, 10, 100, 100), 100.0))
        self.assertTrue(tracker.update((40, 10, 100, 100), 100.1))
        self.assertTrue(tracker.movement_since(100.0))

    def test_small_face_movement_is_not_detected(self):
        tracker = HeadMovementTracker(min_movement_px=18)
        tracker.update((10, 10, 100, 100), 100.0)
        self.assertFalse(tracker.update((15, 10, 100, 100), 100.1))
        self.assertFalse(tracker.movement_since(100.0))


if __name__ == "__main__":
    unittest.main()
