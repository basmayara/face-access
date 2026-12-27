"""Send denial alerts by email using an SMTP server."""
from __future__ import annotations

import json
import os
import sqlite3
import smtplib
import threading
import time
from contextlib import contextmanager
from email.message import EmailMessage
from pathlib import Path

import config


class _AlertOutbox:
    """Persist denied-access alerts so temporary email outages do not lose them."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS pending_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    payload TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    retry_after REAL NOT NULL DEFAULT 0
                )
            """)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=30)
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def enqueue(self, event: dict) -> None:
        payload = json.dumps(event)
        with self._connect() as db:
            db.execute("INSERT INTO pending_alerts (payload) VALUES (?)", (payload,))

    def next_due(self, now: float) -> tuple[int, dict] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT id, payload FROM pending_alerts "
                "WHERE retry_after <= ? ORDER BY id LIMIT 1", (now,)
            ).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def sent(self, alert_id: int) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM pending_alerts WHERE id = ?", (alert_id,))

    def defer(self, alert_id: int, now: float) -> None:
        with self._connect() as db:
            row = db.execute(
                "SELECT attempts FROM pending_alerts WHERE id = ?", (alert_id,)
            ).fetchone()
            if row is None:
                return
            attempts = row[0] + 1
            delay = min(3600, 30 * 2 ** min(attempts, 7))
            db.execute(
                "UPDATE pending_alerts SET attempts = ?, retry_after = ? WHERE id = ?",
                (attempts, now + delay, alert_id),
            )

    def retry_pending_now(self) -> None:
        with self._connect() as db:
            db.execute("UPDATE pending_alerts SET retry_after = 0")


_outbox_lock = threading.Lock()
_outbox: _AlertOutbox | None = None
_worker_started = False
_wake_worker = threading.Event()
_status_lock = threading.Lock()
_email_status = {
    "verified": False,
    "last_attempt": None,
    "last_result": "Not verified",
    "last_error": "",
}


def _record_email_status(result: str, error: str = "", verified=None) -> None:
    with _status_lock:
        _email_status["last_attempt"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _email_status["last_result"] = result
        _email_status["last_error"] = error
        if verified is not None:
            _email_status["verified"] = verified


def get_email_status() -> dict:
    with _status_lock:
        return dict(_email_status)


def _get_outbox() -> _AlertOutbox:
    global _outbox
    with _outbox_lock:
        if _outbox is None:
            _outbox = _AlertOutbox(config.DATA_DIR / "email_outbox.sqlite3")
        return _outbox


def _send_smtp_message(msg: EmailMessage, password: str) -> None:
    host = os.getenv("SMTP_HOST", config.SMTP_HOST)
    port = int(os.getenv("SMTP_PORT", str(config.SMTP_PORT)))
    user = os.getenv("SMTP_USER", config.SMTP_USER)

    def send_starttls(smtp_port: int) -> None:
        with smtplib.SMTP(host, smtp_port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(user, password)
            server.send_message(msg)

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            server.login(user, password)
            server.send_message(msg)
        return
    try:
        send_starttls(port)
    except (OSError, smtplib.SMTPServerDisconnected) as starttls_error:
        if host != "smtp.gmail.com" or port != 587:
            raise
        try:
            with smtplib.SMTP_SSL(host, 465, timeout=15) as server:
                server.login(user, password)
                server.send_message(msg)
        except (OSError, smtplib.SMTPException) as ssl_error:
            raise ConnectionError(
                f"SMTP on port 587 failed ({starttls_error}); "
                f"SSL on port 465 also failed ({ssl_error})"
            ) from ssl_error


def send_test_email(password: str) -> None:
    clean_password = password.replace(" ", "").strip()
    if len(clean_password) != 16 or not clean_password.isalpha():
        raise ValueError("A Gmail App Password must be 16 letters.")
    msg = EmailMessage()
    msg["From"] = os.getenv("SMTP_USER", config.SMTP_USER)
    msg["To"] = os.getenv("ALERT_EMAIL", config.ALERT_EMAIL)
    msg["Subject"] = "Face access email test"
    msg.set_content(
        "This test confirms that the face access app can send email alerts."
    )
    try:
        _send_smtp_message(msg, clean_password)
    except (OSError, smtplib.SMTPException) as exc:
        _record_email_status("Test failed", str(exc), verified=False)
        raise
    _record_email_status("Test email sent", verified=True)


def send_alert(event: dict) -> bool:
    password = os.getenv("SMTP_PASSWORD", "").replace(" ", "").strip()
    if not password:
        message = "SMTP_PASSWORD is not set in this app process."
        _record_email_status("Alert delivery failed; will retry", message,
                             verified=False)
        print(f"Email alert skipped: {message}")
        return False

    recipient = os.getenv("ALERT_EMAIL", config.ALERT_EMAIL)
    try:
        msg = EmailMessage()
        msg["From"] = os.getenv("SMTP_USER", config.SMTP_USER)
        msg["To"] = recipient
        msg["Subject"] = "Access alert: unregistered person confirmed"
        msg.set_content(
            "The access system confirmed a face that does not match an "
            "enrolled employee.\n\n"
            f"Time: {event['timestamp']}\n"
            f"Reason: {event['name']}\n"
            f"Score: {event['score']}\n"
            "No face image is attached. The event time remains in the dashboard "
            "history; its dashboard image is automatically removed after "
            f"{config.SNAPSHOT_RETENTION_MINUTES} minutes.\n"
        )

        _send_smtp_message(msg, password)
        _record_email_status("Alert email sent", verified=True)
        print(f"Denial alert email sent to {recipient}.")
        return True
    except (OSError, ValueError, KeyError, smtplib.SMTPException) as exc:
        _record_email_status("Alert delivery failed; will retry", str(exc))
        print(f"Could not send denial alert email to {recipient}: {exc}")
        return False


def _deliver_pending_alerts() -> None:
    outbox = _get_outbox()
    while True:
        item = outbox.next_due(time.time())
        if item is None:
            _wake_worker.wait(10)
            _wake_worker.clear()
            continue
        alert_id, event = item
        if send_alert(event):
            outbox.sent(alert_id)
        else:
            outbox.defer(alert_id, time.time())


def send_alert_async(event: dict) -> None:
    global _worker_started
    outbox = _get_outbox()
    outbox.enqueue(event)
    with _outbox_lock:
        if not _worker_started:
            worker = threading.Thread(
                target=_deliver_pending_alerts,
                name="access-email-alerts",
                daemon=True,
            )
            worker.start()
            _worker_started = True
    _wake_worker.set()
    print(f"Sending denial alert email to "
          f"{os.getenv('ALERT_EMAIL', config.ALERT_EMAIL)}...")


def notify_email_credentials_updated() -> None:
    _get_outbox().retry_pending_now()
    _wake_worker.set()
