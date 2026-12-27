"""Employees and access/alert events in SQLite, mirrored to a CSV log."""
from __future__ import annotations

import csv
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

import config

EVENT_GRANTED = "GRANTED"
EVENT_DENIED = "DENIED"
EVENT_REVIEW = "REVIEW"
EVENT_REMOTE_UNLOCK = "REMOTE_UNLOCK"

CSV_FIELDS = ["timestamp", "event", "employee_id", "name", "score", "snapshot"]
_CSV_LOCK = threading.Lock()


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip()).strip("-") or "employee"


class Storage:
    def __init__(self, db_path: Path = config.DB_PATH,
                 employees_dir: Path = config.EMPLOYEES_DIR,
                 snapshots_dir: Path = config.SNAPSHOTS_DIR,
                 csv_path: Path = config.CSV_LOG_PATH):
        self.employees_dir = Path(employees_dir)
        self.snapshots_dir = Path(snapshots_dir)
        self.csv_path = Path(csv_path)
        for d in (Path(db_path).parent, self.employees_dir, self.snapshots_dir,
                  self.csv_path.parent):
            d.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS employees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                event TEXT NOT NULL,
                employee_id INTEGER,
                name TEXT,
                score REAL,
                snapshot TEXT
            );
        """)
        self.db.commit()

    # ------------------------------------------------------------ employees
    def employees(self) -> dict[int, str]:
        with self._lock:
            rows = self.db.execute("SELECT id, name FROM employees ORDER BY name")
            return {r["id"]: r["name"] for r in rows}

    def get_or_create_employee(self, name: str) -> int:
        name = name.strip()
        if not name:
            raise ValueError("Employee name cannot be empty")
        with self._lock:
            row = self.db.execute("SELECT id FROM employees WHERE name = ?",
                                  (name,)).fetchone()
            if row:
                return row["id"]
            cur = self.db.execute(
                "INSERT INTO employees (name, created_at) VALUES (?, ?)",
                (name, datetime.now().isoformat(timespec="seconds")))
            self.db.commit()
            return cur.lastrowid

    def employee_dir(self, emp_id: int, name: str) -> Path:
        d = self.employees_dir / f"{emp_id}_{_safe(name)}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save_samples(self, emp_id: int, name: str, samples: list[np.ndarray]) -> int:
        d = self.employee_dir(emp_id, name)
        start = len(list(d.glob("*.png")))
        for i, img in enumerate(samples):
            path = d / f"{start + i:04d}.png"
            if not cv2.imwrite(str(path), img):
                raise OSError(f"Could not save employee sample to {path}.")
        return len(samples)

    def save_face_templates(self, emp_id: int, name: str,
                            templates: list[np.ndarray]) -> int:
        features = np.asarray(templates, dtype=np.float32)
        if features.ndim != 2 or features.shape[1] != 128 \
                or not len(features) or not np.isfinite(features).all():
            raise ValueError("SFace templates must be finite 128-value vectors.")
        folder = self.employee_dir(emp_id, name)
        feature_path = folder / "sface_features.npy"
        if feature_path.is_file():
            existing = np.load(feature_path, allow_pickle=False)
            if existing.ndim != 2 or existing.shape[1] != 128 \
                    or not np.isfinite(existing).all():
                raise ValueError(f"Invalid SFace templates in {feature_path}.")
            features = np.concatenate((existing.astype(np.float32, copy=False),
                                       features), axis=0)
        temporary_path = folder / "sface_features.tmp"
        try:
            with temporary_path.open("wb") as output:
                np.save(output, features, allow_pickle=False)
            temporary_path.replace(feature_path)
        finally:
            temporary_path.unlink(missing_ok=True)
        for image_path in folder.glob("*.png"):
            image_path.unlink()
        return len(features)

    def sample_count(self, emp_id: int) -> int:
        count = 0
        for folder in self.employees_dir.glob(f"{emp_id}_*"):
            feature_path = folder / "sface_features.npy"
            if feature_path.is_file():
                features = np.load(feature_path, allow_pickle=False)
                if features.ndim != 2 or features.shape[1] != 128:
                    raise ValueError(f"Invalid SFace templates in {feature_path}.")
                count += len(features)
            else:
                count += len(list(folder.glob("*.png")))
        return count

    def delete_employee(self, emp_id: int):
        with self._lock:
            try:
                self.db.execute("DELETE FROM employees WHERE id = ?", (emp_id,))
                for folder in self.employees_dir.glob(f"{emp_id}_*"):
                    shutil.rmtree(folder)
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

    # ------------------------------------------------------------ events
    def log_event(self, event: str, employee_id: int | None, name: str,
                  score: float | None, snapshot: str | None = None) -> dict:
        row = {
            "timestamp": datetime.now().isoformat(sep=" ", timespec="seconds"),
            "event": event,
            "employee_id": employee_id,
            "name": name,
            "score": None if score is None or score == float("inf")
                     else round(float(score), 3),
            "snapshot": snapshot,
        }
        with self._lock:
            self.db.execute(
                "INSERT INTO events (ts, event, employee_id, name, score, snapshot) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (row["timestamp"], event, employee_id, name, row["score"], snapshot))
            self.db.commit()
            with _CSV_LOCK:
                new_file = not self.csv_path.exists()
                with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
                    if new_file:
                        w.writeheader()
                    w.writerow(row)
        return row

    def recent_events(self, event: str | None = None,
                      limit: int = config.LOG_ROWS_SHOWN) -> list[dict]:
        q = "SELECT ts, event, employee_id, name, score, snapshot FROM events"
        args: tuple = ()
        if event:
            q += " WHERE event = ?"
            args = (event,)
        q += " ORDER BY id DESC LIMIT ?"
        with self._lock:
            return [dict(r) for r in self.db.execute(q, args + (limit,))]

    def expire_snapshots(self, now: float | None = None) -> int:
        cutoff = (time.time() if now is None else now) - \
            config.SNAPSHOT_RETENTION_MINUTES * 60
        snapshot_root = self.snapshots_dir.resolve()
        expired_paths = set()
        expired_count = 0
        with self._lock:
            rows = self.db.execute(
                "SELECT id, snapshot FROM events WHERE snapshot IS NOT NULL"
            ).fetchall()
            for row in rows:
                path = Path(row["snapshot"])
                try:
                    is_managed = path.resolve().parent == snapshot_root \
                        and path.name.startswith("alert_") \
                        and path.suffix.lower() == ".jpg"
                    expired = not path.is_file() or path.stat().st_mtime <= cutoff
                except OSError:
                    is_managed = False
                    expired = True
                if expired:
                    if is_managed and path.is_file():
                        path.unlink()
                    expired_paths.add(row["id"])
                    expired_count += 1
            if expired_paths:
                self.db.executemany(
                    "UPDATE events SET snapshot = NULL WHERE id = ?",
                    ((event_id,) for event_id in expired_paths),
                )
                self.db.commit()
                self._rewrite_csv_locked()

        for path in self.snapshots_dir.glob("alert_*.jpg"):
            try:
                if path.is_file() and path.stat().st_mtime <= cutoff:
                    path.unlink()
            except OSError:
                raise
        return expired_count

    def _rewrite_csv_locked(self) -> None:
        rows = self.db.execute(
            "SELECT ts, event, employee_id, name, score, snapshot "
            "FROM events ORDER BY id"
        ).fetchall()
        with _CSV_LOCK:
            with open(self.csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
                writer.writeheader()
                for row in rows:
                    values = dict(row)
                    values["timestamp"] = values.pop("ts")
                    writer.writerow(values)

    def clear_events(self) -> int:
        with self._lock:
            deleted = self.db.execute("DELETE FROM events").rowcount
            self.db.commit()
            with _CSV_LOCK:
                with open(self.csv_path, "w", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerow(CSV_FIELDS)
            return deleted

    def save_snapshot(self, frame: np.ndarray, box=None, label="UNKNOWN") -> str:
        img = frame.copy()
        if box is not None:
            x, y, w, h = box
            cv2.rectangle(img, (x, y), (x + w, y + h), (0, 0, 255), 2)
            cv2.putText(img, label, (x, max(20, y - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        path = self.snapshots_dir / f"alert_{stamp}.jpg"
        if not cv2.imwrite(str(path), img):
            raise OSError(f"Could not save alert snapshot to {path}.")
        return str(path)

    def dashboard_stats(self) -> dict:
        self.expire_snapshots()
        with self._lock:
            granted = self.db.execute(
                "SELECT COUNT(*) FROM events WHERE event = ?", (EVENT_GRANTED,)
            ).fetchone()[0]
            denied = self.db.execute(
                "SELECT COUNT(*) FROM events WHERE event = ?", (EVENT_DENIED,)
            ).fetchone()[0]
            employees = self.db.execute(
                "SELECT COUNT(*) FROM employees"
            ).fetchone()[0]
            recent_denials = self.db.execute(
                "SELECT ts, name, snapshot FROM events "
                "WHERE event = ? ORDER BY id DESC LIMIT 10",
                (EVENT_DENIED,),
            ).fetchall()
        return {
            "granted": granted,
            "denied": denied,
            "employees": employees,
            "recent_denials": [dict(r) for r in recent_denials],
        }

    def purge_old_data(self) -> dict:
        now = datetime.now()
        from datetime import timedelta
        event_cutoff = (now - timedelta(days=config.EVENT_RETENTION_DAYS)).isoformat(sep=" ")
        deleted_events = 0
        deleted_snapshots = self.expire_snapshots()
        with self._lock:
            cur = self.db.execute("DELETE FROM events WHERE ts < ?", (event_cutoff,))
            deleted_events = cur.rowcount
            self.db.commit()
            if deleted_events:
                self._rewrite_csv_locked()
        return {"events": deleted_events, "snapshots": deleted_snapshots}

    def close(self):
        self.db.close()
