import math

import cv2
import numpy as np

from enviroscan.config import image_cm_px
from enviroscan.detector import merge, starts
from enviroscan.geo import pixel_to_en
from enviroscan.mosaic import Mosaic
from enviroscan.motion import Motion, Odometry
from enviroscan.tracker import Tracker


def ground(size=3000):
    rng = np.random.default_rng(1)
    g = cv2.resize(rng.integers(0, 255, (size // 12, size // 12, 3), np.uint8), (size, size))
    return cv2.GaussianBlur(g, (0, 0), 2)


def view(g, x, y, yaw=0, w=720, h=810):
    """Camera above ground pixel (x, y), turned clockwise by yaw degrees."""
    a = math.radians(yaw)
    R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    M = np.hstack([R, (np.array([x, y]) - R @ [w / 2, h / 2])[:, None]])
    return cv2.warpAffine(g, M, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)


def test_scale():
    assert math.isclose(image_cm_px(1920, 1080, 3.5), 0.45)
    assert math.isclose(image_cm_px(1080, 1214, 7), 0.9)      # cropped clip, twice as high
    assert math.isclose(image_cm_px(4032, 3024, 3.5, photo=True), 0.45 * 1920 / 4032)


def test_odometry_follows_the_camera():
    g, m, o = ground(), Motion(), Odometry()
    for i in range(41):                                       # 400 px up, 200 px right = 4 m north, 2 m east
        A, ok = m.update(view(g, 1000 + 5 * i, 2000 - 10 * i))
        assert ok
        o.update(A, 720, 810, 1.0)
    assert abs(o.pose["north"] - 4) < 0.1 and abs(o.pose["east"] - 2) < 0.1


def test_odometry_turns_clockwise():
    g, m, o = ground(), Motion(), Odometry()
    for i in range(31):
        o.update(m.update(view(g, 1500, 1500, yaw=3 * i))[0], 720, 810, 1.0)
    assert abs(o.pose["yaw"] - 90) < 2


def test_pixel_position_with_heading():
    e, n = pixel_to_en(360, 0, 720, 800, {"east": 0, "north": 0, "yaw": 90}, 1.0)
    assert math.isclose(e, 4) and abs(n) < 1e-9               # top of the frame is ahead: east


def test_same_piece_counted_once_even_after_leaving_view():
    t = Tracker(min_hits=3)
    shift = np.float64([[1, 0, 0], [0, 1, 40]])
    x, y, now = 100.0, 100.0, 0.0
    for step in [shift] * 20 + [np.float64([[1, 0, 0], [0, 1, -40]])] * 20:
        t.move(step)
        y += step[1, 2]
        now += 0.1
        boxes = np.float32([[x, y, x + 20, y + 20, 0.9]]) if y < 500 else np.zeros((0, 5), np.float32)
        t.update(boxes, now, 1.0)
    assert t.count == 1


def test_neighbours_stay_separate_and_blips_are_ignored():
    t = Tracker(min_hits=3)
    for i in range(5):
        b = [[0, 0, 20, 20, .9], [40, 0, 60, 20, .9]] + ([[300, 300, 320, 320, .9]] if i == 2 else [])
        t.update(np.float32(b), i / 10, 1.0)
    assert t.count == 2


def test_tiles_cover_and_merge():
    s = starts(1700)
    assert s[0] == 0 and s[-1] + 640 == 1700 and all(b - a <= 640 for a, b in zip(s, s[1:]))
    out = merge(np.float32([[0, 0, 10, 10, .5], [1, 0, 11, 10, .9], [50, 50, 60, 60, .4]]))
    assert len(out) == 2 and out[0][4] == np.float32(.9)


def test_covered_area_counts_overlap_once():
    g, m = ground(), Mosaic(2.0)
    f = view(g, 1500, 1500)
    for _ in range(3):
        m.paint(f, {"east": 0, "north": 0, "yaw": 0}, 1.0)
    assert abs(m.area_m2 - 7.2 * 8.1) < 1.5
    m.paint(f, {"east": 30, "north": -20, "yaw": 45}, 1.0)    # forces the canvas to grow
    assert abs(m.area_m2 - 2 * 7.2 * 8.1) < 3


def test_things_carried_by_the_walker_are_taken_back():
    t, down = Tracker(min_hits=3), np.float64([[1, 0, 0], [0, 1, 10]])
    y = 100
    for i in range(12):                                       # the ground moves, the shoe does not
        t.move(down)
        y += 10
        t.update(np.float32([[300, 400, 330, 430, .9], [100, y, 120, y + 20, .9]]), i / 10, 1.0)
    assert t.count == 1


def test_piece_found_again_slightly_off_keeps_its_number():
    t, still = Tracker(min_hits=3), np.float64([[1, 0, 0], [0, 1, 0]])
    for i in range(30):
        t.move(still)
        x = 100 if i < 5 else 122
        seen = i < 5 or i > 9
        t.update(np.float32([[x, 100, x + 12, 112, .9]] if seen else np.zeros((0, 5))), i / 10, 1.0)
    assert t.count == 1
