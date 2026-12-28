"""The ground station's side of the link to the virtual drone."""
import asyncio
import json
import re
import struct
import time
import traceback

import cv2
import numpy as np
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .config import CFG
from .detector import get_detector
from .session import Session

RETRY_S = 30


class Live:
    def __init__(self):
        self.drones = {}            # address -> what the drone announced
        self.browsers = set()
        self.task = self.ws = self.session = None
        self.state = {"phase": "idle", "message": "", "session": None, "drone": None}

    # ---------- finding drones ----------
    async def listen(self):
        class Proto(asyncio.DatagramProtocol):
            def datagram_received(_, data, addr):
                try:
                    m = json.loads(data)
                    if m.get("app") == "enviroscan-drone":
                        self.drones[f"{addr[0]}:{int(m['port'])}"] = {
                            "name": str(m["name"])[:60], "flight": str(m["flight"])[:60], "seen": time.monotonic()}
                except (ValueError, KeyError, AttributeError, TypeError):
                    pass
        try:
            await asyncio.get_running_loop().create_datagram_endpoint(
                Proto, local_addr=("0.0.0.0", CFG["network"]["discovery_port"]))
        except OSError:
            print("Could not listen for drones. Type the drone's address on the page instead.")

    def found(self):
        now = time.monotonic()
        fresh = [{"address": a, "name": d["name"], "flight": d["flight"]}
                 for a, d in self.drones.items() if now - d["seen"] < 5]
        remote = [d for d in fresh if not d["address"].startswith("127.")]
        return remote or fresh

    # ---------- browsers ----------
    async def tell(self, msg):
        async def one(b):
            try:
                await asyncio.wait_for(b.send_bytes(msg) if isinstance(msg, bytes) else b.send_text(msg), 2)
            except Exception:
                self.browsers.discard(b)
        await asyncio.gather(*(one(b) for b in list(self.browsers)))

    async def set(self, phase, message="", **kw):
        self.state = {**self.state, "phase": phase, "message": message, **kw}
        await self.tell(json.dumps({"type": "state", **self.state}))

    # ---------- link ----------
    async def start(self, address, model_id, origin):
        address = address.strip().removeprefix("ws://").removeprefix("http://").rstrip("/")
        if not re.fullmatch(r"[A-Za-z0-9.\-]+(:\d{1,5})?", address):
            raise ValueError("Enter the drone's address like 192.168.1.20:8765.")
        if ":" not in address:
            address += f":{CFG['network']['drone_port']}"
        await self.stop()
        self.task = asyncio.create_task(self.run(address, model_id, origin))

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.task = None

    async def command(self, cmd):
        if self.ws:
            await self.ws.send(json.dumps({"cmd": cmd}))

    async def run(self, address, model_id, origin):
        await self.set("connecting", "Loading the model", session=None, drone=address)
        self.session = None
        try:
            await asyncio.to_thread(get_detector, model_id)
            lost = None
            while True:
                try:
                    await self.set("connecting" if lost is None else "reconnecting",
                                   f"Connecting to {address}")
                    async with connect(f"ws://{address}", max_size=2 ** 24, compression=None,
                                       open_timeout=5, ping_interval=5, ping_timeout=8, proxy=None) as ws:
                        self.ws, lost = ws, None
                        if await self.fly(ws, model_id, origin):
                            break
                        lost = time.monotonic()
                except (OSError, TimeoutError, WebSocketException) as e:
                    if self.session is None:
                        await self.set("error", f"No answer from {address}. Check that the drone program is running, "
                                       "and that both laptops are on the same network.")
                        return
                    lost = lost or time.monotonic()
                    if time.monotonic() - lost > RETRY_S:
                        break
                    await self.set("reconnecting", "Connection lost, trying again")
                    await asyncio.sleep(1)
                finally:
                    self.ws = None
        except asyncio.CancelledError:
            pass
        except Exception as e:
            traceback.print_exc()
            await self.set("error", str(e) if isinstance(e, (ValueError, FileNotFoundError))
                           else "The flight stopped because of a problem in the program. Details are in its window.")
        finally:
            s, self.session = self.session, None
            if s:
                await asyncio.to_thread(s.close)
                if self.state["phase"] != "error":
                    await self.set("ended", "Flight finished", session=s.id)
            elif self.state["phase"] != "error":
                await self.set("idle")

    async def fly(self, ws, model_id, origin):
        """Returns True when the flight has ended."""
        hello = json.loads(await asyncio.wait_for(ws.recv(), 5))
        if hello.get("type") != "hello":
            raise ValueError("That address is not an EnviroScan drone.")
        if self.session is None:
            self.session = await asyncio.to_thread(
                Session, "live", str(hello["flight"])[:80], model_id, float(hello["height_m"]), origin)
            await ws.send(json.dumps({"cmd": "start", "origin": origin}))
        else:
            await ws.send(json.dumps({"cmd": "resume", "origin": origin, "t": self.session.t}))
        await self.set("live", session=self.session.id)
        box, ready, end = [], asyncio.Event(), False

        async def reader():
            nonlocal end
            try:
                async for m in ws:
                    if isinstance(m, bytes):
                        box[:] = [m]            # only the newest frame matters
                    elif json.loads(m).get("type") == "end":
                        end = True
                        return
                    ready.set()
            finally:
                ready.set()

        rt = asyncio.create_task(reader())
        sent = -1
        try:
            while True:
                await ready.wait()
                ready.clear()
                if box:
                    head, jpg, res = await asyncio.to_thread(self.analyse, box.pop())
                    out = json.dumps({**head, **res, "type": "frame"}).encode()
                    await self.tell(struct.pack(">I", len(out)) + out + jpg)
                    if res["stats"]["total"] != sent:
                        sent = res["stats"]["total"]
                        await ws.send(json.dumps({"cmd": "count", "total": sent}))
                if rt.done() and not box:
                    return end
        finally:
            rt.cancel()
            await asyncio.gather(rt, return_exceptions=True)

    def analyse(self, msg):
        n = struct.unpack(">I", msg[:4])[0]
        head, jpg = json.loads(msg[4:4 + n]), msg[4 + n:]
        frame = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        res = self.session.process(frame, head["t"], head["cm_px"],
                                   {k: head[k] for k in ("east", "north", "yaw")})
        return head, jpg, res
