"""Authenticated live camera and access-history dashboard."""
from __future__ import annotations

import base64
import binascii
import hmac
import json
import secrets
import threading
import time
from concurrent.futures import TimeoutError as FutureTimeoutError
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

import config
from storage import EVENT_REMOTE_UNLOCK, Storage


storage = Storage()
app = FastAPI(title="Face Recognition Access Dashboard")
_runtime_lock = threading.Lock()
_runtime_system = None
_runtime_worker = None
_dashboard_user = "admin"
_dashboard_password = secrets.token_urlsafe(24)
_MAX_EMPLOYEE_UPLOAD_BYTES = 8 * 1024 * 1024
_MAX_EMPLOYEE_PHOTO_BYTES = 2 * 1024 * 1024
_MAX_ENROLLMENT_IMAGES = 8
_enrollment_lock = threading.Lock()


class EmployeeEnrollment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    images: list[str] = Field(min_length=1, max_length=_MAX_ENROLLMENT_IMAGES)
    consent: StrictBool


def configure_dashboard(username, password, system, worker):
    if not username or not password:
        raise ValueError("Dashboard login credentials cannot be empty.")
    global _dashboard_user, _dashboard_password, _runtime_system, _runtime_worker
    with _runtime_lock:
        _dashboard_user = username
        _dashboard_password = password
        _runtime_system = system
        _runtime_worker = worker


def _active_storage():
    with _runtime_lock:
        system = _runtime_system
    return system.storage if system is not None else storage


def _authorized(request: Request) -> bool:
    header = request.headers.get("authorization", "")
    scheme, separator, encoded = header.partition(" ")
    if not separator or scheme.lower() != "basic":
        return False
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return False
    username, separator, password = decoded.partition(":")
    return bool(separator) and hmac.compare_digest(username, _dashboard_user) \
        and hmac.compare_digest(password, _dashboard_password)


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return False
    try:
        parsed = urlsplit(origin)
        expected_host = (request.headers.get("x-forwarded-host")
                         or request.headers.get("host", "")).split(",", 1)[0].strip()
        expected_scheme = (request.headers.get("x-forwarded-proto")
                           or request.url.scheme).split(",", 1)[0].strip()
        return parsed.scheme == expected_scheme and \
            parsed.netloc.lower() == expected_host.lower()
    except ValueError:
        return False


@app.on_event("shutdown")
def close_storage():
    storage.close()


