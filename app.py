"""Face recognition door access control: Tkinter front end.

Run:  python app.py                 (default webcam)
      python app.py --camera 1      (another webcam)
      python app.py --source clip.mp4 | --source folder_of_photos/
      python app.py --engine lbph   (force an engine)

All camera reading and face processing happens on one worker thread; the UI
thread only draws what the worker hands it. Tk is never touched off the UI
thread.
"""
from __future__ import annotations

import argparse
from concurrent.futures import Future
import os
import platform
import queue
import secrets
import smtplib
import socket
import subprocess
import threading
import time
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import cv2
from PIL import Image, ImageTk

import config
from access_system import AccessSystem
from alerts import sound_alarm, sound_ok
from door import DoorController
from email_alerts import (get_email_status, notify_email_credentials_updated,
                          send_alert_async, send_test_email)
from face_engine import create_engine
from secret_store import (clean_app_password, load_into_environment,
                          save_password)
from storage import (EVENT_DENIED, EVENT_GRANTED, EVENT_REMOTE_UNLOCK,
                     EVENT_REVIEW, Storage)
from web_app import configure_dashboard

GREEN = "#1e9e4a"
RED = "#d62828"
GREY = "#3a3a3a"
ORANGE = "#d9822b"
DARK = "#161616"
from config import IMAGE_EXT


# ======================================================================= source
class FrameSource:
    """Webcam index, video file (loops) or a folder of photos (slideshow)."""

    def __init__(self, source):
        self.images: list[Path] = []
        self.cap = None
        self.idx = 0
        self._last_switch = 0.0
        if isinstance(source, str) and Path(source).is_dir():
            self.images = sorted(p for p in Path(source).iterdir()
                                 if p.suffix.lower() in IMAGE_EXT)
            if not self.images:
                raise RuntimeError(f"No images in {source}")
        else:
            backend = cv2.CAP_DSHOW if (platform.system() == "Windows"
                                        and isinstance(source, int)) else cv2.CAP_ANY
            self.cap = cv2.VideoCapture(source, backend)
            if isinstance(source, int):
                self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, config.FRAME_WIDTH)
                self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, config.FRAME_HEIGHT)
            if not self.cap.isOpened():
                raise RuntimeError(f"Could not open camera/video: {source}")
        self.is_file = isinstance(source, str) and self.cap is not None

    def read(self):
        if self.images:
            # Each photo is shown for 1.5 s, which is enough frames to decide.
            if time.monotonic() - self._last_switch > 1.5:
                self.idx = (self.idx + 1) % len(self.images)
                self._last_switch = time.monotonic()
            time.sleep(0.05)
            img = cv2.imread(str(self.images[self.idx]))
            return img is not None, img
        ok, frame = self.cap.read()
        if not ok and self.is_file:                 # loop video files
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self.cap.read()
        if ok and self.is_file:
            time.sleep(1 / 25)
        return ok, frame

    def release(self):
        if self.cap is not None:
            self.cap.release()


