"""Uploaded photos and videos, analysed one at a time in the background."""
import subprocess
import threading
import traceback
import uuid

import cv2

from .config import CFG, DATA, image_cm_px
from .session import Session
from .video import convert

PHOTO = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic", ".heif"}
VIDEO = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"}
jobs, busy = {}, threading.Lock()


def submit(path, name, model, height_m, lens, cm_px, origin):
    jid = uuid.uuid4().hex
    jobs[jid] = {"state": "waiting", "progress": 0, "session": None, "error": None, "warning": None}
    threading.Thread(target=run, args=(jid, path, name, model, height_m, lens, cm_px, origin), daemon=True).start()
    return jid


def run(jid, path, name, model, height_m, lens, cm_px, origin):
    job, s, tmp = jobs[jid], None, path.with_name(path.stem + "-converted")
    with busy:
        try:
            job["state"] = "preparing"
            photo = path.suffix.lower() in PHOTO

            def scale(w, h):
                c = cm_px or image_cm_px(w, h, height_m, photo, lens)
                if c > 1.5 * CFG["models"][model]["cm_px"]:
                    job["warning"] = ("This picture shows less detail than the model was trained on, "
                                      "so small litter may be missed.")
                return c

            if photo:
                img = read_photo(path, tmp.with_suffix(".jpg"))
                h, w = img.shape[:2]
                c = scale(w, h)
                s = Session("photo", name, model, height_m, origin)
                job["state"] = "analysing"
                s.process(img, 0.0, c)
            else:
                clip = tmp.with_suffix(".mp4")
                convert(path, clip)
                v = cv2.VideoCapture(str(clip))
                total = max(1, int(v.get(cv2.CAP_PROP_FRAME_COUNT)))
                step = max(1, round(30 / CFG["tracking"]["process_fps"]))
                s = Session("video", name, model, height_m, origin)
                job["state"], i, c = "analysing", 0, None
                while v.grab():
                    if i % step == 0:
                        f = v.retrieve()[1]
                        k = 720 / min(f.shape[:2])
                        if k < 1:
                            f = cv2.resize(f, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
                        if c is None:
                            fw, fh = v.get(cv2.CAP_PROP_FRAME_WIDTH), v.get(cv2.CAP_PROP_FRAME_HEIGHT)
                            c = scale(fw, fh) / min(k, 1)
                        s.process(f, i / 30, c)
                        job["progress"] = round(i / total, 3)
                    i += 1
                v.release()
                if i == 0:
                    raise ValueError("This file could not be read as a video.")
            s.close()
            job.update(state="done", progress=1, session=s.id)
        except Exception as e:
            if not isinstance(e, (ValueError, FileNotFoundError)):
                traceback.print_exc()
            if s:
                s.close()
            job.update(state="failed", error=str(e) or "The analysis stopped unexpectedly.")
        finally:
            for p in (path, tmp.with_suffix(".mp4"), tmp.with_suffix(".jpg")):
                p.unlink(missing_ok=True)


def read_photo(path, tmp):
    if path.suffix.lower() in (".heic", ".heif"):
        for cmd in (["sips", "-s", "format", "jpeg", str(path), "--out", str(tmp)],
                    ["ffmpeg", "-v", "error", "-y", "-i", str(path), "-frames:v", "1", str(tmp)]):
            try:
                if subprocess.run(cmd, capture_output=True).returncode == 0 and tmp.exists():
                    path = tmp
                    break
            except FileNotFoundError:
                continue
    img = cv2.imread(str(path))
    if img is None:
        raise ValueError("This file could not be read as a photo.")
    return img