@app.middleware("http")
async def protect_dashboard_actions(request: Request, call_next):
    if not _authorized(request):
        response = JSONResponse(
            {"detail": "Login required"},
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Face access dashboard"'},
        )
    elif request.method in {"POST", "PUT", "PATCH", "DELETE"} \
            and not _same_origin(request):
        response = JSONResponse(
            {"detail": "Cross-origin action blocked"}, status_code=403)
    elif request.method == "POST" and request.url.path == "/api/employees":
        content_length = request.headers.get("content-length")
        try:
            too_large = bool(content_length) and \
                int(content_length) > _MAX_EMPLOYEE_UPLOAD_BYTES
        except ValueError:
            response = JSONResponse(
                {"detail": "Invalid Content-Length"}, status_code=400)
        else:
            if too_large:
                response = JSONResponse(
                    {"detail": "Upload is too large"}, status_code=413)
            else:
                response = await call_next(request)
    else:
        response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return HTMLResponse("""
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>Access Control | Dashboard</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; font: 15px "Segoe UI", sans-serif; color: #e8edf5; background: #0b1220; }
    main { max-width: 1200px; margin: auto; padding: 28px 22px; }
    header { display: flex; justify-content: space-between; align-items: center; gap: 16px; margin-bottom: 24px; }
    h1 { font-size: 25px; margin: 0; letter-spacing: -.4px; }
    h2 { font-size: 17px; margin: 0 0 15px; }
    .brand { color: #9fb0c8; font-size: 13px; margin-top: 5px; }
    nav { display: flex; gap: 8px; }
    nav a { color: #aab8ca; text-decoration: none; padding: 10px 14px; border-radius: 9px; }
    nav a.active, nav a:hover { color: white; background: #1b2b45; }
    .stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; }
    .card, .panel { min-width: 0; background: #121d2e; border: 1px solid #22314a; border-radius: 14px; padding: 19px; }
    .stat-label { color: #9eacc0; font-size: 13px; }
    .number { font-size: 32px; font-weight: 700; margin-top: 10px; }
    .granted { color: #4ade80; } .denied { color: #fb7185; } .review { color: #fbbf24; }
    .columns { display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(300px, .9fr); gap: 15px; margin-top: 15px; }
    .columns > section:first-child { grid-column: 1; grid-row: 1; }
    .columns > section:nth-child(2) { grid-column: 1; grid-row: 2; }
    .columns > aside { grid-column: 2; grid-row: 1 / span 2; }
    .panel { margin-top: 15px; }
    .columns .panel { margin-top: 0; }
    .door-state { font-size: 23px; font-weight: 700; color: #4ade80; margin: 8px 0; }
    button { background: #315ee8; color: white; border: 0; border-radius: 8px; padding: 11px 14px; cursor: pointer; font: inherit; }
    button.danger { background: #9f3345; }
    .actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 18px; }
    .muted { color: #9eacc0; font-size: 13px; line-height: 1.5; }
    .scroll { overflow-x: auto; }
    table { width: 100%; border-collapse: collapse; }
    th, td { text-align: left; padding: 11px 8px; border-bottom: 1px solid #26354d; overflow-wrap: anywhere; }
    th { color: #aab8ca; font-size: 12px; text-transform: uppercase; letter-spacing: .05em; }
    td { font-size: 14px; }
    a { color: #93b4ff; }
    #email-state { font-weight: 600; }
    @media (max-width: 960px) {
      main { padding: 18px 12px; }
      header { align-items: flex-start; flex-direction: column; }
      .columns { grid-template-columns: 1fr; }
      .columns > section { grid-column: auto; grid-row: auto; }
      .columns > aside { grid-column: auto; grid-row: auto; }
      .stats { grid-template-columns: repeat(3, minmax(0, 1fr)); }
      .number { font-size: 26px; }
      .card, .panel { padding: 14px; }
      th, td { font-size: 12px; }
    }
    body { background: radial-gradient(ellipse at 10% -10%, #27376c 0, transparent 38%),
      radial-gradient(ellipse at 95% 15%, #123b4c 0, transparent 30%), #080d18; }
    main { max-width: 1440px; }
    .card, .panel { border: 1px solid #283650; background: linear-gradient(145deg, #141f32, #101827); box-shadow: 0 14px 36px #0003; transition: border-color .2s, transform .2s, box-shadow .2s; }
    .card:hover, .panel:hover { border-color: #506180; }
    h1 { font-size: 24px; }
    nav a { transition: background .2s, color .2s, transform .2s; }
    nav a:hover { transform: translateY(-2px); }
    button { border-radius: 9px; transition: transform .18s, filter .18s, box-shadow .18s; box-shadow: 0 6px 18px #526ef333; }
    button:hover { filter: brightness(1.13); transform: translateY(-2px); box-shadow: 0 10px 24px #526ef34a; }
    button:active { transform: translateY(1px) scale(.98); }
    .camera-stage { position: relative; overflow: hidden; min-height: 220px; background: #050811; border: 1px solid #34415b; border-radius: 12px; }
    .camera-stage .camera { display: block; width: 100%; max-height: 420px; object-fit: contain; }
    .camera-status { position: absolute; left: 12px; bottom: 12px; padding: 7px 10px; border-radius: 8px; background: #050811c9; color: #4ce1d2; font-size: 12px; }
    .employee-list { display: grid; gap: 8px; max-height: 200px; overflow: auto; }
    .employee-row { display: flex; justify-content: space-between; gap: 8px; padding: 9px 10px; background: #0d1523; border: 1px solid #27344a; border-radius: 9px; }
    .employee-meta, .muted { color: #9eacc0; }
    .modal[hidden], .toast[hidden] { display: none; }
    .modal { position: fixed; inset: 0; z-index: 20; display: grid; place-items: center; padding: 18px; background: #02050bcc; backdrop-filter: blur(7px); animation: fade-in .2s ease-out; }
    .dialog { width: min(520px, 100%); padding: 22px; background: #111b2c; border: 1px solid #384767; border-radius: 17px; box-shadow: 0 28px 90px #000b; animation: rise-in .25s ease-out; }
    .dialog-head, .dialog-actions { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
    .dialog-actions { justify-content: flex-end; margin-top: 16px; }
    .dialog input[type="text"], .dialog input[type="file"] { width: 100%; margin: 6px 0 12px; padding: 10px; color: #f2f6ff; background: #0b1321; border: 1px solid #34425c; border-radius: 9px; }
    .capture-controls { display: flex; align-items: center; gap: 10px; margin: 10px 0; }
    .captured-photos { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
    .captured-photo { width: 64px; height: 64px; object-fit: cover; border: 1px solid #506180; border-radius: 8px; }
    .consent { display: flex; align-items: flex-start; gap: 8px; color: #c1cde0; font-size: 12px; line-height: 1.45; }
    .form-error { color: #ff8da0; min-height: 18px; font-size: 12px; }
    .toast { position: fixed; right: 20px; bottom: 20px; z-index: 30; padding: 12px 16px; color: #dcfff2; background: #18372f; border: 1px solid #40bb8b66; border-radius: 10px; box-shadow: 0 14px 40px #0008; animation: rise-in .25s ease-out; }
    .toast.error { color: #ffe2e7; background: #3a1c2a; border-color: #e65d7866; }
    .live-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 6px; background: #57e6a3; box-shadow: 0 0 12px #57e6a3; animation: pulse 1.8s infinite; }
    .columns { grid-template-columns: minmax(0, 1.2fr) minmax(300px, .9fr); }
    .columns > aside { grid-column: 2; grid-row: 1 / span 2; }
    @keyframes rise-in { from { opacity: 0; transform: translateY(12px); } to { opacity: 1; transform: translateY(0); } }
    @keyframes fade-in { from { opacity: 0; } to { opacity: 1; } }
    @keyframes pulse { 50% { opacity: .45; box-shadow: 0 0 3px #57e6a3; } }
    @media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation-duration: .01ms !important; animation-iteration-count: 1 !important; transition-duration: .01ms !important; } }
    @media (max-width: 960px) { .columns > aside { grid-column: auto; grid-row: auto; } }
  </style>
</head>
<body><main>
  <header>
    <div><h1>Face Access</h1><div class="brand">SECURE ENTRY · COMMAND CENTER</div></div>
    <nav><a class="active" href="/">Dashboard</a><a href="/camera">Camera</a></nav>
    <span class="muted"><i class="live-dot"></i>Live system</span>
  </header>
  <section class="stats">
    <div class="card"><div class="stat-label">Access granted</div><div id="granted" class="number granted">-</div></div>
    <div class="card"><div class="stat-label">Confirmed unknown</div><div id="denied" class="number denied">-</div></div>
    <div class="card"><div class="stat-label">Employees</div><div id="employees" class="number">-</div></div>
  </section>
  <div class="columns">
    <section class="panel">
      <h2>Entrance camera</h2>
      <div class="camera-stage">
        <img id="live-camera" class="camera" src="/api/camera.mjpg" alt="Live entrance camera">
        <span id="camera-status" class="camera-status">Connecting to camera...</span>
      </div>
      <p class="muted">Live video from the running desktop app. A black preview usually means the desktop app has no camera frame yet.</p>
      <button type="button" onclick="openEnrollment()">+ Add employee using this camera</button>
    </section>
    <section class="panel">
      <h2>Recent activity</h2>
      <p class="muted">Event times are retained. Alert images are deleted after __RETENTION_MINUTES__ minutes; emails contain text only.</p>
      <div class="scroll"><table><thead><tr><th>Time</th><th>Event</th><th>Name / Reason</th><th>Image</th></tr></thead>
      <tbody id="events"></tbody></table></div>
      <div class="actions">
        <button onclick="clearEvents()">Clear history</button>
        <button onclick="purge()">Purge expired records</button>
      </div>
    </section>
    <aside>
      <section class="panel">
        <h2>Door status</h2><div id="door-state" class="door-state">Loading...</div>
        <p class="muted">This is a simulated door; no physical lock is connected.</p>
        <button class="danger" onclick="remoteUnlock()">Open simulated door</button>
      </section>
      <section class="panel">
        <h2>Email alerts</h2><div id="email-state">Checking...</div>
        <p id="email-note" class="muted">Uncertain matches and failed blink checks do not trigger alerts.</p>
      </section>
      <section class="panel">
        <div class="panel-head">
          <div><h2>Employees</h2><p class="muted">Enrolled face profiles</p></div>
          <span class="muted">Add employees from the entrance camera</span>
        </div>
        <div id="employee-list" class="employee-list"><div class="muted">Loading employees...</div></div>
        <p class="muted">Use clear photos with one face per image. Confirm employee consent before enrollment.</p>
      </section>
    </aside>
  </div>
</main>
<div id="enroll-modal" class="modal" hidden>
  <section class="dialog" role="dialog" aria-modal="true" aria-labelledby="enroll-title">
    <div class="dialog-head"><h2 id="enroll-title">Add an employee</h2><button class="secondary" type="button" aria-label="Close" onclick="closeEnrollment()">Close</button></div>
    <p class="muted">Enter a name and capture 1–8 clear face photos from the live camera above. SFace stores a numeric face template instead of the photo. Templates are still sensitive biometric data and are removed with the employee profile. Enrollment is blocked if LBPH is active.</p>
    <form id="enroll-form">
      <label for="employee-name">Employee name</label>
      <input id="employee-name" type="text" maxlength="80" autocomplete="name" required placeholder="e.g. Alex Morgan">
      <div class="capture-controls">
        <button id="capture-photo" type="button" class="secondary" onclick="captureEmployeePhoto()">Capture photo</button>
        <button id="undo-photo" type="button" class="secondary" onclick="undoEmployeePhoto()">Undo last</button>
        <span id="capture-count" class="muted">0 / 8 photos</span>
      </div>
      <div id="captured-photos" class="captured-photos" aria-label="Captured employee photos"></div>
      <label class="consent"><input id="employee-consent" type="checkbox" required><span>I confirm this employee has agreed to facial-recognition enrollment.</span></label>
      <div id="enroll-error" class="form-error" role="status"></div>
      <div class="dialog-actions"><button class="secondary" type="button" onclick="closeEnrollment()">Cancel</button><button id="enroll-submit" type="submit">Save employee</button></div>
    </form>
  </section>
</div>
<div id="toast" class="toast" role="status" hidden></div>
<script>
async function refresh() {
  const stats = await fetch('/api/stats').then(r => r.json());
  document.querySelector('#granted').textContent = stats.granted;
  document.querySelector('#denied').textContent = stats.denied;
  document.querySelector('#employees').textContent = stats.employees;
  const events = await fetch('/api/events?limit=50').then(r => r.json());
  const rows = events.map(e => {
    const row = document.createElement('tr');
    const time = document.createElement('td');
    time.textContent = e.ts || e.timestamp || '';
    const event = document.createElement('td');
    event.textContent = e.event || '';
    if (e.event === 'DENIED') event.className = 'denied';
    if (e.event === 'GRANTED') event.className = 'granted';
    if (e.event === 'REVIEW') event.className = 'review';
    const name = document.createElement('td');
    name.textContent = e.name || '';
    const snapshot = document.createElement('td');
    if (e.snapshot) {
      const filename = String(e.snapshot).split(/[\\\\/]/).pop();
      const link = document.createElement('a');
      link.href = `/api/snapshot/${encodeURIComponent(filename)}`;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = 'View';
      snapshot.append(link);
    } else {
      snapshot.textContent = '-';
    }
    row.append(time, event, name, snapshot);
    return row;
  });
  document.querySelector('#events').replaceChildren(...rows);
  const door = await fetch('/api/door').then(r => r.json());
  document.querySelector('#door-state').textContent =
    `${door.state}${door.seconds_until_relock > 0 ? ` (${door.seconds_until_relock}s)` : ''}`;
  const mail = await fetch('/api/email-status').then(r => r.json());
  document.querySelector('#email-state').textContent = mail.verified
    ? `${mail.last_result} · verified this run`
    : (mail.last_result === 'Not verified' ? mail.last_result
      : `${mail.last_result} · not verified`);
  document.querySelector('#email-note').textContent =
    mail.last_error || (mail.last_attempt ? `Last attempt: ${mail.last_attempt}` :
      'Use Configure / test email in the desktop app to verify delivery.');
  const [employeeResponse, cameraResponse] = await Promise.all([
    fetch('/api/employees'), fetch('/api/camera-status')
  ]);
  if (!employeeResponse.ok || !cameraResponse.ok) {
    throw new Error('Could not load employee or camera status.');
  }
  renderEmployees(await employeeResponse.json());
  const camera = await cameraResponse.json();
  document.querySelector('#camera-status').textContent = camera.message;
  document.querySelector('#camera-status').style.color =
    camera.available ? '#4ce1d2' : '#ffc36c';
}
function renderEmployees(employees) {
  const list = document.querySelector('#employee-list');
  const rows = employees.map(employee => {
    const row = document.createElement('div');
    row.className = 'employee-row';
    const name = document.createElement('span');
    name.textContent = employee.name;
    const samples = document.createElement('span');
    samples.className = 'employee-meta';
    samples.textContent = `${employee.samples} sample${employee.samples === 1 ? '' : 's'}`;
    row.append(name, samples);
    return row;
  });
  if (!rows.length) {
    const empty = document.createElement('div');
    empty.className = 'muted';
    empty.textContent = 'No employees enrolled yet.';
    rows.push(empty);
  }
  list.replaceChildren(...rows);
}
async function clearEvents() {
  if (!confirm('Delete all access history from the database and CSV? Employee profiles will be kept.')) return;
  const response = await fetch('/api/events/clear', {method:'POST'});
  if (!response.ok) {
    alert('Could not clear event history.');
    return;
  }
  await refresh();
}
async function remoteUnlock() {
  if (!confirm('Open the simulated door for 5 seconds? This does not control a physical lock.')) return;
  const response = await fetch('/api/door/unlock', {method:'POST'});
  if (!response.ok) {
    alert('The simulated door could not be opened.');
    return;
  }
  await refresh();
}
async function purge() {
  const result = await fetch('/api/privacy/purge', {method:'POST'}).then(r => r.json());
  alert(`Removed ${result.events} events and ${result.snapshots} snapshots.`);
  refresh();
}
let toastTimer;
function showToast(message, failed=false) {
  const toast = document.querySelector('#toast');
  toast.textContent = message;
  toast.classList.toggle('error', failed);
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 4000);
}
let enrollmentImages = [];
function openEnrollment() {
  enrollmentImages = [];
  renderCapturedPhotos();
  document.querySelector('#enroll-modal').hidden = false;
  document.querySelector('#employee-name').focus();
}
function closeEnrollment() {
  document.querySelector('#enroll-modal').hidden = true;
  document.querySelector('#enroll-error').textContent = '';
  enrollmentImages = [];
  renderCapturedPhotos();
}
function renderCapturedPhotos() {
  const container = document.querySelector('#captured-photos');
  container.replaceChildren(...enrollmentImages.map((image, index) => {
    const preview = document.createElement('img');
    preview.className = 'captured-photo';
    preview.src = image;
    preview.alt = `Captured face photo ${index + 1}`;
    return preview;
  }));
  document.querySelector('#capture-count').textContent =
    `${enrollmentImages.length} / 8 photos`;
  document.querySelector('#capture-photo').disabled = enrollmentImages.length >= 8;
  document.querySelector('#undo-photo').disabled = enrollmentImages.length === 0;
}
function undoEmployeePhoto() {
  enrollmentImages.pop();
  renderCapturedPhotos();
}
function captureEmployeePhoto() {
  const camera = document.querySelector('#live-camera');
  const error = document.querySelector('#enroll-error');
  if (!camera.complete || !camera.naturalWidth || !camera.naturalHeight) {
    error.textContent = 'The live camera is not ready. Wait for the camera preview, then try again.';
    return;
  }
  if (enrollmentImages.length >= 8) return;
  const scale = Math.min(1, 1200 / camera.naturalWidth, 1200 / camera.naturalHeight);
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(camera.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(camera.naturalHeight * scale));
  const context = canvas.getContext('2d');
  if (!context) {
    error.textContent = 'Could not capture a photo from the camera.';
    return;
  }
  try {
    context.drawImage(camera, 0, 0, canvas.width, canvas.height);
    enrollmentImages.push(canvas.toDataURL('image/jpeg', .84));
    error.textContent = '';
    renderCapturedPhotos();
  } catch (failure) {
    error.textContent = 'Could not capture a photo from the camera. Check the camera preview and try again.';
  }
}
document.querySelector('#enroll-form').addEventListener('submit', async event => {
  event.preventDefault();
  const name = document.querySelector('#employee-name').value.trim();
  const error = document.querySelector('#enroll-error');
  const submit = document.querySelector('#enroll-submit');
  error.textContent = '';
  if (!name || !enrollmentImages.length) {
    error.textContent = 'Enter a name and capture at least one face photo from the camera.';
    return;
  }
  submit.disabled = true;
  submit.textContent = 'Registering…';
  try {
    const response = await fetch('/api/employees', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name, images:enrollmentImages, consent:document.querySelector('#employee-consent').checked})
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Employee could not be registered.');
    closeEnrollment();
    document.querySelector('#enroll-form').reset();
    showToast(`${result.name} added with ${result.samples} face sample${result.samples === 1 ? '' : 's'}.`);
    await refresh();
  } catch (failure) {
    error.textContent = failure.message || 'Enrollment failed. Please try again.';
  } finally {
    submit.disabled = false;
    submit.textContent = 'Save employee';
  }
});
document.querySelector('#live-camera').addEventListener('error', () => {
  document.querySelector('#camera-status').textContent =
    'Camera unavailable — check that the desktop app is running.';
  document.querySelector('#camera-status').style.color = '#ffc36c';
});
document.querySelector('#enroll-modal').addEventListener('click', event => {
  if (event.target.id === 'enroll-modal') closeEnrollment();
});
async function safeRefresh() {
  try { await refresh(); }
  catch (error) {
    document.querySelector('#camera-status').textContent = error.message;
  }
}
safeRefresh();
setInterval(safeRefresh, 5000);
</script>
</body></html>
""".replace("__RETENTION_MINUTES__", str(config.SNAPSHOT_RETENTION_MINUTES)))


