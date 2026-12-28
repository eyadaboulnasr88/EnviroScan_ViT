"""Counts each piece of litter once.

Every remembered piece is moved along with the ground from frame to frame, even
after it leaves the view. A detection that lands on a remembered piece is the
same piece; one that lands on empty ground starts a new candidate.

Things that travel with the camera instead of the ground (the walker's hands and
shoes) are recognised by that and are not counted.
"""
import math

from .motion import apply, zoom_turn

REJOIN_CM = 25      # a re-found piece may be this far from where it was expected
CARRIED_CM = 30     # ground must move this far before "carried" can be judged
CARRIED_RATIO = 0.6


class Track:
    def __init__(self, box, t):
        self.box, self.conf, self.t = list(box[:4]), float(box[4]), t
        self.hits, self.id, self.born = 1, None, t
        self.ground = [0.0, 0.0]    # how far the ground moved under it, in pixels
        self.slip = [0.0, 0.0]      # how far it moved against the ground
        self.carried = False

    @property
    def centre(self):
        return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2


class Tracker:
    def __init__(self, min_hits=3, memory_s=20):
        self.min_hits, self.memory_s = min_hits, memory_s
        self.tracks, self.next_id = [], 1
        self.removed = []           # ids taken back in the latest update
        self.count = 0

    def move(self, A, flow=None):
        """Move every piece with the ground. `flow` refines the pieces still in view."""
        zoom, _ = zoom_turn(A)
        ground = [apply(A, *tr.centre) for tr in self.tracks]
        points = flow([tr.centre for tr in self.tracks], ground) if flow and self.tracks else ground
        for tr, g, p in zip(self.tracks, ground, points):
            x, y = tr.centre
            tr.ground = [tr.ground[0] + g[0] - x, tr.ground[1] + g[1] - y]
            tr.slip = [tr.slip[0] + p[0] - g[0], tr.slip[1] + p[1] - g[1]]
            w, h = (tr.box[2] - tr.box[0]) * zoom / 2, (tr.box[3] - tr.box[1]) * zoom / 2
            tr.box = [p[0] - w, p[1] - h, p[0] + w, p[1] + h]

    def update(self, boxes, t, cm_px, match_cm=8):
        """Match detections. Returns [(track, is_new)] for every detection, in order."""
        pairs, self.removed = [], []
        for i, b in enumerate(boxes):
            for j, tr in enumerate(self.tracks):
                d, iou = closeness(b, tr.box)
                size = max(b[2] - b[0], b[3] - b[1], tr.box[2] - tr.box[0], tr.box[3] - tr.box[1])
                # allow more drift for pieces that have been out of sight for longer
                gate = max(match_cm / cm_px, 0.5 * size) * (1 + min(t - tr.t, 5) * 0.3)
                if iou > 0.2 or d < gate:
                    pairs.append((d / gate - iou, i, j))
        out, used = {}, set()
        for _, i, j in sorted(pairs):
            if i in out or j in used:
                continue
            used.add(j)
            tr = self.tracks[j]
            cx, cy = tr.centre
            tr.box, tr.conf, tr.t = list(boxes[i][:4]), float(boxes[i][4]), t
            tr.slip = [tr.slip[0] + tr.centre[0] - cx, tr.slip[1] + tr.centre[1] - cy]
            tr.hits += 1
            out[i] = tr
        for i, b in enumerate(boxes):
            if i not in out:
                out[i] = Track(b, t)
                self.tracks.append(out[i])
        new = set()
        for tr in out.values():
            self._judge(tr, cm_px)
            if tr.id is None and not tr.carried and tr.hits >= self.min_hits:
                old = self._lost_near(tr, t, REJOIN_CM / cm_px)
                if old:
                    tr.id = old.id
                    self.tracks.remove(old)
                else:
                    tr.id, self.next_id, self.count = self.next_id, self.next_id + 1, self.count + 1
                    new.add(id(tr))
        self.tracks = [tr for tr in self.tracks
                       if t - tr.t < (self.memory_s if tr.id else 1.0)]
        return [(out[i], id(out[i]) in new) for i in range(len(boxes))]

    def _judge(self, tr, cm_px):
        g = math.hypot(*tr.ground)
        if tr.carried or g * cm_px < CARRIED_CM:
            return
        # +1: moved exactly against the ground, so it stayed fixed to the camera
        r = -(tr.slip[0] * tr.ground[0] + tr.slip[1] * tr.ground[1]) / g ** 2
        if r > CARRIED_RATIO:
            tr.carried = True
            if tr.id:
                self.removed.append(tr.id)
                self.count -= 1
                tr.id = None

    def _lost_near(self, tr, t, reach):
        """A counted piece, unseen since before this one appeared, at about the same spot."""
        best = None
        for o in self.tracks:
            if o.id and o is not tr and o.t < tr.born:
                d, _ = closeness(tr.box, o.box)
                if d < reach:
                    best, reach = o, d
        return best


def closeness(a, b):
    d = (((a[0] + a[2] - b[0] - b[2]) / 2) ** 2 + ((a[1] + a[3] - b[1] - b[3]) / 2) ** 2) ** 0.5
    iw, ih = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    inter = max(iw, 0) * max(ih, 0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return d, inter / union if union > 0 else 0
