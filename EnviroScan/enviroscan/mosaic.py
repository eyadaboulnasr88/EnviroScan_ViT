"""Paints video frames onto a north-up ground image. Also measures the area covered."""
import cv2
import numpy as np

from .geo import pixel_to_en, to_latlon

LIMIT = 6000  # pixels per side


class Mosaic:
    def __init__(self, cm_px):
        self.r = cm_px / 100                     # metres per pixel
        self.img = np.zeros((0, 0, 4), np.uint8)
        self.west = self.north = 0.0             # position of the top-left corner
        self.painted, self.version = 0, 0

    def paint(self, frame, pose, cm_px):
        h, w = frame.shape[:2]
        s = min(1.0, cm_px / (self.r * 100))     # shrink first, for a clean picture
        small = cv2.resize(frame, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        corners = [pixel_to_en(u, v, w, h, pose, cm_px) for u, v in ((0, 0), (w, 0), (w, h), (0, h))]
        es, ns = [c[0] for c in corners], [c[1] for c in corners]
        if not self._fit(min(es), max(es), min(ns), max(ns)):
            return
        dst = np.float32([[(e - self.west) / self.r, (self.north - n) / self.r] for e, n in corners])
        x0, y0 = np.floor(dst.min(0)).astype(int).clip(0)
        x1, y1 = np.ceil(dst.max(0)).astype(int)
        sh, sw = small.shape[:2]
        M = cv2.getAffineTransform(np.float32([[0, 0], [sw, 0], [sw, sh]]), dst[:3] - np.float32([x0, y0]))
        size = (int(x1 - x0), int(y1 - y0))
        warped = cv2.warpAffine(small, M, size)
        mask = cv2.warpAffine(np.full((sh, sw), 255, np.uint8), M, size, flags=cv2.INTER_NEAREST)
        roi = self.img[y0:y1, x0:x1]
        warped, mask = warped[:roi.shape[0], :roi.shape[1]], mask[:roi.shape[0], :roi.shape[1]]
        # The first view of a spot is kept: it is seen ahead of the walker, before
        # their feet and the stick come into the frame.
        fresh = (mask > 0) & (roi[..., 3] == 0)
        roi[fresh, :3] = warped[fresh]
        roi[fresh, 3] = 255
        self.painted += int(fresh.sum())
        self.version += 1

    def _fit(self, e0, e1, n0, n1):
        H, W = self.img.shape[:2]
        if W and e0 >= self.west and e1 <= self.west + W * self.r - self.r \
                and n1 <= self.north and n0 >= self.north - H * self.r + self.r:
            return True
        m = 5.0                                  # grow in 5 m steps
        west, north = e0 - m, n1 + m
        east, south = e1 + m, n0 - m
        if W:
            west = min(self.west, west if e0 < self.west else self.west)
            north = max(self.north, north if n1 > self.north else self.north)
            east = max(self.west + W * self.r, east if e1 > self.west + (W - 1) * self.r else -1e9)
            south = min(self.north - H * self.r, south if n0 < self.north - (H - 1) * self.r else 1e9)
        dx, dy = (round((self.west - west) / self.r), round((north - self.north) / self.r)) if W else (0, 0)
        W2, H2 = round((east - west) / self.r) + 2, round((north - south) / self.r) + 2
        if max(W2, H2) > LIMIT:
            return False
        new = np.zeros((H2, W2, 4), np.uint8)
        if W:
            new[dy:dy + H, dx:dx + W] = self.img
            west, north = self.west - dx * self.r, self.north + dy * self.r
        self.img, self.west, self.north = new, west, north
        return True

    @property
    def area_m2(self):
        return self.painted * self.r ** 2

    def bounds(self, origin):
        H, W = self.img.shape[:2]
        return [to_latlon(origin, self.west, self.north - H * self.r),
                to_latlon(origin, self.west + W * self.r, self.north)]
