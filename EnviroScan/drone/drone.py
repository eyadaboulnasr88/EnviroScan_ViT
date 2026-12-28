"""EnviroScan virtual drone: replays a prepared flight over the network.

  python drone.py                 # plays the first flight in flights/
  python drone.py --flight street-1

This folder is all the replay laptop needs. Every message carries one video frame
together with the location at that moment, so the two can never drift apart. The
ground station sends back commands and the running litter count.
"""
import argparse
import asyncio
import json
import math
import socket
import struct
import time
from http import HTTPStatus
from pathlib import Path

import cv2
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

HERE = Path(__file__).resolve().parent
M_PER_DEG_LAT = 111_320.0


class Flight:
    def __init__(self, folder):
        self.info = json.loads((folder / "flight.json").read_text())
        self.video = str(folder / "video.mp4")
        self.origin = {"lat": 30.0444, "lon": 31.2357, "heading": 0.0}
        self.pos, self.playing, self.since = 0.0, False, 0.0
        self.cap, self.frame_no, self.fps = None, 0, 30.0

    def now(self):
        p = self.pos + (time.monotonic() - self.since if self.playing else 0)
        return min(p, self.info["duration"])

    def play(self, on):
        self.pos, self.since, self.playing = self.now(), time.monotonic(), on

    def seek(self, t):
        self.pos, self.since, self.cap = max(0.0, t), time.monotonic(), None

    def restart(self):
        self.seek(0.0)
        self.playing = True

    def set_origin(self, o):
        self.origin = {k: float((o or {}).get(k, v)) for k, v in self.origin.items()}

    def frame_at(self, t):
        """Decode forward to time t. Called in a worker thread."""
        if self.cap is None:
            cap = cv2.VideoCapture(self.video)
            self.fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
            self.frame_no = int(t * self.fps)
            if self.frame_no:
                cap.set(cv2.CAP_PROP_POS_FRAMES, self.frame_no)
            self.cap = cap
        target = int(t * self.fps)
        ok = False
        while self.frame_no <= target:
            if not self.cap.grab():
                break
            ok, self.frame_no = True, self.frame_no + 1
        return self.cap.retrieve()[1] if ok else None

    def telemetry(self, t):
        ps, hz = self.info["poses"], self.info["pose_hz"]
        i = min(int(t * hz), len(ps) - 1)
        j = min(i + 1, len(ps) - 1)
        k = min(max(t * hz - i, 0), 1)
        a, b = ps[i], ps[j]
        e, n = a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k
        yaw = a[2] + ((b[2] - a[2] + 180) % 360 - 180) * k
        g = max(0, i - 5)                      # speed over the last half second
        speed = math.dist(ps[g][:2], ps[i][:2]) / max((i - g) / hz, 1 / hz)
        H = math.radians(self.origin["heading"])
        east, north = e * math.cos(H) + n * math.sin(H), -e * math.sin(H) + n * math.cos(H)
        lat = self.origin["lat"] + north / M_PER_DEG_LAT
        lon = self.origin["lon"] + east / (M_PER_DEG_LAT * math.cos(math.radians(self.origin["lat"])))
        return {"type": "frame", "t": round(t, 3), "duration": self.info["duration"], "playing": self.playing,
                "lat": lat, "lon": lon, "east": round(east, 3), "north": round(north, 3),
                "yaw": round((yaw + self.origin["heading"]) % 360, 2), "alt_m": self.info["height_m"],
                "speed_mps": round(speed, 2), "simulated_location": True}