# ======================================================================= worker
class Worker(threading.Thread):
    """Owns the camera and the AccessSystem. Talks to the UI via queues."""

    def __init__(self, system: AccessSystem, source):
        super().__init__(daemon=True)
        self.system = system
        self.source_arg = source
        self.source: FrameSource | None = None
        self.out: queue.Queue = queue.Queue()      # worker -> UI
        self.commands: queue.Queue = queue.Queue() # UI -> worker
        self.running = True
        self.enroll_name: str | None = None
        self.enroll_frames: list = []
        self._last_enroll = 0.0
        self._last_snapshot_cleanup = 0.0
        self._web_lock = threading.Lock()
        self._web_frame = None
        self._web_outcome = None

    def run(self):
        try:
            self.source = FrameSource(self.source_arg)
        except Exception as e:
            self.out.put(("camera_error", str(e)))
        while self.running:
            self._run_commands()
            if time.monotonic() - self._last_snapshot_cleanup >= 5:
                self._last_snapshot_cleanup = time.monotonic()
                try:
                    self.system.storage.expire_snapshots()
                except OSError as exc:
                    self.out.put(("error", f"Could not expire alert images: {exc}"))
            if self.source is None:
                time.sleep(0.1)
                continue
            ok, frame = self.source.read()
            if not ok or frame is None:
                self.out.put(("camera_error", "Camera stopped sending frames."))
                time.sleep(0.5)
                continue
            if self.enroll_name:
                self._publish_web_frame(frame, None)
                self._enroll_step(frame)
                continue
            try:
                outcome = self.system.process_frame(frame)
            except Exception as e:   # keep the loop alive, show the error
                self.out.put(("error", f"Processing error: {e}"))
                continue
            self._publish_web_frame(frame, outcome)
            self.out.put(("frame", frame, outcome))
        if self.source:
            self.source.release()

    def _publish_web_frame(self, frame, outcome):
        with self._web_lock:
            self._web_frame = frame.copy()
            self._web_outcome = outcome

    def web_frame(self):
        with self._web_lock:
            if self._web_frame is None:
                return None, None
            return self._web_frame.copy(), self._web_outcome

    # -- commands from the UI (run here so only this thread uses the engine)
    def _run_commands(self):
        while True:
            try:
                cmd, *args = self.commands.get_nowait()
            except queue.Empty:
                return
            try:
                if cmd == "enroll_webcam":
                    self.enroll_name = args[0]
                    self.enroll_frames = []
                elif cmd == "enroll_files":
                    name, paths = args
                    emp_id, n, skipped = self.system.register_from_files(name, paths)
                    self.out.put(("enrolled", name, n, skipped))
                elif cmd == "register_images":
                    name, images, result = args
                    try:
                        result.set_result(self.system.register(
                            name, images, require_single_face=True))
                        self.out.put(("employees_changed",))
                    except Exception as exc:
                        result.set_exception(exc)
                elif cmd == "delete":
                    self.system.delete_employee(args[0])
                    self.out.put(("employees_changed",))
            except Exception as e:
                self.out.put(("error", str(e)))

    def register_images(self, name, images):
        if not self.is_alive():
            raise RuntimeError("The camera worker is not running.")
        result = Future()
        self.commands.put(("register_images", name, images, result))
        return result.result(timeout=90)

    def _enroll_step(self, frame):
        faces = self.system.engine.detect(frame)
        n = len(self.enroll_frames)
        if len(faces) == 1 and time.monotonic() - self._last_enroll \
                >= config.ENROLL_INTERVAL_MS / 1000:
            self.enroll_frames.append(frame.copy())
            self._last_enroll = time.monotonic()
            n += 1
        hint = ("Look at the camera, move your head slightly"
                if len(faces) == 1 else
                "No face found, step closer" if not faces else
                "Only one person in view, please")
        self.out.put(("enrolling", frame, faces, n, hint))
        if n >= config.ENROLL_SAMPLES:
            name, frames = self.enroll_name, self.enroll_frames
            self.enroll_name, self.enroll_frames = None, []
            try:
                _, used = self.system.register(name, frames)
                self.out.put(("enrolled", name, used, []))
            except Exception as e:
                self.out.put(("error", str(e)))

    def stop(self):
        self.running = False


