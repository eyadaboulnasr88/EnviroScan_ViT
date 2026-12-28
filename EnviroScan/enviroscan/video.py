"""ffmpeg helpers: clean input frames, playable output video."""
import subprocess

import cv2

FILTER = ("fps=30,scale='trunc(iw*min(1,1080/min(iw,ih))/2)*2':'trunc(ih*min(1,1080/min(iw,ih))/2)*2',"
          "format=yuv420p,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709")


def convert(src, dst, start=None, end=None):
    """Upright 8-bit H.264 at 30 fps, short side at most 1080, no sound or metadata.

    OpenCV shows 10-bit iPhone HDR clips washed out, so everything goes through here.
    """
    cut = (["-ss", str(start)] if start else []) + (["-to", str(end)] if end else [])
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *cut, "-i", str(src), "-map", "0:v:0", "-an",
                        "-map_metadata", "-1", "-vf", FILTER, "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "20", "-movflags", "+faststart", str(dst)],
                       capture_output=True, text=True)
    if r.returncode:
        raise ValueError("This file could not be read as a video.")


def looks_up(frame):
    """True when the top of the frame is blue sky, so the camera is not facing down."""
    s = cv2.resize(frame, (160, 160), interpolation=cv2.INTER_AREA)[:24]
    h = cv2.cvtColor(s, cv2.COLOR_BGR2HSV)
    return ((h[..., 0] > 90) & (h[..., 0] < 130) & (h[..., 1] > 50) & (h[..., 2] > 110)).mean() > 0.2


class Writer:
    """Writes an MP4 at a steady rate, repeating frames when input arrives late."""

    def __init__(self, path, fps):
        self.path, self.fps, self.n, self.p, self.size = path, fps, 0, None, None

    def add(self, frame, t):
        if self.p is None:
            h, w = frame.shape[0] // 2 * 2, frame.shape[1] // 2 * 2
            self.size = (w, h)
            self.p = subprocess.Popen(
                ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
                 "-r", str(self.fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                 "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(self.path)], stdin=subprocess.PIPE)
        w, h = self.size
        data = frame[:h, :w].tobytes()
        want = min(int(t * self.fps) + 1, self.n + 10 * self.fps)
        while self.n < want:
            self.p.stdin.write(data)
            self.n += 1

    def close(self):
        if self.p:
            self.p.stdin.close()
            self.p.wait()
            self.p = None
