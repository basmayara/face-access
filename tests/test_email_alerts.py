"""Tests for durable retry of denied-access email alerts."""
import os
import smtplib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from email_alerts import (  # noqa: E402
    _AlertOutbox,
    get_email_status,
    send_alert,
    send_test_email,
)


class AlertOutboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "outbox.sqlite3"
        self.outbox = _AlertOutbox(self.path)
        self.event = {
            "event": "DENIED",
            "timestamp": "2026-12-16 12:00:00",
            "name": "Unknown",
            "score": None,
            "snapshot": None,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_pending_alert_survives_outbox_reopen(self):
        self.outbox.enqueue(self.event)

        pending = _AlertOutbox(self.path).next_due(0)

        self.assertEqual(pending, (1, self.event))

    def test_failed_alert_is_deferred_then_can_be_retried(self):
        self.outbox.enqueue(self.event)

        first = self.outbox.next_due(100)
        self.outbox.defer(first[0], 100)

        self.assertIsNone(self.outbox.next_due(159))
        self.assertEqual(self.outbox.next_due(160), first)

    def test_sent_alert_is_removed(self):
        self.outbox.enqueue(self.event)
        alert_id, _ = self.outbox.next_due(100)

        self.outbox.sent(alert_id)

        self.assertIsNone(self.outbox.next_due(100))

    def test_test_email_falls_back_to_ssl_when_starttls_disconnects(self):
        starttls_server = MagicMock()
        starttls_server.__enter__.return_value = starttls_server
        starttls_server.starttls.side_effect = smtplib.SMTPServerDisconnected(
            "connection unexpectedly closed")
        ssl_server = MagicMock()
        ssl_server.__enter__.return_value = ssl_server

        with patch.dict(os.environ, {}, clear=True), \
                patch("email_alerts.smtplib.SMTP", return_value=starttls_server) as smtp, \
                patch("email_alerts.smtplib.SMTP_SSL", return_value=ssl_server) as smtp_ssl:
            send_test_email("abcdefghijklmnop")

        smtp.assert_called_once_with("smtp.gmail.com", 587, timeout=15)
        smtp_ssl.assert_called_once_with("smtp.gmail.com", 465, timeout=15)
        ssl_server.send_message.assert_called_once()

    def test_alert_email_is_text_only_and_does_not_attach_snapshot(self):
        captured = []

        def capture_message(message, _password):
            captured.append(message)

        with patch.dict(os.environ, {"SMTP_PASSWORD": "abcdefghijklmnop"}), \
                patch("email_alerts._send_smtp_message", side_effect=capture_message):
            self.assertTrue(send_alert({
                "event": "DENIED",
                "timestamp": "now",
                "name": "Unknown person",
                "score": 0.1,
                "snapshot": "C:\\private\\face.jpg",
            }))

        self.assertEqual(len(captured), 1)
        self.assertFalse(captured[0].is_multipart())
        self.assertNotIn("private", captured[0].get_content())

    def test_test_email_rejects_non_app_password(self):
        with self.assertRaisesRegex(ValueError, "16 letters"):
            send_test_email("not-the-app-password")

    def test_test_email_failure_is_visible_as_unverified(self):
        with patch("email_alerts._send_smtp_message",
                   side_effect=OSError("network unavailable")):
            with self.assertRaisesRegex(OSError, "network unavailable"):
                send_test_email("abcdefghijklmnop")

        status = get_email_status()
        self.assertFalse(status["verified"])
        self.assertEqual(status["last_result"], "Test failed")
        self.assertIn("network unavailable", status["last_error"])

    def test_alert_delivery_failure_is_visible_for_retry(self):
        with patch.dict(os.environ, {"SMTP_PASSWORD": "abcdefghijklmnop"}), \
                patch("email_alerts._send_smtp_message",
                      side_effect=OSError("server unreachable")):
            self.assertFalse(send_alert(self.event))

        status = get_email_status()
        self.assertEqual(status["last_result"], "Alert delivery failed; will retry")
        self.assertIn("server unreachable", status["last_error"])


if __name__ == "__main__":
    unittest.main()
