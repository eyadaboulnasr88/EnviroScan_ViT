#!/usr/bin/env python3
"""
fly_route.py - flies the "camera on rails" drone along a list of waypoints.

HOW IT WORKS
  Gazebo offers a SERVICE called /world/heliopolis/set_pose. A service is
  a question-and-answer call (unlike a topic, which is a one-way broadcast):
      we send:   gz.msgs.Pose    {name: "drone", position, orientation}
      it answers: gz.msgs.Boolean {data: true}   ("done")
  Calling it 30 times a second with positions a little further along the
  route each time makes the drone glide smoothly, like animation frames.

  While it moves, we SUBSCRIBE to the drone's GPS topic and print lat/lon,
  which is exactly what the backend will forward to the Leaflet map later.

Run (with the world already running):
  python3 flight/fly_route.py            # fly the route once
  python3 flight/fly_route.py --loop     # keep flying it until Ctrl+C
"""
import argparse
import math
import time

from gz.transport13 import Node
from gz.msgs10.boolean_pb2 import Boolean
from gz.msgs10.navsat_pb2 import NavSat
from gz.msgs10.pose_pb2 import Pose

WORLD = "heliopolis"                 # <world name="..."> in the SDF
DRONE = "drone"                      # <name> given to the drone's <include>
SET_POSE = f"/world/{WORLD}/set_pose"
NAVSAT_TOPIC = "/heliopolis/drone/navsat"

RATE_HZ = 30                         # pose updates per second (smooth to the eye, cheap)
CLIMB_SPEED = 2.0                    # m/s for take-off and landing
TURN_RATE = math.radians(90)         # rad/s when turning on the spot
ALT = 15.0                           # cruise altitude in metres above the street

# The route, in world metres (x = east, y = north, z = up). (0,0) is the junction.
ROUTE = [
    (-70.0, 0.0, 0.2),     # start: sitting on the median, west end
    (-70.0, 0.0, ALT),     # take off straight up
    (0.0, 0.0, ALT),       # fly east along the boulevard to the junction
    (0.0, 40.0, ALT),      # turn north up the side street
    (0.0, 0.0, ALT),       # come back to the junction
    (70.0, 0.0, ALT),      # continue east to the end of the boulevard
    (70.0, 0.0, 0.2),      # land on the median
]


