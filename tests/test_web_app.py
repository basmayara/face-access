import base64
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from door import DoorController, OPEN  # noqa: E402
from storage import EVENT_REMOTE_UNLOCK, EVENT_REVIEW, Storage  # noqa: E402
import web_app  # noqa: E402


class WebDashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.storage = Storage(self.tmp / "db.sqlite", self.tmp / "employees",
                               self.tmp / "alerts", self.tmp / "events.csv")
        self.door = DoorController()
        self.system = SimpleNamespace(
            storage=self.storage,
            door=self.door,
            engine=SimpleNamespace(stores_face_images=False),
        )
        web_app.configure_dashboard("demo-admin", "test-password", self.system, None)
        self.client = TestClient(web_app.app)

    def _sample_photo(self):
        ok, encoded = web_app.cv2.imencode(
            ".jpg", web_app.np.full((80, 80, 3), 127, dtype=web_app.np.uint8))
        self.assertTrue(ok)
        return "data:image/jpeg;base64," + base64.b64encode(
            encoded.tobytes()).decode("ascii")

    def tearDown(self):
        self.door.lock()
        web_app.configure_dashboard("admin", "test-password-reset", None, None)
        self.storage.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dashboard_shows_camera_and_separate_camera_page_still_works(self):
        self.assertEqual(self.client.get("/").status_code, 401)

        response = self.client.get("/", auth=("demo-admin", "test-password"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("Recent activity", response.text)
        self.assertIn("/api/camera.mjpg", response.text)
        self.assertIn("Add an employee", response.text)
        self.assertIn("Add employee using this camera", response.text)
        self.assertIn("Capture photo", response.text)
        self.assertNotIn("employee-photos", response.text)
        self.assertNotIn("Mobile URL", response.text)
        self.assertEqual(self.client.get("/camera").status_code, 401)
        camera = self.client.get("/camera", auth=("demo-admin", "test-password"))
        self.assertEqual(camera.status_code, 200)
        self.assertIn("/api/camera.mjpg", camera.text)
        self.assertIn("Recent activity", response.text)

    def test_dashboard_events_include_uncertain_face_review_items(self):
        self.storage.log_event(
            EVENT_REVIEW, None, "Unknown face - recognition uncertain", 0.38)

        response = self.client.get(
            "/api/events", auth=("demo-admin", "test-password"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["event"], EVENT_REVIEW)
        self.assertIn("Unknown face", response.json()[0]["name"])

    def test_dashboard_enrolls_employee_from_valid_single_face_photo(self):
        class FakeWorker:
            def register_images(self, name, images):
                self.name = name
                self.images = images
                return 17, len(images)

        worker = FakeWorker()
        web_app.configure_dashboard("demo-admin", "test-password", self.system, worker)
        photo = self._sample_photo()

        response = self.client.post(
            "/api/employees",
            auth=("demo-admin", "test-password"),
            headers={"Origin": "http://testserver"},
            json={"name": "New Employee", "images": [photo], "consent": True},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            "id": 17, "name": "New Employee", "samples": 1})
        self.assertEqual(worker.name, "New Employee")
        self.assertEqual(len(worker.images), 1)

    def test_dashboard_bounds_streamed_enrollment_body_without_content_length(self):
        auth = ("demo-admin", "test-password")
        headers = {
            "Origin": "http://testserver",
            "Content-Type": "application/json",
        }

        with patch.object(web_app, "_MAX_EMPLOYEE_UPLOAD_BYTES", 32):
            response = self.client.post(
                "/api/employees", auth=auth, headers=headers,
                content=iter([b" " * 33]))

        self.assertEqual(response.status_code, 413)

    def test_dashboard_enrollment_requires_consent_and_rejects_duplicate_name(self):
        auth = ("demo-admin", "test-password")
        headers = {"Origin": "http://testserver"}
        missing_consent = self.client.post(
            "/api/employees", auth=auth, headers=headers,
            json={"name": "Ada", "images": [self._sample_photo()], "consent": False})
        self.assertEqual(missing_consent.status_code, 422)

        self.storage.get_or_create_employee("Ada")
        duplicate = self.client.post(
            "/api/employees", auth=auth, headers=headers,
            json={"name": "ada", "images": [self._sample_photo()], "consent": True})
        self.assertEqual(duplicate.status_code, 409)

    def test_dashboard_blocks_enrollment_when_engine_would_save_face_images(self):
        self.system.engine.stores_face_images = True

        response = self.client.post(
            "/api/employees",
            auth=("demo-admin", "test-password"),
            headers={"Origin": "http://testserver"},
            json={"name": "Image-free profile", "images": [self._sample_photo()],
                  "consent": True},
        )

        self.assertEqual(response.status_code, 409)
        self.assertIn("requires SFace", response.json()["detail"])
        self.assertEqual(self.storage.employees(), {})

    def test_dashboard_exposes_email_verification_state(self):
        response = self.client.get(
            "/api/email-status", auth=("demo-admin", "test-password"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("verified", response.json())

    def test_camera_status_explains_black_frames(self):
        worker = SimpleNamespace(
            is_alive=lambda: True,
            web_frame=lambda: (web_app.np.zeros((32, 32, 3), dtype=web_app.np.uint8), None),
        )
        web_app.configure_dashboard("demo-admin", "test-password", self.system, worker)

        response = self.client.get(
            "/api/camera-status", auth=("demo-admin", "test-password"))

        self.assertFalse(response.json()["available"])
        self.assertIn("black frame", response.json()["message"])

    def test_remote_unlock_requires_same_origin_and_logs_action(self):
        auth = ("demo-admin", "test-password")
        denied = self.client.post(
            "/api/door/unlock", auth=auth, headers={"Origin": "https://evil.example"})
        self.assertEqual(denied.status_code, 403)
        self.assertNotEqual(self.door.state, OPEN)

        allowed = self.client.post(
            "/api/door/unlock", auth=auth, headers={"Origin": "http://testserver"})

        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(self.door.state, OPEN)
        self.assertEqual(self.storage.recent_events(EVENT_REMOTE_UNLOCK)[0]["name"],
                         "Remote dashboard user")


if __name__ == "__main__":
    unittest.main()
