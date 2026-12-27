# Face Recognition Door Access – Prototype

A Python + OpenCV prototype of a face-recognition door. Authorized employees
are registered with webcam captures or photos. When the camera recognizes one,
and they **blink** (liveness check), the app shows **Access Granted**, simulates opening the door (auto re-lock after
5 s) and logs the entry. A face that does not match an employee in 6 of 7
frames keeps the door locked, shows **Access Denied / Unknown** in red, sounds
an alarm, saves a temporary dashboard image, and queues a text-only email.
Failed liveness checks remain review items without an unknown-person email.

## Demo

![Demo: registering an employee, access granted, access denied, web dashboard](docs/demo.gif)

This is the real app with a simulated camera. The faces are drawn characters,
not real people, and email alerts are turned off.

## Quick start

Requires Python 3.9+ with Tkinter (included in the python.org installers for
Windows and macOS; on Ubuntu/Debian run `sudo apt install python3-tk`).

```bash
cd face_access
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

> If you already have `opencv-python` installed, uninstall it first
> (`pip uninstall opencv-python`): it conflicts with `opencv-contrib-python`,
> which provides the LBPH recognizer.

## Deploy locally on Windows

For an easier first launch, double-click `start_demo.bat` in the project
folder. It creates the virtual environment, installs requirements and missing
face models, then starts the camera app and dashboard. Later launches reuse the
same setup.

Open PowerShell in the project folder and run these once to create an isolated
environment and install the app:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe download_models.py
```

The model download command skips models that are already installed. Start the
camera app and local dashboard with:

```powershell
.\.venv\Scripts\python.exe app.py
```

Keep the window open. The app prints the local dashboard URL; open it in a
browser on this PC. Register employees again with **Register employee
(webcam)** before testing recognition. Grant camera access to Python if Windows
asks.

## Using it

1. Click **Register employee (webcam)**, type a name, and look at the camera.
   It captures 20 frames; keep your face centered and move slowly through
   slightly different angles in even lighting.
   Or click **Register employee (photos)** and pick a few photos of the person,
   one face per photo.
2. Stand in front of the camera and **blink once**. After about 5 consistent frames:
   - recognized + blinked → green **ACCESS GRANTED**, door **OPEN**, counts down, re-locks;
   - recognized but no blink/head movement within 6 s → remains locked and
     records a yellow review item; no email or image is created;
   - not matched to an employee for 6 of 7 frames → red **ACCESS DENIED /
     UNKNOWN**, alarm, dashboard alert, temporary image, and text-only email;
   - borderline match scores do not show a guessed employee name: the preview
     labels the face **Unknown** until it matches an employee.
3. Logs appear at the bottom. Double-click an alert to see its snapshot.

The desktop camera preview is mirrored like a selfie view. Face recognition
and employee enrollment continue to use the original camera frames.

Other ways to run:

```bash
python app.py --camera 1                # second webcam
python app.py --source video.mp4        # a recorded video (loops)
python app.py --source demo_photos/ --no-blink   # photo slideshow (photos can't blink)
python app.py --no-blink                # turn the liveness check off
python manage.py register Ken photos/ken/   # register from a folder
python manage.py list | remove Ken | check photo.jpg | log
```