@app.get("/camera", response_class=HTMLResponse)
def camera_page():
    return HTMLResponse("""
<!doctype html>
<html><head><meta charset="utf-8"><title>Access Control | Camera</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; background: #0b1220; color: #e8edf5; font: 15px "Segoe UI", sans-serif; }
  main { max-width: 1100px; margin: auto; padding: 26px 20px; }
  header { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 20px; }
  h1 { font-size: 24px; margin: 0; } nav { display: flex; gap: 8px; }
  nav a { color: #aab8ca; text-decoration: none; padding: 10px 14px; border-radius: 9px; }
  nav a.active, nav a:hover { color: white; background: #1b2b45; }
  .panel { background: #121d2e; border: 1px solid #22314a; border-radius: 14px; padding: 16px; }
  img { display: block; width: 100%; max-height: 72vh; object-fit: contain; background: #05070a; border-radius: 9px; }
  p { color: #9eacc0; font-size: 13px; line-height: 1.5; }
  @media (max-width: 600px) { main { padding: 16px 10px; } header { align-items: flex-start; flex-direction: column; } }
</style></head>
<body><main>
  <header><h1>Live camera</h1><nav><a href="/">Dashboard</a><a class="active" href="/camera">Camera</a></nav></header>
  <section class="panel"><img src="/api/camera.mjpg" alt="Live camera stream">
  <p>Access decisions and employee records are managed by the running desktop app. A still image should fail the blink and movement checks, but this prototype cannot guarantee protection against every replay or spoof.</p></section>
</main></body></html>
""")