class Drone:
    def __init__(self, flight, a):
        self.f, self.a = flight, a
        self.station, self.monitors, self.count = None, set(), 0
        self.ips = ["127.0.0.1"] if a.local else my_ips()

    async def handler(self, ws):
        if ws.request.path == "/monitor":
            self.monitors.add(ws)
            try:
                await self.tell()
                await ws.wait_closed()
            finally:
                self.monitors.discard(ws)
            return
        if self.station is not None:
            await self.station.close(1000, "replaced")
        self.station = ws
        print("Ground station connected:", ws.remote_address[0])
        i = self.f.info
        await ws.send(json.dumps({"type": "hello", "name": self.a.name, "flight": i["name"],
                                  "duration": i["duration"], "height_m": i["height_m"]}))
        sender = asyncio.create_task(self.stream(ws))
        try:
            async for msg in ws:
                await self.command(json.loads(msg))
        except (ConnectionClosed, ValueError):
            pass
        finally:
            sender.cancel()
            if self.station is ws:
                self.station = None
                self.f.play(False)             # hold position until the link is back
                print("Ground station disconnected.")
                await self.tell()

    async def command(self, m):
        c = m.get("cmd")
        if c == "start":
            self.f.set_origin(m.get("origin"))
            self.count = 0
            self.f.restart()
        elif c in ("resume", "pause"):
            if "t" in m:                       # link is back: carry on from the last frame that arrived
                self.f.set_origin(m.get("origin"))
                self.f.seek(float(m["t"]))
            self.f.play(c == "resume")
        elif c == "count":
            self.count = int(m["total"])
        await self.tell()

    async def tell(self, jpg=None):
        info = {"connected": self.station is not None, "playing": self.f.playing, "t": round(self.f.now(), 1),
                "duration": self.f.info["duration"], "flight": self.f.info["name"], "count": self.count,
                "addresses": [f"{ip}:{self.a.port}" for ip in self.ips]}
        for m in list(self.monitors):
            try:
                await m.send(json.dumps(info))
                if jpg:
                    await m.send(jpg)
            except ConnectionClosed:
                self.monitors.discard(m)

    async def stream(self, ws):
        f, ended = self.f, False
        while True:
            t0 = time.monotonic()
            if f.playing:
                ended = False
                t = f.now()
                img = await asyncio.to_thread(f.frame_at, t)
                if img is not None:
                    s = min(1.0, self.a.width / min(img.shape[:2]))
                    tel = f.telemetry(t)
                    tel["cm_px"] = f.info["cm_px"] / s
                    ok, jpg = await asyncio.to_thread(encode, img, s, self.a.quality)
                    head = json.dumps(tel).encode()
                    await ws.send(struct.pack(">I", len(head)) + head + jpg)
                    await self.tell(jpg)
                if t >= f.info["duration"]:
                    f.play(False)
                    if not ended:
                        ended = True
                        await ws.send(json.dumps({"type": "end"}))
                        await self.tell()
            await asyncio.sleep(max(0.005, 1 / self.a.fps - (time.monotonic() - t0)))


def encode(img, s, q):
    if s < 1:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    ok, b = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])
    return ok, b.tobytes()


def my_ips():
    ips = set()
    try:
        ips |= {i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        pass
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))            # sends nothing; only asks which network card is used
        ips.add(s.getsockname()[0])
    except OSError:
        pass
    finally:
        s.close()
    return sorted(ip for ip in ips if not ip.startswith("127.")) or ["127.0.0.1"]


async def beacon(a, flight):
    """Announce this drone on the local network so the ground station can list it."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    msg = json.dumps({"app": "enviroscan-drone", "name": a.name, "port": a.port,
                      "flight": flight.info["name"]}).encode()
    while True:
        targets = {"255.255.255.255", "127.0.0.1"} | {ip.rsplit(".", 1)[0] + ".255" for ip in my_ips()}
        for t in targets:
            try:
                s.sendto(msg, (t, a.discovery_port))
            except OSError:
                pass
        await asyncio.sleep(1.5)


def page(connection, request):
    if request.headers.get("Upgrade", "").lower() == "websocket":
        return None
    body = (HERE / "monitor.html").read_bytes()
    return Response(HTTPStatus.OK, "OK", Headers({"Content-Type": "text/html; charset=utf-8",
                    "Content-Length": str(len(body)), "Connection": "close"}), body)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--flight", help="folder name inside flights/")
    ap.add_argument("--name", default="Virtual drone")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--discovery-port", type=int, default=8766)
    ap.add_argument("--fps", type=float, default=10, help="frames sent per second")
    ap.add_argument("--width", type=int, default=720, help="short side of the sent video, in pixels")
    ap.add_argument("--quality", type=int, default=80, help="JPEG quality, 1 to 100")
    ap.add_argument("--local", action="store_true",
                    help="only for a ground station on this same laptop: not visible on the network")
    a = ap.parse_args()
    ready = sorted(p.parent.name for p in (HERE / "flights").glob("*/flight.json"))
    if not ready:
        raise SystemExit("No flights yet. Run tools/prepare_flight.py on the ground station first.")
    if a.flight and a.flight not in ready:
        raise SystemExit(f"No flight called {a.flight}. Available: {', '.join(ready)}")
    flight = Flight(HERE / "flights" / (a.flight or ready[0]))
    d = Drone(flight, a)
    async with serve(d.handler, "127.0.0.1" if a.local else "0.0.0.0", a.port, process_request=page, max_size=2 ** 16, compression=None):
        print(f"Virtual drone ready with flight '{flight.info['name']}' ({flight.info['duration']} s).")
        print("Ground station address:", " or ".join(f"{ip}:{a.port}" for ip in d.ips))
        print(f"Drone screen: http://localhost:{a.port}")
        await (asyncio.Event().wait() if a.local else beacon(a, flight))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except OSError as e:
        raise SystemExit("The drone could not start. If it is already running in another window, use that one. "
                         f"({e})")
