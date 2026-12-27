"""Download the optional YuNet + SFace models (about 40 MB) into models/.

With these files present, the app automatically switches from the basic LBPH
recognizer to SFace, which is far better at rejecting strangers.
After downloading, re-register your employees (samples differ per engine).
"""
import sys
import urllib.request

import config

BASE = "https://github.com/opencv/opencv_zoo/raw/main/models"
FILES = {
    config.YUNET_MODEL: f"{BASE}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    config.SFACE_MODEL: f"{BASE}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
}


def main():
    config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for path, url in FILES.items():
        if path.exists() and path.stat().st_size > 100_000:
            print(f"already present: {path.name}")
            continue
        print(f"downloading {path.name} ...")
        urllib.request.urlretrieve(url, path)
        if path.stat().st_size < 100_000:
            path.unlink()
            print(f"  download failed for {url} (got an error page). "
                  "Download it by hand into the models/ folder.")
            return 1
        print(f"  saved {path} ({path.stat().st_size // 1024} KB)")
    print("Done. Re-register employees, then start app.py.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
