"""One survey: detections, unique pieces, ground image and statistics."""
import json
import math
import shutil
import threading
import time
from collections import Counter

import cv2

from .config import CFG, DATA
from .detector import get_detector
from .geo import pixel_to_en, to_latlon
from .mosaic import Mosaic
from .motion import Motion, Odometry
from .tracker import Tracker
from .video import Writer, looks_up

ROOT = DATA / "sessions"
OUT_FPS = 10
MATCH_CM = 8       # how far a piece may drift between sightings and still be the same
ORANGE = (27, 84, 229)

OPEN = {}          # sessions still being written, by id


class Session:
    def __init__(self, kind, name, model_id, height_m, origin):
        self.id = time.strftime("%Y%m%d-%H%M%S-") + f"{time.time_ns() // 1_000_000 % 1000:03d}"
        self.dir = ROOT / self.id
        (self.dir / "thumbs").mkdir(parents=True)
        self.lock = threading.RLock()
        self.det = get_detector(model_id)
        self.photo = kind == "photo"
        self.origin = {k: float(origin[k]) for k in ("lat", "lon", "heading")}
        self.meta = {"id": self.id, "kind": kind, "name": name, "model": self.det.m["name"],
                     "conf": self.det.m["conf"], "height_m": height_m, "origin": self.origin,
                     "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "simulated_location": True}
        tr = CFG["tracking"]
        self.tracker = Tracker(1 if self.photo else tr["min_hits"], tr["memory_s"])
        self.motion, self.odo = Motion(), Odometry(self.origin["heading"])
        self.mosaic = Mosaic(CFG["map"]["mosaic_cm_px"])
        self.findings, self.by_id, self.path, self.series = [], {}, [], []
        self.writer = None if self.photo else Writer(self.dir / "annotated.mp4", OUT_FPS)
        self.distance, self.t, self.last_en, self.mosaic_saved = 0.0, 0.0, None, 0
        OPEN[self.id] = self

    def process(self, frame, t, cm_px, pose=None):
        """Analyse one frame. `pose` comes from the drone; uploads work out their own."""
        h, w = frame.shape[:2]
        A, tracked = self.motion.update(frame)
        facing_down = self.photo or not looks_up(frame)
        if pose is None:
            pose = self.odo.update(A, w, h, cm_px) if facing_down else dict(self.odo.pose)
        self.tracker.move(A, self.motion.follow if tracked else None)
        boxes = self.det.detect(frame, cm_px).tolist() if facing_down else []
        matched = self.tracker.update(boxes, t, cm_px, MATCH_CM)
        out, new = [], []
        with self.lock:
            for fid in self.tracker.removed:
                self.by_id[fid].update(status="rejected", note="Moved with the camera")
            for box, (tr, is_new) in zip(boxes, matched):
                if tr.carried:
                    continue
                if is_new:
                    f = self._finding(tr, box, frame, t, cm_px, pose)
                    new.append(f)
                elif tr.id and box[4] > self.by_id[tr.id]["conf"] + 0.05:
                    self.by_id[tr.id]["conf"] = round(float(box[4]), 3)
                    self._thumb(tr.id, box, frame)
                out.append({"box": [round(float(v), 1) for v in box[:4]], "conf": round(float(box[4]), 2),
                            "id": tr.id})
            if facing_down and tracked:
                self.mosaic.paint(frame, pose, cm_px)
            en = (pose["east"], pose["north"])
            if self.last_en:
                self.distance += math.dist(en, self.last_en)
            self.last_en, self.t = en, t
            lat, lon = to_latlon(self.origin, *en)
            if not self.path or t - self.path[-1][2] >= 0.3:
                self.path.append([lat, lon, round(t, 1)])
            if not self.series or t - self.series[-1]["t"] >= 1:
                self.series.append({"t": round(t, 1), "area": round(self.mosaic.area_m2, 1),
                                    "distance": round(self.distance, 1)})
        self._annotate(frame, out, t)
        return {"t": round(t, 2), "boxes": out, "new": new, "removed": self.tracker.removed, "facing_down": facing_down,
                "pose": {"lat": lat, "lon": lon, "yaw": round(pose["yaw"], 1)}, "stats": self.stats()}

    def _finding(self, tr, box, frame, t, cm_px, pose):
        h, w = frame.shape[:2]
        e, n = pixel_to_en((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, w, h, pose, cm_px)
        lat, lon = to_latlon(self.origin, e, n)
        f = {"id": tr.id, "t": round(t, 1), "lat": round(lat, 7), "lon": round(lon, 7),
             "east_m": round(e, 2), "north_m": round(n, 2), "conf": round(float(box[4]), 3),
             "size_cm": round(float(max(box[2] - box[0], box[3] - box[1])) * cm_px, 1), "status": "new"}
        self.findings.append(f)
        self.by_id[tr.id] = f
        self._thumb(tr.id, box, frame)
        return f

    def _thumb(self, fid, box, frame):
        h, w = frame.shape[:2]
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        r = max(box[2] - box[0], box[3] - box[1], 30) * 0.9
        x0, y0, x1, y1 = (int(v) for v in (max(cx - r, 0), max(cy - r, 0), min(cx + r, w), min(cy + r, h)))
        crop = frame[y0:y1, x0:x1]
        if crop.size:
            s = 160 / max(crop.shape[:2])
            cv2.imwrite(str(self.dir / "thumbs" / f"{fid}.jpg"), cv2.resize(crop, None, fx=s, fy=s))

    def _annotate(self, frame, out, t):
        img = frame.copy()
        k = max(1, round(min(img.shape[:2]) / 500))
        for o in out:
            x1, y1, x2, y2 = (int(v) for v in o["box"])
            cv2.rectangle(img, (x1, y1), (x2, y2), ORANGE, k, cv2.LINE_AA)
            cv2.putText(img, f"{o['conf']:.2f}", (x1, max(y1 - 3 * k, 10 * k)), cv2.FONT_HERSHEY_SIMPLEX,
                        0.4 * k, ORANGE, k, cv2.LINE_AA)
        if self.photo:
            cv2.imwrite(str(self.dir / "annotated.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 90])
        else:
            text = f"Unique litter: {self.tracker.count}"
            for c, th in (((0, 0, 0), 4 * k), ((255, 255, 255), k)):
                cv2.putText(img, text, (8 * k, 20 * k), cv2.FONT_HERSHEY_SIMPLEX, 0.6 * k, c, th, cv2.LINE_AA)
            self.writer.add(img, t)

    def mosaic_png(self):
        with self.lock:
            img = self.mosaic.img.copy()
        return cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1].tobytes() if img.size else b""

    def stats(self):
        with self.lock:
            s = compute_stats(self.findings, self.mosaic.area_m2, self.distance, self.t)
            s["mosaic_version"] = self.mosaic.version // 10
            return s

    def data(self, live=True):
        with self.lock:
            return {**self.meta, "live": live, "stats": self.stats(),
                    "findings": [dict(f) for f in self.findings], "path": list(self.path),
                    "series": list(self.series),
                    "mosaic_bounds": self.mosaic.bounds(self.origin) if self.mosaic.img.size else None}

    def close(self):
        if self.writer:
            self.writer.close()
        with self.lock:
            (self.dir / "mosaic.png").write_bytes(self.mosaic_png())
            save(self.dir, self.data(live=False))
            OPEN.pop(self.id, None)


def compute_stats(findings, area, distance, seconds):
    kept = [f for f in findings if f["status"] != "rejected"]
    n = len(kept)
    per100 = n / area * 100 if area > 1 else 0
    cell = CFG["map"]["hotspot_cell_m"]
    cells = Counter((math.floor(f["east_m"] / cell), math.floor(f["north_m"] / cell)) for f in kept)
    sizes = [f["size_cm"] for f in kept]
    return {
        "total": n, "rejected": len(findings) - n,
        "confirmed": sum(f["status"] == "confirmed" for f in kept),
        "area_m2": round(area, 1), "distance_m": round(distance, 1), "seconds": round(seconds, 1),
        "per_100m2": round(per100, 1),
        "level": next(x["name"] for x in CFG["litter_levels"] if per100 < x["below"]) if area > 1 else None,
        "mean_conf": round(sum(f["conf"] for f in kept) / n, 3) if n else None,
        "largest_cm": max(sizes, default=None),
        "sizes": {"Under 10 cm": sum(s < 10 for s in sizes), "10 to 30 cm": sum(10 <= s < 30 for s in sizes),
                  "Over 30 cm": sum(s >= 30 for s in sizes)},
        "hotspots": [{"east": x * cell, "north": y * cell, "size": cell, "count": c}
                     for (x, y), c in cells.most_common()],
    }


def save(folder, data):
    tmp = folder / "session.tmp"
    tmp.write_text(json.dumps(data))
    tmp.replace(folder / "session.json")


def valid_id(sid):
    return len(sid) == 19 and sid.replace("-", "").isdigit()


def load(sid):
    if not valid_id(sid):
        return None
    if sid in OPEN:
        return OPEN[sid].data()
    f = ROOT / sid / "session.json"
    return json.loads(f.read_text()) if f.exists() else None


def list_all():
    out = [s.data() for s in list(OPEN.values())]
    seen = {s["id"] for s in out}
    if ROOT.exists():
        out += [json.loads(f.read_text()) for f in ROOT.glob("*/session.json") if f.parent.name not in seen]
    out.sort(key=lambda s: s["id"], reverse=True)
    keep = ("id", "kind", "name", "model", "created", "live")
    return [{**{k: s[k] for k in keep}, "total": s["stats"]["total"], "area_m2": s["stats"]["area_m2"]}
            for s in out]


def review(sid, fid, status):
    if not valid_id(sid):
        return None
    if sid in OPEN:
        s = OPEN[sid]
        with s.lock:
            if fid not in s.by_id:
                return None
            s.by_id[fid]["status"] = status
            return s.stats()
    d = load(sid)
    f = next((f for f in d["findings"] if f["id"] == fid), None) if d else None
    if f is None:
        return None
    f["status"] = status
    st = d["stats"]
    d["stats"] = compute_stats(d["findings"], st["area_m2"], st["distance_m"], st["seconds"])
    save(ROOT / sid, d)
    return d["stats"]


def delete(sid):
    if not valid_id(sid) or sid in OPEN or not (ROOT / sid / "session.json").exists():
        return False
    shutil.rmtree(ROOT / sid)
    return True