# ======================================================================= UI
class App:
    def __init__(self, root: tk.Tk, system: AccessSystem, source,
                 dashboard_server=None, dashboard_username="admin",
                 dashboard_password=""):
        self.root = root
        self.system = system
        self.dashboard_server = dashboard_server
        self.dashboard_username = dashboard_username
        self.dashboard_password = dashboard_password
        self.dashboard_local_url = None
        self.closing = False
        self.worker = Worker(system, source)
        self._photo = None
        self._banner_until = 0.0
        self._flash_left = 0
        self._blink_flash_until = 0.0
        self._last_door_state = None
        self._last_log_refresh = time.monotonic()
        self._last_email_refresh = 0.0

        root.title("Face Recognition Access Control - Prototype")
        root.configure(bg=DARK)
        root.minsize(1100, 720)
        self._build()
        self.refresh_logs()
        self.refresh_stats()
        self.refresh_employees()
        if system.engine_warning:
            messagebox.showwarning("Engine changed", system.engine_warning)

        self.worker.start()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(30, self.tick)

    # ----------------------------------------------------------- layout
    def _build(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Treeview", rowheight=22)

        top = tk.Frame(self.root, bg=DARK)
        top.pack(fill="both", expand=True, padx=10, pady=10)

        # video with a coloured border used for visual alerts
        self.video_border = tk.Frame(top, bg=GREY, padx=4, pady=4)
        self.video_border.pack(side="left", anchor="n")
        holder = tk.Frame(self.video_border, bg="black",
                          width=config.FRAME_WIDTH, height=config.FRAME_HEIGHT)
        holder.pack()
        holder.pack_propagate(False)       # keep a fixed size whatever the frame
        self.video = tk.Label(holder, bg="black", fg="white",
                              text="Starting camera...", compound="center")
        self.video.pack(fill="both", expand=True)

        side = tk.Frame(top, bg=DARK)
        side.pack(side="left", fill="both", expand=True, padx=(12, 0))

        tk.Label(side, text="DOOR", bg=DARK, fg="#aaaaaa",
                 font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.door_label = tk.Label(side, text="🔒 LOCKED", bg=RED, fg="white",
                                   font=("Segoe UI", 26, "bold"), pady=14)
        self.door_label.pack(fill="x")
        self.door_timer = tk.Label(side, text="", bg=DARK, fg="#cccccc",
                                   font=("Segoe UI", 10))
        self.door_timer.pack(anchor="w", pady=(2, 10))
        self.stats_label = tk.Label(
            side, text="Granted: 0   Confirmed unknown: 0   Employees: 0",
            bg=DARK, fg="#d1d5db", font=("Segoe UI", 10, "bold"))
        self.stats_label.pack(anchor="w", pady=(0, 8))

        dashboard_actions = tk.Frame(side, bg=DARK)
        dashboard_actions.pack(fill="x", pady=(0, 8))
        ttk.Button(dashboard_actions, text="Open dashboard",
                   command=self.open_dashboard).pack(side="left", fill="x", expand=True)
        ttk.Button(dashboard_actions, text="Show login details",
                   command=self.show_dashboard_access).pack(
                       side="left", fill="x", expand=True, padx=(6, 0))
        self.email_status = tk.Label(
            side, text="Email not verified — test it before relying on alerts",
            bg=DARK, fg="#fbbf24", justify="left", wraplength=420,
            font=("Segoe UI", 9))
        self.email_status.pack(anchor="w", pady=(0, 2))
        self.email_button = ttk.Button(
            side, text="Configure / test email", command=self.configure_email)
        self.email_button.pack(fill="x", pady=(0, 10))

        self.banner = tk.Label(side, text="Waiting for a face", bg=GREY,
                               fg="white", font=("Segoe UI", 20, "bold"),
                               pady=18, wraplength=380)
        self.banner.pack(fill="x", pady=(0, 12))

        btns = tk.Frame(side, bg=DARK)
        btns.pack(fill="x")
        ttk.Button(btns, text="Register employee (webcam)",
                   command=self.register_webcam).pack(fill="x", pady=2)
        ttk.Button(btns, text="Register employee (photos)",
                   command=self.register_photos).pack(fill="x", pady=2)
        ttk.Button(btns, text="Open alerts folder",
                   command=lambda: _open_path(config.SNAPSHOTS_DIR)).pack(fill="x", pady=2)

        tk.Label(side, text="AUTHORIZED EMPLOYEES", bg=DARK, fg="#aaaaaa",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(12, 2))
        emp_frame = tk.Frame(side, bg=DARK)
        emp_frame.pack(fill="both", expand=True)
        self.emp_list = ttk.Treeview(emp_frame, columns=("name", "samples"),
                                     show="headings", height=6)
        self.emp_list.heading("name", text="Name")
        self.emp_list.heading("samples", text="Samples")
        self.emp_list.column("samples", width=70, anchor="center")
        self.emp_list.pack(fill="both", expand=True)
        ttk.Button(side, text="Remove selected employee",
                   command=self.delete_employee).pack(fill="x", pady=(4, 0))

        live = "blink check ON" if self.system.liveness else "blink check OFF"
        face_storage = ("templates only — no photos saved"
                        if not self.system.engine.stores_face_images
                        else "LBPH: image-free enrollment unavailable")
        self.engine_label = tk.Label(
            side, text=f"Engine: {self.system.engine.name}  ·  {live}\n{face_storage}",
            bg=DARK, fg="#777777" if not self.system.engine.stores_face_images else ORANGE,
            justify="left", wraplength=420, font=("Segoe UI", 9))
        self.engine_label.pack(anchor="w", pady=(8, 0))
        self.dashboard_label = tk.Label(
            side, text="Dashboard is starting...", bg=DARK, fg="#aaaaaa",
            justify="left", wraplength=420, font=("Segoe UI", 9))
        self.dashboard_label.pack(anchor="w", pady=(6, 0))

        # logs
        logs = tk.Frame(self.root, bg=DARK)
        logs.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.access_tree = self._log_table(logs, "RECENT ACCESS / REVIEW",
                                           ("time", "name", "score"))
        self.alert_tree = self._log_table(logs, "ALERTS / REVIEW (snapshot when available)",
                                          ("time", "reason", "score"))
        self.alert_tree.bind("<Double-1>", self.show_snapshot)

    def _log_table(self, parent, title, cols):
        f = tk.Frame(parent, bg=DARK)
        f.pack(side="left", fill="both", expand=True, padx=(0, 6))
        tk.Label(f, text=title, bg=DARK, fg="#aaaaaa",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w")
        tree = ttk.Treeview(f, columns=cols, show="headings", height=8)
        for c, w in zip(cols, (150, 200, 70)):
            tree.heading(c, text=c.capitalize())
            tree.column(c, width=w, anchor="w")
        tree.pack(fill="both", expand=True)
        return tree

    # ----------------------------------------------------------- main loop
    def tick(self):
        latest = None
        try:
            while True:
                msg = self.worker.out.get_nowait()
                kind = msg[0]
                if kind in ("frame", "enrolling"):
                    latest = msg                  # draw only the newest frame
                    if kind == "frame" and msg[2].decision:
                        self.on_decision(msg[2].decision)
                else:
                    self.handle_message(msg)
        except queue.Empty:
            pass

        if latest:
            if latest[0] == "frame":
                o = latest[2]
                self.draw_frame(latest[1], o)
                if time.monotonic() > self._banner_until:
                    if o.awaiting_blink:
                        self.set_banner("👁 " + o.status, ORANGE)
                    else:
                        self.set_banner(o.status, GREY)
            else:
                _, frame, faces, n, hint = latest
                self.draw_enrolling(frame, faces)
                self.set_banner(f"Registering {self.worker.enroll_name or ''}: "
                                f"{n}/{config.ENROLL_SAMPLES}\n{hint}", "#1d5fa8")

        self.update_door()
        self.update_flash()
        if time.monotonic() - self._last_log_refresh >= 5:
            self._last_log_refresh = time.monotonic()
            self.refresh_logs()
            self.refresh_stats()
        if time.monotonic() - self._last_email_refresh >= 2:
            self._last_email_refresh = time.monotonic()
            self.refresh_email_status()
        self.root.after(30, self.tick)

    def handle_message(self, msg):
        kind = msg[0]
        if kind == "camera_error":
            self.video.configure(image="", text=f"{msg[1]}\n\nYou can still register "
                                 "employees from photos.")
        elif kind == "error":
            messagebox.showerror("Error", msg[1])
        elif kind == "enrolled":
            _, name, n, skipped = msg
            note = f"\n{len(skipped)} photo(s) had no face and were skipped." if skipped else ""
            self.refresh_employees()
            self.set_banner(f"{name} registered ({n} face samples)", "#1d5fa8", 3)
            messagebox.showinfo("Registered", f"{name} registered with {n} face samples.{note}")
        elif kind == "employees_changed":
            self.refresh_employees()


    def on_decision(self, d):
        if d.event == EVENT_GRANTED:
            self.set_banner(f"✔ ACCESS GRANTED\nWelcome, {d.name}", GREEN, 3)
            self.video_border.configure(bg=GREEN)
            sound_ok()
        elif d.event == EVENT_REVIEW:
            if d.name.startswith("Unknown face -"):
                self.set_banner(
                    "⚠ UNKNOWN FACE\nRecorded for review (no email sent)",
                    ORANGE, 4)
            else:
                self.set_banner(
                    "Could not verify liveness. Please blink and move slightly, then try again.",
                    ORANGE, 4)
            self.video_border.configure(bg=ORANGE)
        else:
            self.set_banner(f"✖ ACCESS DENIED\n{d.name}", RED, 4)
            self._flash_left = 80          # ~3 s of red flashing
            sound_alarm(self.root)
        if d.logged:
            self.refresh_logs()

    # ----------------------------------------------------------- drawing
    def _show(self, frame):
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        img = Image.fromarray(rgb)
        img.thumbnail((config.FRAME_WIDTH, config.FRAME_HEIGHT))
        self._photo = ImageTk.PhotoImage(img)
        self.video.configure(image=self._photo, text="")

    def draw_frame(self, frame, outcome):
        frame = cv2.flip(frame, 1)
        faces = outcome.faces
        if outcome.eyes_open is not None and faces:
            if outcome.blinked:
                self._blink_flash_until = time.monotonic() + 0.8
            txt, col = (("Blink detected", (74, 158, 30))
                        if time.monotonic() < self._blink_flash_until else
                        ("Eyes: open", (220, 220, 220)) if outcome.eyes_open else
                        ("Eyes: closed", (0, 165, 255)))
            cv2.putText(frame, txt, (10, frame.shape[0] - 12),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 4)
            cv2.putText(frame, txt, (10, frame.shape[0] - 12),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, col, 2)
        for f in faces:
            x, y, w, h = f.box
            x = frame.shape[1] - x - w
            color = (74, 158, 30) if f.known else (40, 40, 214)
            cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
            label = (f"{f.name} ({f.score:.2f})"
                     if f.known and f.score != float("inf") else f.name)
            cv2.putText(frame, label, (x, max(18, y - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        self._show(frame)

    def draw_enrolling(self, frame, faces):
        frame = cv2.flip(frame, 1)
        for det in faces:
            x, y, w, h = (int(v) for v in det[:4])
            x = frame.shape[1] - x - w
            cv2.rectangle(frame, (x, y), (x + w, y + h), (230, 160, 40), 2)
        self._show(frame)

    def set_banner(self, text, color, hold_seconds=0):
        self.banner.configure(text=text, bg=color)
        if hold_seconds:
            self._banner_until = time.monotonic() + hold_seconds

    def update_door(self):
        door = self.system.door
        if door.state != self._last_door_state:
            self._last_door_state = door.state
            if door.is_open:
                self.door_label.configure(text="🔓 OPEN", bg=GREEN)
            else:
                self.door_label.configure(text="🔒 LOCKED", bg=RED)
                if self._flash_left == 0:
                    self.video_border.configure(bg=GREY)
        self.door_timer.configure(
            text=f"Re-locks in {door.seconds_until_relock():.0f} s" if door.is_open else "")

    def update_flash(self):
        """Flash the video border and banner red for a few seconds."""
        if self._flash_left <= 0:
            return
        self._flash_left -= 1
        on = (self._flash_left // 5) % 2 == 0
        self.video_border.configure(bg=RED if on else DARK)
        self.banner.configure(bg=RED if on else "#7a1010")
        if self._flash_left == 0:
            self.video_border.configure(
                bg=GREEN if self.system.door.is_open else GREY)

    # ----------------------------------------------------------- data views
    def refresh_logs(self):
        self.access_tree.delete(*self.access_tree.get_children())
        self.alert_tree.delete(*self.alert_tree.get_children())
        for r in self.system.storage.recent_events(limit=config.LOG_ROWS_SHOWN):
            tree = self.alert_tree if r["event"] in (EVENT_DENIED, EVENT_REVIEW) \
                else self.access_tree
            if r["event"] not in (
                EVENT_GRANTED, EVENT_REVIEW, EVENT_DENIED, EVENT_REMOTE_UNLOCK
            ):
                continue
            score = "" if r["score"] is None else f"{r['score']:.2f}"
            if tree is self.alert_tree:
                tree.insert("", "end", values=(r["ts"], r["name"], score),
                            tags=(r["snapshot"] or "",))
            else:
                tree.insert("", "end", values=(r["ts"], r["name"], score))

    def refresh_stats(self):
        stats = self.system.storage.dashboard_stats()
        self.stats_label.configure(
            text=f"Granted: {stats['granted']}   "
                 f"Confirmed unknown: {stats['denied']}   "
                 f"Employees: {stats['employees']}")

    def set_dashboard_url(self, local_url=None, status=None):
        if local_url:
            self.dashboard_local_url = local_url
        if status:
            self.dashboard_label.configure(text=status)
        else:
            self.dashboard_label.configure(
                text=f"Dashboard: {self.dashboard_local_url or 'starting'}")

    def open_dashboard(self):
        if not self.dashboard_local_url:
            messagebox.showinfo("Dashboard", "The dashboard is still starting.",
                                parent=self.root)
            return
        webbrowser.open(self.dashboard_local_url)
        self.show_dashboard_access()

    def show_dashboard_access(self):
        window = tk.Toplevel(self.root)
        window.title("Dashboard login")
        window.configure(bg=DARK)
        window.resizable(False, False)
        local_url = self.dashboard_local_url or "Dashboard is starting"
        fields = [("PC dashboard", local_url),
                  ("PC camera", f"{local_url}/camera" if self.dashboard_local_url
                   else "Dashboard is starting")]
        fields.extend((
            ("Username", self.dashboard_username),
            ("Password", self.dashboard_password),
        ))
        for row, (label, value) in enumerate(fields):
            tk.Label(window, text=label, bg=DARK, fg="white").grid(
                row=row, column=0, sticky="w", padx=12, pady=6)
            entry = ttk.Entry(window, width=58)
            entry.insert(0, value)
            entry.configure(state="readonly")
            entry.grid(row=row, column=1, padx=12, pady=6)
        tk.Label(
            window,
            text="Open the local dashboard on this PC and enter these login details. The dashboard is not published to the internet.",
            bg=DARK, fg="#cbd5e1", wraplength=500, justify="left",
        ).grid(row=len(fields), column=0, columnspan=2, sticky="w", padx=12, pady=8)

    def configure_email(self):
        """Test the saved password; ask for one only when none is saved."""
        saved = clean_app_password(os.getenv("SMTP_PASSWORD", ""))
        if saved:
            self._start_email_test(saved)
        else:
            self._ask_email_password()

    def _ask_email_password(self):
        password = simpledialog.askstring(
            "Configure email alerts",
            "Paste your 16-letter Gmail App Password.\n"
            "Create one at https://myaccount.google.com/apppasswords.\n"
            "It is saved encrypted on this PC, so you only enter it once.",
            show="*",
            parent=self.root,
        )
        if not password:
            return
        clean_password = clean_app_password(password)
        if not clean_password:
            messagebox.showwarning(
                "Invalid App Password",
                "A Gmail App Password must contain 16 letters. "
                "It is not your normal Gmail password.",
                parent=self.root,
            )
            return
        self._start_email_test(clean_password)

    def _start_email_test(self, clean_password):
        self.email_button.configure(state="disabled")
        self.email_status.configure(text="Sending a test email...")

        def verify_email():
            try:
                send_test_email(clean_password)
            except smtplib.SMTPAuthenticationError:
                self.root.after(0, self._email_password_refused)
                return
            except (OSError, ValueError, smtplib.SMTPException) as exc:
                message = str(exc)
                self.root.after(0, lambda error=message: self._email_test_failed(error))
                return
            os.environ["SMTP_PASSWORD"] = clean_password
            notify_email_credentials_updated()
            save_error = ""
            try:
                save_password(clean_password)
            except OSError as exc:
                save_error = str(exc)
            self.root.after(0, lambda: self._email_test_succeeded(save_error))

        threading.Thread(target=verify_email, name="email-configuration-test",
                         daemon=True).start()

    def _email_password_refused(self):
        self.email_button.configure(state="normal")
        self.refresh_email_status()
        if messagebox.askyesno(
                "Gmail refused the password",
                "Gmail refused this App Password. It may have been deleted or "
                "mistyped.\n\nEnter a new one now?",
                parent=self.root):
            self._ask_email_password()

    def _email_test_succeeded(self, save_error=""):
        self.email_button.configure(state="normal")
        self.refresh_email_status()
        if save_error:
            messagebox.showwarning(
                "Password not saved",
                "The test email was sent, but the password could not be saved, "
                f"so it will be asked again next time.\n\n{save_error}",
                parent=self.root,
            )
            return
        messagebox.showinfo(
            "Email test sent",
            "The test email was sent. Check the recipient inbox and Spam folder. "
            "Unknown-person alerts are enabled. The password is saved on this PC "
            "and will not be asked again.",
            parent=self.root,
        )

    def _email_test_failed(self, error):
        self.email_button.configure(state="normal")
        self.refresh_email_status()
        messagebox.showerror(
            "Email setup failed",
            f"{error}\n\nCheck the App Password and network connection.",
            parent=self.root,
        )

    def refresh_email_status(self):
        status = get_email_status()
        if status["last_error"]:
            text = f"{status['last_result']}: {status['last_error']}"
            color = "#f87171"
        elif status["verified"]:
            text = f"Email verified this run — {status['last_result']}"
            color = "#4ade80"
        elif os.getenv("SMTP_PASSWORD", "").strip():
            text = "Email password saved — alerts are ready"
            color = "#4ade80"
        else:
            text = "Email not configured — use Configure / test email"
            color = "#fbbf24"
        self.email_status.configure(text=text, fg=color)

    def refresh_employees(self):
        self.emp_list.delete(*self.emp_list.get_children())
        for emp_id, name in self.system.storage.employees().items():
            self.emp_list.insert("", "end", iid=str(emp_id),
                                 values=(name, self.system.storage.sample_count(emp_id)))

    # ----------------------------------------------------------- actions
    def _ask_name(self):
        name = simpledialog.askstring("Register employee",
                                      "Employee name (e.g. Ken):", parent=self.root)
        return name.strip() if name and name.strip() else None

    def register_webcam(self):
        if self.worker.source is None:
            messagebox.showerror("No camera", "No camera is available. "
                                 "Use 'Register employee (photos)' instead.")
            return
        name = self._ask_name()
        if name:
            self.worker.commands.put(("enroll_webcam", name))

    def register_photos(self):
        name = self._ask_name()
        if not name:
            return
        paths = filedialog.askopenfilenames(
            title=f"Photos of {name} (one face per photo)",
            filetypes=[("Images", "*.jpg *.jpeg *.png *.bmp *.webp")])
        if paths:
            self.set_banner(f"Registering {name}...", "#1d5fa8", 2)
            self.worker.commands.put(("enroll_files", name, list(paths)))

    def delete_employee(self):
        sel = self.emp_list.selection()
        if not sel:
            return
        emp_id = int(sel[0])
        name = self.emp_list.item(sel[0])["values"][0]
        if messagebox.askyesno("Remove employee",
                               f"Remove {name} and their stored face data?"):
            self.worker.commands.put(("delete", emp_id))

    def show_snapshot(self, _event=None):
        sel = self.alert_tree.selection()
        if not sel:
            return
        tags = self.alert_tree.item(sel[0])["tags"]
        path = tags[0] if tags else ""
        if not path:
            messagebox.showinfo(
                "Snapshot", "This review event has no saved snapshot.",
                parent=self.root)
            return
        if not os.path.exists(path):
            messagebox.showinfo("Snapshot", "Snapshot file not found.",
                                parent=self.root)
            return
        win = tk.Toplevel(self.root)
        win.title(Path(path).name)
        img = Image.open(path)
        img.thumbnail((900, 700))
        photo = ImageTk.PhotoImage(img)
        lbl = tk.Label(win, image=photo)
        lbl.image = photo
        lbl.pack()

    def on_close(self):
        self.closing = True
        self.worker.stop()
        self.system.door.lock()
        if self.dashboard_server is not None:
            self.dashboard_server.should_exit = True
        self.root.after(200, self.root.destroy)


def _open_path(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Windows":
        os.startfile(path)  # type: ignore[attr-defined]
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _start_local_dashboard(start_port=8000):
    import uvicorn

    port = None
    for port in range(start_port, start_port + 10):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.bind(("127.0.0.1", port))
            break
        except OSError:
            continue
    else:
        raise RuntimeError(
            f"No available local dashboard port in range {start_port}-{start_port + 9}."
        )

    server = uvicorn.Server(uvicorn.Config(
        "web_app:app",
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    ))
    thread = threading.Thread(target=server.run, name="local-access-dashboard",
                              daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=1)
        raise RuntimeError(f"Could not start the local dashboard on port {port}.")
    return server


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--camera", type=int, default=config.CAMERA_INDEX,
                    help="webcam index (default %(default)s)")
    ap.add_argument("--source", help="video file or folder of photos instead of a webcam")
    ap.add_argument("--engine", choices=["auto", "lbph", "sface"], default=None)
    ap.add_argument("--no-blink", action="store_true",
                    help="turn the blink (liveness) check off, e.g. to demo with photos")
    ap.add_argument("--no-dashboard", action="store_true",
                    help="do not start the local web dashboard")
    args = ap.parse_args()

    load_into_environment()
    storage = Storage()
    engine = create_engine(storage.employees(), args.engine)
    system = AccessSystem(storage=storage, engine=engine, door=DoorController(),
                          liveness=False if args.no_blink else None,
                          alert_callback=send_alert_async)

    root = tk.Tk()
    dashboard_username = os.getenv("DASHBOARD_USER", "admin")
    dashboard_password = os.getenv("DASHBOARD_PASSWORD") or secrets.token_urlsafe(18)
    ui = App(root, system, args.source if args.source else args.camera,
             dashboard_username=dashboard_username,
             dashboard_password=dashboard_password)
    configure_dashboard(dashboard_username, dashboard_password, system, ui.worker)
    dashboard_server = None
    if not args.no_dashboard:
        try:
            dashboard_server = _start_local_dashboard()
            ui.dashboard_server = dashboard_server
            local_url = f"http://127.0.0.1:{dashboard_server.config.port}"
            ui.set_dashboard_url(local_url=local_url)
            print(f"Local dashboard: {local_url}")
        except RuntimeError as exc:
            messagebox.showwarning("Dashboard unavailable", str(exc))
    if not os.getenv("SMTP_PASSWORD", "").strip():
        print("Email alerts are not configured; use Configure / test email in the app.")
    root.mainloop()


if __name__ == "__main__":
    main()
