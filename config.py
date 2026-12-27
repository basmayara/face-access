"""Central settings for the face access prototype.

Every value here can be tuned without touching the rest of the code.
"""
from pathlib import Path

# ---------------------------------------------------------------- paths
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
EMPLOYEES_DIR = DATA_DIR / "employees"      # face samples, one folder per employee
SNAPSHOTS_DIR = DATA_DIR / "alerts"         # snapshots of denied / unknown faces
MODELS_DIR = BASE_DIR / "models"            # optional YuNet / SFace ONNX models
DB_PATH = DATA_DIR / "access.db"            # SQLite: employees + events
CSV_LOG_PATH = DATA_DIR / "access_log.csv"  # same events, easy to open in Excel
LBPH_MODEL_PATH = DATA_DIR / "lbph_model.yml"

YUNET_MODEL = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
SFACE_MODEL = MODELS_DIR / "face_recognition_sface_2021dec.onnx"

# ---------------------------------------------------------------- camera
CAMERA_INDEX = 0          # 0 = default webcam
FRAME_WIDTH = 640
FRAME_HEIGHT = 480

# ---------------------------------------------------------------- recognition
# "auto" uses SFace when both ONNX models exist in models/, otherwise LBPH.
ENGINE = "auto"           # "auto" | "lbph" | "sface"

FACE_SIZE = (200, 200)    # size face crops are normalised to (LBPH)
MIN_FACE_SIZE = 80        # px; smaller faces are ignored (too far from the door)

# LBPH returns a distance: LOWER is a better match.
# Faces with distance above this are treated as unknown.
LBPH_THRESHOLD = 65.0
LBPH_STRANGER_THRESHOLD = 85.0

# SFace returns a cosine similarity: HIGHER is a better match.
# 0.363 is the value recommended by the model authors.
SFACE_THRESHOLD = 0.363
SFACE_STRANGER_THRESHOLD = 0.25

# ---------------------------------------------------------------- decision logic
# A decision is made over a short window of frames, so one lucky or unlucky
# frame cannot open the door or raise an alarm.
DECISION_WINDOW = 7           # frames looked at
GRANT_MIN_VOTES = 5           # same employee in at least this many of them
DENY_MIN_VOTES = 6            # "unknown" in at least this many of them
VERIFY_MAX_FRAMES = 15        # no clear answer after this many frames = denied
DECISION_COOLDOWN_S = 4.0     # pause after any decision before deciding again
SAME_PERSON_RELOG_S = 15.0    # don't log the same person again within this time

# ---------------------------------------------------------------- liveness
# Blink check: the person must blink before the door opens, so a printed
# photo or a still picture on a phone is refused.
LIVENESS_REQUIRED = True
LIVENESS_TIMEOUT_S = 6.0        # recognized but no blink for this long = denied
BLINK_MIN_OPEN_FRAMES = 2       # eyes open at least this many frames before...
BLINK_MAX_CLOSED_FRAMES = 6     # ...closing for at most this many (a blink)
HEAD_MOVEMENT_REQUIRED = True   # require head movement as well as a blink
HEAD_MOVEMENT_MIN_PX = 18       # minimum horizontal or vertical movement

# ---------------------------------------------------------------- notifications
# Your addresses go in config_local.py, which git ignores
# (copy config_local.example.py). Environment variables still win.
try:
    import config_local as _local
except ModuleNotFoundError:
    _local = None
ALERT_EMAIL = getattr(_local, "ALERT_EMAIL", "")
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
SMTP_USER = getattr(_local, "SMTP_USER", "")


# ---------------------------------------------------------------- privacy
SNAPSHOT_RETENTION_MINUTES = 5
EVENT_RETENTION_DAYS = 365

# ---------------------------------------------------------------- door
DOOR_OPEN_SECONDS = 5         # auto re-lock after this many seconds

# ---------------------------------------------------------------- registration
ENROLL_SAMPLES = 20           # webcam frames captured when registering someone
ENROLL_INTERVAL_MS = 200      # time between captured frames

# ---------------------------------------------------------------- UI
LOG_ROWS_SHOWN = 50

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