class Drone:
    def __init__(self, cruise_speed):
        self.node = Node()           # our connection to gz-transport (like `gz topic` but in Python)
        self.cruise = cruise_speed
        self.x, self.y, self.z = ROUTE[0]
        self.yaw = 0.0               # heading in radians, 0 = facing east
        self.gps = None              # latest NavSat message
        self.last_print = 0.0
        self.failed_since = None     # when set_pose started failing (None = all good)
        # subscribe(): Gazebo calls on_gps() in a background thread for every message.
        self.node.subscribe(NavSat, NAVSAT_TOPIC, self.on_gps)

    def on_gps(self, msg: NavSat):
        self.gps = msg               # just remember it; printing happens in the main loop

    # ---- talking to Gazebo -------------------------------------------------
    def send_pose(self):
        req = Pose()
        req.name = DRONE
        req.position.x, req.position.y, req.position.z = self.x, self.y, self.z
        # Orientation is a quaternion. For a pure turn around the vertical
        # axis by angle yaw: w = cos(yaw/2), z = sin(yaw/2), x = y = 0.
        req.orientation.w = math.cos(self.yaw / 2)
        req.orientation.z = math.sin(self.yaw / 2)
        ok, rep = self.node.request(SET_POSE, req, Pose, Boolean, 500)    # wait max 500 ms
        if ok and rep.data:
            self.failed_since = None
            return
        # A single missed reply is normal: e.g. the first time someone watches
        # the camera, Gazebo freezes ~1-2 s while the GPU prepares. Skip this
        # frame (the next one jumps to the right place) and only give up if
        # Gazebo stays silent for 5 s - then it's really gone.
        now = time.monotonic()
        if self.failed_since is None:
            self.failed_since = now
            print("  (Gazebo is busy, skipping frames...)")
        elif now - self.failed_since > 5.0:
            raise RuntimeError(f"{SET_POSE} not answering - is the world running and is the model named '{DRONE}'?")

    def report(self, label):
        now = time.monotonic()
        if now - self.last_print < 1.0:          # print once per second, not 30x
            return
        self.last_print = now
        g = (f"GPS {self.gps.latitude_deg:.6f}, {self.gps.longitude_deg:.6f}  alt {self.gps.altitude:5.1f} m"
             if self.gps else "GPS (waiting...)")
        print(f"{label:<22} x={self.x:6.1f} y={self.y:6.1f} z={self.z:5.1f}  |  {g}")

    # ---- motion ------------------------------------------------------------
    def run_frames(self, duration, update, label):
        """Call update(fraction) RATE_HZ times per second for `duration` seconds.
        We schedule each frame at a fixed time (not 'sleep 1/30 after each
        frame'), so small delays don't add up and the speed stays exact."""
        dt = 1.0 / RATE_HZ
        frames = max(1, int(duration * RATE_HZ))
        next_tick = time.monotonic()
        for i in range(1, frames + 1):
            update(i / frames)
            self.send_pose()
            self.report(label)
            next_tick += dt
            time.sleep(max(0.0, next_tick - time.monotonic()))

    def turn_to(self, heading, label):
        diff = math.atan2(math.sin(heading - self.yaw), math.cos(heading - self.yaw))  # shortest way round
        if abs(diff) < 1e-3:
            return
        start = self.yaw
        def update(f):
            self.yaw = start + diff * f
        self.run_frames(abs(diff) / TURN_RATE, update, label)

    def move_to(self, target, label):
        x0, y0, z0 = self.x, self.y, self.z
        x1, y1, z1 = target
        horizontal = math.hypot(x1 - x0, y1 - y0)
        if horizontal > 0.01:
            self.turn_to(math.atan2(y1 - y0, x1 - x0), "turning")   # face where we're going
        dist = math.dist((x0, y0, z0), target)
        speed = self.cruise if horizontal > 0.01 else CLIMB_SPEED
        def update(f):
            # "Smoothstep" easing: starts slow, speeds up, slows down at the
            # waypoint -> no jerky starts/stops in the camera video.
            s = f * f * (3 - 2 * f)
            self.x, self.y, self.z = x0 + (x1 - x0) * s, y0 + (y1 - y0) * s, z0 + (z1 - z0) * s
        # Smoothstep's average speed equals the linear one, so the duration is simply dist/speed.
        self.run_frames(dist / speed, update, label)

    def fly(self, loop):
        print(f"Placing drone at start {ROUTE[0]} ...")
        self.send_pose()
        time.sleep(1.0)                          # give the GPS a moment to report
        while True:
            for i, wp in enumerate(ROUTE[1:], start=1):
                label = ("taking off" if i == 1 else "landing" if i == len(ROUTE) - 1
                         else f"to waypoint {i}/{len(ROUTE) - 1}")
                self.move_to(wp, label)
            print("Route complete.")
            if not loop:
                return
            self.x, self.y, self.z = ROUTE[0]    # jump back to the start and go again
            self.yaw = 0.0
            self.send_pose()


def main():
    ap = argparse.ArgumentParser(description="Fly the Heliopolis drone along its waypoints.")
    ap.add_argument("--loop", action="store_true", help="repeat the route until Ctrl+C")
    ap.add_argument("--speed", type=float, default=5.0, help="cruise speed in m/s (default 5)")
    args = ap.parse_args()
    drone = Drone(args.speed)
    try:
        drone.fly(args.loop)
    except KeyboardInterrupt:
        print(f"\nStopped. Drone left hovering at x={drone.x:.1f} y={drone.y:.1f} z={drone.z:.1f}")


if __name__ == "__main__":
    main()
