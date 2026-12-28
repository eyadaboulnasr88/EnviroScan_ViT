"""Runs the virtual drone program on this laptop, for a demo without a second one."""
import socket
import subprocess
import sys
import time

from .config import CFG, ROOT

FOLDER = ROOT / "drone"


def answers(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


class LocalDrone:
    def __init__(self):
        self.p = None

    def flights(self):
        return sorted(p.parent.name for p in (FOLDER / "flights").glob("*/flight.json"))

    def start(self, flight):
        """Start the drone and return its address once it answers."""
        if flight not in self.flights():
            raise ValueError("There is no prepared flight on this laptop yet. "
                             "Make one with tools/prepare_flight.py, then reload this page.")
        self.stop()
        first = CFG["network"]["local_drone_port"]
        port = next((p for p in range(first, first + 20) if not answers(p)), None)
        if port is None:
            raise ValueError("No free port for the drone on this laptop.")
        self.p = subprocess.Popen([sys.executable, "-u", str(FOLDER / "drone.py"), "--local", "--flight", flight,
                                   "--port", str(port), "--name", "This laptop"], stdout=subprocess.DEVNULL)
        end = time.monotonic() + 15
        while time.monotonic() < end and self.p.poll() is None:
            if answers(port):
                return f"127.0.0.1:{port}"
            time.sleep(0.1)
        self.stop()
        raise ValueError("The drone program could not start on this laptop. Details are in the program's window.")

    def stop(self):
        if self.p and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(3)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        self.p = None