@app.get("/api/stats")
def stats():
    return _active_storage().dashboard_stats()


@app.get("/api/email-status")
def email_status():
    from email_alerts import get_email_status
    return get_email_status()


@app.get("/api/events")
def events(limit: int = Query(50, ge=1, le=500)):
    active_storage = _active_storage()
    active_storage.expire_snapshots()
    return active_storage.recent_events(limit=limit)


def _camera_stream():
    while True:
        with _runtime_lock:
            worker = _runtime_worker
        frame, outcome = worker.web_frame() if worker is not None else (None, None)
        if frame is None:
            frame = np.zeros((config.FRAME_HEIGHT, config.FRAME_WIDTH, 3), dtype=np.uint8)
            cv2.putText(frame, "Waiting for camera...", (30, frame.shape[0] // 2),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        else:
            frame = cv2.flip(frame, 1)
            if outcome:
                for face in outcome.faces:
                    x, y, w, h = face.box
                    x = frame.shape[1] - x - w
                    color = (74, 158, 30) if face.known else (0, 0, 255)
                    cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
                    label = face.name
                    cv2.putText(frame, label, (x, max(18, y - 8)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        ok, encoded = cv2.imencode(".jpg", frame)
        if ok:
            yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
                   + encoded.tobytes() + b"\r\n")
        time.sleep(0.12)


@app.get("/api/camera.mjpg")
def camera_stream():
    return StreamingResponse(
        _camera_stream(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/door")
def door_status():
    with _runtime_lock:
        system = _runtime_system
    if system is None:
        raise HTTPException(status_code=503, detail="Camera app is not running")
    return {
        "state": system.door.state,
        "seconds_until_relock": round(system.door.seconds_until_relock()),
        "simulated": True,
    }


@app.post("/api/door/unlock")
def remote_unlock():
    with _runtime_lock:
        system = _runtime_system
    if system is None:
        raise HTTPException(status_code=503, detail="Camera app is not running")
    system.door.unlock()
    system.storage.log_event(
        EVENT_REMOTE_UNLOCK, None, "Remote dashboard user", None)
    return {"state": "OPEN", "simulated": True}


@app.post("/api/events/clear")
def clear_events():
    return {"cleared": _active_storage().clear_events()}


@app.get("/api/employees")
def employees():
    active_storage = _active_storage()
    return [{"id": emp_id, "name": name,
             "samples": active_storage.sample_count(emp_id)}
            for emp_id, name in _active_storage().employees().items()]


@app.post("/api/employees")
async def register_employee(request: Request):
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" not in content_type:
        raise HTTPException(status_code=415, detail="Send enrollment data as JSON.")
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > _MAX_EMPLOYEE_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="Upload is too large.")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid Content-Length.") from exc

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_EMPLOYEE_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Upload is too large.")
        body.extend(chunk)
    try:
        payload = EmployeeEnrollment.model_validate(json.loads(bytes(body)))
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="Invalid employee enrollment data.") from exc

    name = payload.name.strip()
    if not name or len(name) > 80 \
            or any(ord(char) < 32 for char in name):
        raise HTTPException(status_code=422, detail="Enter an employee name (1–80 characters).")
    if payload.consent is not True:
        raise HTTPException(status_code=422, detail="Employee consent must be confirmed.")

    with _runtime_lock:
        system = _runtime_system
        worker = _runtime_worker
    if system is None:
        raise HTTPException(status_code=503, detail="The desktop app is not running.")
    if system.engine.stores_face_images:
        raise HTTPException(
            status_code=409,
            detail="Image-free enrollment requires SFace. The active engine uses LBPH; install the SFace models and restart.",
        )

    images = []
    total_bytes = 0
    total_pixels = 0
    for index, data_url in enumerate(payload.images, start=1):
        if not isinstance(data_url, str) or "," not in data_url:
            raise HTTPException(status_code=422, detail=f"Photo {index} is invalid.")
        header, encoded = data_url.split(",", 1)
        image_types = {
            "data:image/jpeg;base64": "JPEG",
            "data:image/png;base64": "PNG",
            "data:image/webp;base64": "WEBP",
        }
        expected_format = image_types.get(header.lower())
        if expected_format is None:
            raise HTTPException(
                status_code=415, detail=f"Photo {index} must be JPEG, PNG, or WebP.")
        if len(encoded) > (_MAX_EMPLOYEE_PHOTO_BYTES * 4 // 3) + 8:
            raise HTTPException(status_code=413, detail=f"Photo {index} is too large.")
        try:
            image_bytes = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"Photo {index} is invalid.") from exc
        if not image_bytes or len(image_bytes) > _MAX_EMPLOYEE_PHOTO_BYTES:
            raise HTTPException(status_code=413, detail=f"Photo {index} is too large.")
        total_bytes += len(image_bytes)
        if total_bytes > _MAX_EMPLOYEE_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Upload is too large.")
        try:
            with Image.open(BytesIO(image_bytes)) as uploaded_image:
                width, height = uploaded_image.size
                image_format = uploaded_image.format
                uploaded_image.verify()
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise HTTPException(status_code=422, detail=f"Photo {index} is invalid.") from exc
        total_pixels += width * height
        if image_format != expected_format:
            raise HTTPException(
                status_code=415, detail=f"Photo {index} format does not match its data.")
        if width > 4096 or height > 4096 or total_pixels > 24_000_000:
            raise HTTPException(status_code=413, detail="Photo dimensions are too large.")
        try:
            image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8),
                                 cv2.IMREAD_COLOR)
        except cv2.error as exc:
            raise HTTPException(status_code=422, detail=f"Photo {index} could not be decoded.") from exc
        if image is None:
            raise HTTPException(status_code=422, detail=f"Photo {index} could not be decoded.")
        images.append(image)

    with _enrollment_lock:
        active_storage = _active_storage()
        if name.casefold() in {value.casefold()
                               for value in active_storage.employees().values()}:
            raise HTTPException(
                status_code=409,
                detail="That employee is already enrolled. Remove the profile in the desktop app before replacing it.",
            )
        if worker is None:
            raise HTTPException(status_code=503, detail="The desktop app is not running.")
        try:
            employee_id, sample_count = worker.register_images(name, images)
        except FutureTimeoutError as exc:
            raise HTTPException(
                status_code=504,
                detail="Enrollment is taking longer than expected. Check the employee list before retrying.",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"id": employee_id, "name": name, "samples": sample_count}


@app.get("/api/camera-status")
def camera_status():
    with _runtime_lock:
        worker = _runtime_worker
    if worker is None or not worker.is_alive():
        return {"available": False, "message": "Desktop app or camera worker is not running."}
    frame, _ = worker.web_frame()
    if frame is None:
        return {"available": False, "message": "Waiting for a camera frame from the desktop app."}
    if float(np.mean(frame)) < 2:
        return {
            "available": False,
            "message": "Camera returned a black frame. Check lighting, privacy shutter, and camera permissions.",
        }
    return {"available": True, "message": "Camera stream active"}


@app.post("/api/privacy/purge")
def purge():
    return _active_storage().purge_old_data()


@app.get("/api/snapshot/{filename}")
def snapshot(filename: str):
    active_storage = _active_storage()
    active_storage.expire_snapshots()
    if Path(filename).name != filename or \
            not filename.startswith("alert_") or Path(filename).suffix.lower() != ".jpg":
        raise HTTPException(status_code=404, detail="Snapshot not found")
    path = active_storage.snapshots_dir / filename
    if path.resolve().parent != active_storage.snapshots_dir.resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return FileResponse(path)
