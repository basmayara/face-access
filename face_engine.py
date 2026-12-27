"""Face detection + recognition.

Two engines share one interface:

* LBPH  (default, works out of the box): Haar cascade detector + OpenCV's
  LBPH recognizer from opencv-contrib. Fast, no downloads, but less accurate
  and more sensitive to lighting.
* SFace (recommended when available): YuNet detector + SFace deep embeddings.
  Much better at telling a stranger from an employee. Needs two ONNX model
  files in models/ (see download_models.py).

Engine choice is in config.ENGINE ("auto" picks SFace if the models exist).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

import config


@dataclass
class FaceResult:
    box: tuple[int, int, int, int]      # x, y, w, h in frame pixels
    employee_id: int | None             # None = unknown
    name: str                           # "Unknown" when not recognized
    score: float                        # LBPH distance or SFace similarity
    landmarks: np.ndarray | None = None # YuNet row (SFace only)
    confidently_unknown: bool = False
    candidate_name: str | None = None

    @property
    def known(self) -> bool:
        return self.employee_id is not None


def _largest_first(boxes):
    return sorted(boxes, key=lambda b: b[2] * b[3], reverse=True)


# --------------------------------------------------------------------- base
class BaseEngine:
    name = "base"
    stores_face_images = True

    def __init__(self, employees: dict[int, str] | None = None):
        # employee_id -> display name; kept in sync by the app via set_employees()
        self.employees: dict[int, str] = dict(employees or {})

    def set_employees(self, employees: dict[int, str]):
        self.employees = dict(employees)

    # Subclasses implement these
    def detect(self, frame: np.ndarray) -> list:
        raise NotImplementedError

    def recognize(self, frame: np.ndarray) -> list[FaceResult]:
        raise NotImplementedError

    def sample_from_detection(self, frame, det) -> np.ndarray:
        """Turn one detection into the image saved on disk for enrollment."""
        raise NotImplementedError

    def registration_template(self, frame, det) -> np.ndarray:
        return self.sample_from_detection(frame, det)

    def retrain(self, employees_dir: Path) -> int:
        """Rebuild the model from every saved sample. Returns samples used."""
        raise NotImplementedError

    @staticmethod
    def box_of(det) -> tuple[int, int, int, int]:
        return tuple(int(v) for v in det[:4])


# --------------------------------------------------------------------- LBPH
class LBPHEngine(BaseEngine):
    name = "LBPH"

    def __init__(self, employees=None):
        super().__init__(employees)
        cascade = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        self.detector = cv2.CascadeClassifier(str(cascade))
        if self.detector.empty():
            raise RuntimeError(f"Could not load Haar cascade at {cascade}")
        self.recognizer = cv2.face.LBPHFaceRecognizer_create(
            radius=1, neighbors=8, grid_x=8, grid_y=8
        )
        self.trained = False
        if config.LBPH_MODEL_PATH.exists():
            try:
                self.recognizer.read(str(config.LBPH_MODEL_PATH))
                self.trained = True
            except cv2.error:
                self.trained = False
        self._clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    def _gray(self, frame):
        return frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    def detect(self, frame):
        gray = self._gray(frame)
        boxes = self.detector.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=6,
            minSize=(config.MIN_FACE_SIZE, config.MIN_FACE_SIZE),
        )
        return _largest_first([tuple(int(v) for v in b) for b in boxes])

    def _normalise(self, gray, box):
        x, y, w, h = box
        crop = gray[y:y + h, x:x + w]
        crop = cv2.resize(crop, config.FACE_SIZE, interpolation=cv2.INTER_AREA)
        return self._clahe.apply(crop)   # evens out lighting a bit

    def sample_from_detection(self, frame, det):
        return self._normalise(self._gray(frame), self.box_of(det))

    def recognize(self, frame):
        gray = self._gray(frame)
        results = []
        for box in self.detect(frame):
            emp_id, name, dist = None, "Unknown", float("inf")
            candidate_name = None
            confidently_unknown = False
            if self.trained:
                label, dist = self.recognizer.predict(self._normalise(gray, box))
                candidate_name = self.employees.get(int(label))
                if dist <= config.LBPH_THRESHOLD and label in self.employees:
                    emp_id, name = int(label), self.employees[label]
                else:
                    confidently_unknown = (
                        candidate_name is not None
                        and dist >= config.LBPH_STRANGER_THRESHOLD
                    )
            results.append(FaceResult(
                box, emp_id, name, float(dist),
                confidently_unknown=confidently_unknown,
                candidate_name=candidate_name if emp_id is None else None,
            ))
        return results

    def retrain(self, employees_dir: Path) -> int:
        images, labels = [], []
        for emp_id, folder in _employee_folders(employees_dir):
            if emp_id not in self.employees:
                continue
            for f in sorted(folder.glob("*.png")):
                img = cv2.imread(str(f), cv2.IMREAD_GRAYSCALE)
                if img is None:
                    continue
                if img.shape[::-1] != config.FACE_SIZE:
                    img = cv2.resize(img, config.FACE_SIZE)
                images.append(img)
                labels.append(emp_id)
        if not images:
            self.trained = False
            config.LBPH_MODEL_PATH.unlink(missing_ok=True)
            return 0
        self.recognizer = cv2.face.LBPHFaceRecognizer_create(
            radius=1, neighbors=8, grid_x=8, grid_y=8
        )
        self.recognizer.train(images, np.array(labels, dtype=np.int32))
        self.recognizer.write(str(config.LBPH_MODEL_PATH))
        self.trained = True
        return len(images)


# --------------------------------------------------------------------- SFace
class SFaceEngine(BaseEngine):
    """YuNet + SFace. Untested in the build environment (models could not be
    downloaded there); the OpenCV API used is stable since OpenCV 4.5.4."""
    name = "SFace"
    stores_face_images = False

    def __init__(self, employees=None):
        super().__init__(employees)
        self.detector = cv2.FaceDetectorYN.create(
            str(config.YUNET_MODEL), "", (config.FRAME_WIDTH, config.FRAME_HEIGHT),
            score_threshold=0.85, nms_threshold=0.3, top_k=50,
        )
        self.recognizer = cv2.FaceRecognizerSF.create(str(config.SFACE_MODEL), "")
        self.gallery: dict[int, np.ndarray] = {}   # emp_id -> (n, 128) features
        self._load_gallery()

    def detect(self, frame):
        h, w = frame.shape[:2]
        self.detector.setInputSize((w, h))
        _, faces = self.detector.detect(frame)
        if faces is None:
            return []
        faces = [f for f in faces if min(f[2], f[3]) >= config.MIN_FACE_SIZE]
        return sorted(faces, key=lambda f: f[2] * f[3], reverse=True)

    def sample_from_detection(self, frame, det):
        return self.recognizer.alignCrop(frame, det)   # 112x112 BGR, aligned

    def _feature(self, aligned):
        return self.recognizer.feature(aligned).flatten()

    def registration_template(self, frame, det):
        return self._feature(self.sample_from_detection(frame, det))

    def recognize(self, frame):
        results = []
        for det in self.detect(frame):
            feat = self._feature(self.sample_from_detection(frame, det))
            best_id, best = None, -1.0
            for emp_id, feats in self.gallery.items():
                sim = float(np.max(feats @ feat / (
                    np.linalg.norm(feats, axis=1) * np.linalg.norm(feat) + 1e-9)))
                if sim > best:
                    best_id, best = emp_id, sim
            if best_id is not None and best >= config.SFACE_THRESHOLD \
                    and best_id in self.employees:
                results.append(FaceResult(self.box_of(det), best_id,
                                          self.employees[best_id], best, det))
            else:
                candidate_name = self.employees.get(best_id) if best_id is not None else None
                results.append(FaceResult(
                    self.box_of(det), None, "Unknown", best, det,
                    confidently_unknown=(
                        candidate_name is not None
                        and best <= config.SFACE_STRANGER_THRESHOLD
                    ),
                    candidate_name=candidate_name,
                ))
        return results

    def _load_gallery(self):
        self.retrain(config.EMPLOYEES_DIR)

    def retrain(self, employees_dir: Path) -> int:
        total = 0
        self.gallery = {}
        for emp_id, folder in _employee_folders(employees_dir):
            feature_path = folder / "sface_features.npy"
            arr = None
            if feature_path.is_file():
                try:
                    stored = np.load(feature_path, allow_pickle=False)
                    if stored.ndim == 2 and stored.shape[1] == 128 \
                            and stored.shape[0] > 0 and np.isfinite(stored).all():
                        arr = stored.astype(np.float32, copy=False)
                except (OSError, ValueError):
                    arr = None

            legacy_images = sorted(folder.glob("*.png"))
            if arr is None and legacy_images:
                feats = []
                for image_path in legacy_images:
                    img = cv2.imread(str(image_path))
                    if img is not None and img.shape[:2] == (112, 112):
                        feats.append(self._feature(img))
                if feats:
                    arr = np.stack(feats).astype(np.float32, copy=False)
                    temporary_path = folder / "sface_features.tmp"
                    try:
                        with temporary_path.open("wb") as output:
                            np.save(output, arr, allow_pickle=False)
                        temporary_path.replace(feature_path)
                    finally:
                        temporary_path.unlink(missing_ok=True)

            if arr is None:
                if feature_path.exists():
                    raise RuntimeError(
                        f"Could not load SFace templates for employee folder {folder}."
                    )
                continue

            self.gallery[emp_id] = arr
            total += len(arr)
            for image_path in legacy_images:
                image_path.unlink()
        return total


# --------------------------------------------------------------------- helpers
def _employee_folders(employees_dir: Path):
    """Yield (employee_id, folder) for folders named '<id>_<name>'."""
    if not employees_dir.exists():
        return
    for folder in sorted(employees_dir.iterdir()):
        if folder.is_dir() and "_" in folder.name:
            prefix = folder.name.split("_", 1)[0]
            if prefix.isdigit():
                yield int(prefix), folder


def sface_models_present() -> bool:
    return config.YUNET_MODEL.exists() and config.SFACE_MODEL.exists()


def create_engine(employees=None, engine: str | None = None) -> BaseEngine:
    choice = (engine or config.ENGINE).lower()
    if choice == "auto":
        choice = "sface" if sface_models_present() else "lbph"
    if choice == "sface":
        if not sface_models_present():
            raise RuntimeError(
                "SFace engine selected but models are missing. "
                "Run: python download_models.py")
        return SFaceEngine(employees)
    return LBPHEngine(employees)


def engine_tag_file(employees_dir: Path) -> Path:
    return employees_dir / "engine.json"


def check_engine_matches(engine: BaseEngine, employees_dir: Path) -> str | None:
    """Samples are stored in an engine-specific format (LBPH: 200x200 gray,
    SFace: 112x112 aligned colour). Warn if the folder was built by the
    other engine so the user knows to re-register."""
    tag = engine_tag_file(employees_dir)
    if not tag.exists():
        return None
    stored = json.loads(tag.read_text()).get("engine")
    if stored and stored != engine.name:
        return (f"Employee photos were registered with the {stored} engine but "
                f"{engine.name} is active. Re-register employees, or switch "
                f"ENGINE in config.py back to '{stored.lower()}'.")
    return None


def write_engine_tag(engine: BaseEngine, employees_dir: Path):
    employees_dir.mkdir(parents=True, exist_ok=True)
    engine_tag_file(employees_dir).write_text(json.dumps({"engine": engine.name}))