For the automated tests (no camera needed), install the development test client
and presentation generator, then run:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover tests -v
.\.venv\Scripts\python.exe build_face_access_ppt.py
```

## Where things are saved (`data/`)

| What | Where |
|---|---|
| Employees + all events | `data/access.db` (SQLite: tables `employees`, `events`) |
| Same events, for Excel | `data/access_log.csv` |
| Alert snapshots | `data/alerts/alert_YYYYMMDD_HHMMSS_mmm.jpg` |
| Employee face data | SFace template vectors or LBPH sample images in `data/employees/<id>_<name>/` |
| Pending email alerts | `data/email_outbox.sqlite3` |

## How a decision is made

Every frame, the largest face (the person closest to the door) gets a vote:
an employee id or "unknown". Over the last 7 frames:

- 5 votes for the same employee **and a blink** since they stepped up → **granted**
  (one lucky frame can't open the door; a photo can't blink);
- a matched employee without a blink/movement within 6 s → **review; no email**;
- 6 votes without an employee match → **denied, snapshot saved, and email queued**;
- inconsistent recognition → **retry; no unknown alert**.

After a decision the system pauses 4 s, and the same person isn't logged twice
within 15 s. Every number is in `config.py`.

## Recognition engines

- **LBPH** (fallback, nothing to download). Classic OpenCV method. Fine for a
  demo; sensitive to lighting, and weaker at rejecting look-alike strangers.
  Tune `LBPH_THRESHOLD` in `config.py` (lower = stricter). Use `manage.py check`
  on a few photos to see typical scores: in our test, registered faces scored
  24–40 and strangers 79–85.
- **SFace** (recommended for anything beyond a demo). Deep-learning face
  embeddings, much better at telling people apart. Run
  `python download_models.py` once, then **re-register employees**; the app
  switches automatically. Enrollment stores numeric face templates rather
  than viewable face images. The match threshold follows the model's
  recommended setting; borderline matches are treated as uncertain rather than
  emailed. Templates remain sensitive biometric data and are removed with the
  employee profile.
- **LBPH** needs saved face sample images to rebuild its recognizer. Because
  image-free enrollment is enabled, the app blocks registration while LBPH is
  active; use SFace to enroll without saving face image files.

## Files

| File | Role |
|---|---|
| `app.py` | Tkinter UI and camera worker thread |
| `access_system.py` | Decision logic: votes, grant/deny, logging, snapshots |
| `face_engine.py` | Face detection + recognition (LBPH and SFace) |
| `door.py` | Simulated lock with auto re-lock; subclass it for a real relay |
| `storage.py` | SQLite + CSV logging, employee samples, snapshots |
| `liveness.py` | Blink detection (eye detector + blink tracker) |
| `alerts.py` | Cross-platform alarm sound |
| `manage.py` | Command-line management |
| `config.py` | Camera, recognition, retention, email and door settings |
| `web_app.py` | Authenticated local dashboard, camera stream and employee upload API |
| `email_alerts.py` | SMTP test, text alerts and persistent retry outbox |
| `download_models.py` | Downloads the optional YuNet and SFace ONNX models |
| `start_demo.bat` | Windows one-click dependency/model setup and launch |
| `requirements.txt` / `requirements-dev.txt` | Runtime packages / test and PowerPoint generation tools |
| `build_face_access_ppt.py` | Generates the detailed project presentation |
| `tests/` | Automated logic, email and dashboard tests |

## Known limitations (it's a prototype)

- **The blink check is basic**: it stops printed photos and still pictures,
  but a *video* of the employee played on a phone can still pass, and thick
  glasses glare or dim light can hide blinks (then people get "no blink"; turn
  up the light, or tune `BLINK_*` in `config.py`). A real deployment needs a
  depth/IR camera or a trained anti-spoofing model.
- LBPH accuracy depends heavily on lighting and on registering 20+ varied samples.
- Face photos are biometric data: in the EU (GDPR) and many other places,
  employees must consent and data must be protected. Keep `data/` private.
- The door is simulated. To drive a real lock, subclass `DoorController` in
  `door.py` and implement `_hw_unlock` / `_hw_lock` (e.g. a relay via GPIO).

## Email alerts

Six consecutive-window votes without an employee match send an unknown alert,
even when the similarity score is borderline. This prioritizes denying and
logging an unrecognized face; ensure employee enrollment and lighting are good
to avoid false alerts. Failed blink checks remain review items and do not send
unknown-person email. Emails contain text only—no face image is attached. For
Gmail, create a 16-letter App Password
with 2-Step Verification enabled. In the app, choose **Configure / test email**
and paste the App Password once. After a successful test message it is saved
encrypted with Windows DPAPI in `.face_access\smtp_password.bin` in your Windows
user folder, outside the project, and reused at every launch. Delete that file
to forget the password. If SMTP
port 587 is blocked, the app also tries Gmail SSL on port 465. Check the
recipient's inbox and Spam folder. The desktop app and web dashboard show
whether email was verified and display the latest send or retry error.

## Local dashboard

Starting `python app.py` runs the camera app and its authenticated dashboard.
The desktop camera window has **Open dashboard** and **Show login details**
buttons. The web dashboard at `/` shows statistics, access history, email
status, simulated door status, the live camera, and employee management. Use
**Add employee using this camera** below the dashboard camera preview, enter a
name, then capture up to eight face photos from that live camera feed. Each
photo must show exactly one face. With SFace, the captured photos are
converted to face templates and not kept as image files. The separate
`/camera` page shows a larger live camera view. Both pages use the same
generated login. The dashboard listens only on this PC and is not published
to the internet.

To enable email alerts, copy `config_local.example.py` to `config_local.py` and
put your own addresses in it (git ignores that file). Then create a Gmail App Password (16 letters, not your
normal Gmail password) and choose **Configure / test email** in the camera
window. The app sends a test message, then saves the password encrypted on this
PC so it is not asked again. Check Inbox and Spam. It tries port 587 and falls back to
Gmail SSL port 465 if the first connection is interrupted.

Confirmed unknown-face images are available in the dashboard for five minutes,
then the image file and CSV snapshot path are deleted while the event time and
history remain. Event history is also exported to `data/access_log.csv` for
Excel. With SFace, captured enrollment photos are processed in memory and only
numeric face templates are stored under `data/employees/`; these templates are
still sensitive biometric data, are not encrypted at rest, and remain until
that employee profile is removed. The dashboard rejects uploads above 8 MiB
while streaming the request body. A sent email cannot be recalled or deleted
from the recipient's mailbox.
Face recognition is not 100% certain; use this prototype only for demos and
never rely on its result as the sole real-world security control.
