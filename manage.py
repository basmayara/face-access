"""Command-line helper: manage employees and check photos without the UI.

  python manage.py register Ken photos/ken1.jpg photos/ken2.jpg
  python manage.py register Ken photos/ken/          (every image in a folder)
  python manage.py list
  python manage.py remove Ken
  python manage.py check some_photo.jpg              (who does it recognize?)
  python manage.py log                               (last access events)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2

from access_system import AccessSystem
from config import IMAGE_EXT


def _expand(paths):
    out = []
    for p in map(Path, paths):
        if p.is_dir():
            out += sorted(str(f) for f in p.iterdir() if f.suffix.lower() in IMAGE_EXT)
        else:
            out.append(str(p))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register"); r.add_argument("name"); r.add_argument("photos", nargs="+")
    sub.add_parser("list")
    d = sub.add_parser("remove"); d.add_argument("name")
    c = sub.add_parser("check"); c.add_argument("photo")
    sub.add_parser("log")
    a = ap.parse_args(argv)

    system = AccessSystem()
    st = system.storage

    if a.cmd == "register":
        emp_id, n, skipped = system.register_from_files(a.name, _expand(a.photos))
        print(f"Registered {a.name} (id {emp_id}) with {n} face sample(s).")
        for s in skipped:
            print(f"  skipped (no face found): {s}")
    elif a.cmd == "list":
        emps = st.employees()
        if not emps:
            print("No employees registered.")
        for emp_id, name in emps.items():
            print(f"{emp_id:>4}  {name:<25} {st.sample_count(emp_id)} samples")
    elif a.cmd == "remove":
        match = [i for i, n in st.employees().items() if n.lower() == a.name.lower()]
        if not match:
            print(f"No employee named {a.name}"); return 1
        system.delete_employee(match[0])
        print(f"Removed {a.name}.")
    elif a.cmd == "check":
        img = cv2.imread(a.photo)
        if img is None:
            print("Could not read image"); return 1
        faces = system.engine.recognize(img)
        if not faces:
            print("No face found.")
        for f in faces:
            print(f"{f.name:<20} score={f.score:.3f}  box={f.box}  "
                  f"({'match' if f.known else 'no match'}, engine {system.engine.name})")
    elif a.cmd == "log":
        for e in reversed(st.recent_events(limit=20)):
            print(f"{e['ts']}  {e['event']:<8} {e['name'] or '':<30} "
                  f"{'' if e['score'] is None else e['score']}  {e['snapshot'] or ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
