"""Runs a litter model at the scale it was trained at."""
import threading

import cv2
import numpy as np

from .config import CFG, ROOT

TILE, OVERLAP = 640, 128


def device():
    import torch
    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def starts(size):
    """Tile start positions that cover `size` pixels with overlap."""
    if size <= TILE:
        return [0]
    out = list(range(0, size - TILE, TILE - OVERLAP))
    return out + [size - TILE]


def merge(boxes, overlap=0.5):
    """Drop a box when most of the smaller one is inside a more confident box."""
    boxes = boxes[np.argsort(-boxes[:, 4])] if len(boxes) else boxes
    keep = []
    for b in boxes:
        for k in keep:
            iw = min(b[2], k[2]) - max(b[0], k[0])
            ih = min(b[3], k[3]) - max(b[1], k[1])
            small = min((b[2] - b[0]) * (b[3] - b[1]), (k[2] - k[0]) * (k[3] - k[1]))
            if iw > 0 and ih > 0 and iw * ih > overlap * small:
                break
        else:
            keep.append(b)
    return np.array(keep, np.float32).reshape(-1, 5)


class Detector:
    def __init__(self, model_id):
        from ultralytics import YOLO
        self.id, self.m = model_id, CFG["models"][model_id]
        path = ROOT / self.m["path"]
        if not path.exists():
            raise FileNotFoundError(f"{self.m['name']} has no weights yet. Put them at {self.m['path']}")
        self.model, self.device = YOLO(str(path)), device()
        self.lock = threading.Lock()
        self.run([np.full((640, 640, 3), 114, np.uint8)])  # warm up

    def run(self, imgs):
        """Images must already be padded to a multiple of 32, so nothing is rescaled."""
        with self.lock:
            res = self.model.predict(imgs, imgsz=imgs[0].shape[:2], conf=self.m["conf"],
                                     device=self.device, verbose=False, max_det=500)
        return [r.boxes.data[:, :5].cpu().numpy() for r in res]

    def detect(self, frame, cm_px):
        """Boxes as rows of x1, y1, x2, y2, confidence in the frame's own pixels."""
        f = cm_px / self.m["cm_px"]
        img = cv2.resize(frame, None, fx=f, fy=f,
                         interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
        h, w = img.shape[:2]
        if self.m["mode"] == "tiles":
            spots = [(x, y) for y in starts(h) for x in starts(w)]
            crops = [pad(img[y:y + TILE, x:x + TILE], TILE, TILE) for x, y in spots]
        else:
            spots, crops = [(0, 0)], [pad(img, -(-h // 32) * 32, -(-w // 32) * 32)]
        out = []
        for i in range(0, len(crops), 8):
            for (x, y), b in zip(spots[i:i + 8], self.run(crops[i:i + 8])):
                out.append(b + np.float32([x, y, x, y, 0]))
        b = merge(np.concatenate(out))
        b[:, [0, 2]] = (b[:, [0, 2]] * frame.shape[1] / w).clip(0, frame.shape[1])
        b[:, [1, 3]] = (b[:, [1, 3]] * frame.shape[0] / h).clip(0, frame.shape[0])
        return b


def pad(img, h, w):
    out = np.full((h, w, 3), 114, np.uint8)
    out[:img.shape[0], :img.shape[1]] = img
    return out


_cache, _lock = {}, threading.Lock()


def get_detector(model_id):
    with _lock:
        if model_id not in _cache:
            _cache[model_id] = Detector(model_id)
        return _cache[model_id]
