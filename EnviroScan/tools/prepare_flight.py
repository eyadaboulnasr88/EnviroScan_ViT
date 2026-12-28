"""Turn a walking video into a flight the virtual drone laptop can replay.

  .venv/bin/python tools/prepare_flight.py ~/Desktop/Test_Data/IMG_7274.MOV --name street-1

Writes drone/flights/<name>/ with a converted video and flight.json, the simulated
location track. The track follows the real camera motion measured from the video.
"""
import argparse
import json
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from enviroscan.config import CFG, ROOT, image_cm_px  # noqa: E402
from enviroscan.motion import Motion, Odometry  # noqa: E402
from enviroscan.video import convert, looks_up  # noqa: E402

STEP = 3  # one position every 3 video frames = 10 per second


def scan(path, height_m):
    """Positions relative to the start, and whether each one faces the ground."""
    v, m, o = cv2.VideoCapture(str(path)), Motion(), Odometry()
    poses, down, i = [], [], 0
    while v.grab():
        if i % STEP == 0:
            f = v.retrieve()[1]
            h, w = f.shape[:2]
            A, _ = m.update(f)
            down.append(not looks_up(f))
            p = o.update(A, w, h, image_cm_px(w, h, height_m)) if down[-1] else o.pose
            poses.append([round(p["east"], 3), round(p["north"], 3), round(p["yaw"], 2)])
        i += 1
    return poses, down, w, h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--name", required=True)
    ap.add_argument("--height", type=float, default=CFG["camera"]["ref_height_m"], help="camera height in metres")
    ap.add_argument("--start", type=float, help="cut: start time in seconds")
    ap.add_argument("--end", type=float, help="cut: end time in seconds (default: stop when the camera tilts up)")
    a = ap.parse_args()
    if Path(a.name).name != a.name or a.name.startswith("."):
        ap.error("--name must be a plain folder name")
    out = ROOT / "drone/flights" / a.name
    out.mkdir(parents=True, exist_ok=True)
    print("Converting the video...")
    convert(a.video, out / "video.mp4", a.start, a.end)
    print("Measuring the camera motion...")
    poses, down, w, h = scan(out / "video.mp4", a.height)
    keep = max((i for i, d in enumerate(down) if d), default=0) + 1
    if a.end is None and keep < len(poses):
        keep = max(1, keep - 10)  # also drop the second in which the camera is tilting
        print(f"The camera tilts up at the end, so the flight stops at {keep / 10:.1f} s.")
        poses = poses[:keep]
    flight = {"name": a.name, "duration": round(len(poses) / 10, 1), "pose_hz": 10, "width": w, "height": h,
              "height_m": a.height, "cm_px": image_cm_px(w, h, a.height), "poses": poses}
    (out / "flight.json").write_text(json.dumps(flight))
    print(f"Ready: {out}  ({flight['duration']} s)")


if __name__ == "__main__":
    main()
