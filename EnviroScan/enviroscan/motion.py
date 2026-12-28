"""Camera motion measured from the video itself.

Corners on the ground are followed from one frame to the next. The dominant
movement (shift + rotation + small zoom) is the camera moving over the ground.
It is used to count each piece once and to drive the simulated location.
"""
import math

import cv2
import numpy as np

WORK = 360  # frames are shrunk to this short side: fast, and enough for motion


class Motion:
    def __init__(self):
        self.prev = self.before = None
        self.s = 1.0

    def update(self, frame):
        """Return (A, ok): 2x3 matrix taking previous-frame pixels to this frame."""
        s = WORK / min(frame.shape[:2])
        g = cv2.cvtColor(cv2.resize(frame, None, fx=s, fy=s, interpolation=cv2.INTER_AREA),
                         cv2.COLOR_BGR2GRAY)
        prev, self.prev, self.before, self.s = self.prev, g, self.prev, s
        eye = np.float64([[1, 0, 0], [0, 1, 0]])
        if prev is None or prev.shape != g.shape:
            return eye, True
        p0 = cv2.goodFeaturesToTrack(prev, 500, 0.01, 7)
        if p0 is None or len(p0) < 20:
            return eye, False
        p1, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, p0, None, winSize=(25, 25), maxLevel=4)
        good = st.ravel() == 1
        if good.sum() < 20:
            return eye, False
        A, inl = cv2.estimateAffinePartial2D(p0[good], p1[good], ransacReprojThreshold=2.0)
        if A is None:
            return eye, False
        zoom, _ = zoom_turn(A)
        ok = inl.mean() > 0.35 and 0.85 < zoom < 1.18
        if not ok:
            return eye, False
        A[:, 2] /= s
        return A, True

    def follow(self, points, guess):
        """Follow single points by their own image patch, starting from the ground motion.

        This corrects for lens distortion and height. Points outside the view, or
        that cannot be followed there and back, keep the ground motion.
        """
        if self.before is None or self.before.shape != self.prev.shape:
            return guess
        opt = {"winSize": (17, 17), "maxLevel": 2}
        p0 = np.float32(points).reshape(-1, 1, 2) * self.s
        g0 = np.float32(guess).reshape(-1, 1, 2) * self.s
        p1, ok, _ = cv2.calcOpticalFlowPyrLK(self.before, self.prev, p0, g0.copy(),
                                             flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **opt)
        back, ok2, _ = cv2.calcOpticalFlowPyrLK(self.prev, self.before, p1, p0.copy(),
                                                flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **opt)
        h, w = self.prev.shape
        inside = ((p0 > 4) & (p0 < [w - 4, h - 4]) & (p1 > 4) & (p1 < [w - 4, h - 4])).all((1, 2))
        good = inside & (ok.ravel() == 1) & (ok2.ravel() == 1) & (np.abs(back - p0).max((1, 2)) < 1)
        return [tuple((p1[i, 0] / self.s).tolist()) if good[i] else guess[i] for i in range(len(guess))]


def zoom_turn(A):
    return math.hypot(A[0, 0], A[1, 0]), math.degrees(math.atan2(A[1, 0], A[0, 0]))


def apply(A, x, y):
    return A[0, 0] * x + A[0, 1] * y + A[0, 2], A[1, 0] * x + A[1, 1] * y + A[1, 2]


class Odometry:
    """Adds up camera motion into a path in metres (east, north, compass heading)."""

    def __init__(self, heading=0.0):
        self.pose = {"east": 0.0, "north": 0.0, "yaw": float(heading)}
        self.distance = 0.0

    def update(self, A, w, h, cm_px):
        # where the centre of this frame was, in the previous frame
        x, y = apply(cv2.invertAffineTransform(A), w / 2, h / 2)
        right, fwd = (x - w / 2) * cm_px / 100, (h / 2 - y) * cm_px / 100
        yaw = math.radians(self.pose["yaw"])
        de = right * math.cos(yaw) + fwd * math.sin(yaw)
        dn = -right * math.sin(yaw) + fwd * math.cos(yaw)
        self.pose["east"] += de
        self.pose["north"] += dn
        self.pose["yaw"] = (self.pose["yaw"] - zoom_turn(A)[1]) % 360
        self.distance += math.hypot(de, dn)
        return dict(self.pose)
