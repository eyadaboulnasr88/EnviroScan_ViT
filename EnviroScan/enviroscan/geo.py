"""Flat-ground geometry for a camera that points straight down."""
import math

M_PER_DEG_LAT = 111_320.0


def to_latlon(origin, east, north):
    return (origin["lat"] + north / M_PER_DEG_LAT,
            origin["lon"] + east / (M_PER_DEG_LAT * math.cos(math.radians(origin["lat"]))))


def pixel_to_en(u, v, w, h, pose, cm_px):
    """East/north metres of an image pixel. pose: east, north, yaw (compass degrees)."""
    right, fwd = (u - w / 2) * cm_px / 100, (h / 2 - v) * cm_px / 100
    y = math.radians(pose["yaw"])
    return (pose["east"] + right * math.cos(y) + fwd * math.sin(y),
            pose["north"] - right * math.sin(y) + fwd * math.cos(y))
