"""EnviroScan ground station.   python -m enviroscan.server"""
import argparse
import asyncio
import csv
import io
import json
import re
import shutil
import socket
import threading
import time
import urllib.request
import uuid
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import jobs, session
from .config import CFG, DATA, ROOT, model_list
from .live import Live
from .local_drone import LocalDrone

live = Live()
local = LocalDrone()


@asynccontextmanager
async def lifespan(_):
    session.ROOT.mkdir(parents=True, exist_ok=True)
    (DATA / "uploads").mkdir(exist_ok=True)
    await live.listen()
    yield
    await live.stop()
    local.stop()


app = FastAPI(title="EnviroScan", lifespan=lifespan)


class Origin(BaseModel):
    lat: float = Field(CFG["start"]["lat"], ge=-85, le=85)
    lon: float = Field(CFG["start"]["lon"], ge=-180, le=180)
    heading: float = Field(CFG["start"]["heading"], ge=0, le=360)


class Connect(BaseModel):
    address: str
    model: str
    origin: Origin = Origin()


class ConnectLocal(BaseModel):
    flight: str
    model: str
    origin: Origin = Origin()


class Command(BaseModel):
    cmd: str


class Review(BaseModel):
    status: str


def check_model(mid):
    m = next((m for m in model_list() if m["id"] == mid), None)
    if not m:
        raise HTTPException(400, "Unknown model.")
    if not m["available"]:
        raise HTTPException(400, f"{m['name']} has no weights yet. Put them at {CFG['models'][mid]['path']}.")


@app.get("/api/state")
def state():
    return {"models": model_list(), "default_model": CFG["default_model"], "start": CFG["start"],
            "height_m": CFG["camera"]["ref_height_m"], "drones": live.found(), "flights": local.flights(), "live": live.state}


@app.post("/api/live/connect")
async def live_connect(c: Connect):
    check_model(c.model)
    try:
        await live.start(c.address, c.model, c.origin.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/live/local")
async def live_local(c: ConnectLocal):
    """Use this laptop as the drone too, on its own port."""
    check_model(c.model)
    try:
        await live.stop()
        address = await asyncio.to_thread(local.start, c.flight)
        await live.start(address, c.model, c.origin.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "address": address}


@app.post("/api/live/command")
async def live_command(c: Command):
    if c.cmd == "stop":
        await live.stop()
    elif c.cmd in ("pause", "resume"):
        await live.command(c.cmd)
    else:
        raise HTTPException(400, "Unknown command.")
    return {"ok": True}


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    await ws.accept()
    await ws.send_text(json.dumps({"type": "state", **live.state}))
    live.browsers.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        live.browsers.discard(ws)


@app.post("/api/upload")
def upload(file: UploadFile = File(...), model: str = Form(...), height_m: float = Form(..., gt=0.3, le=200),
           lens: float = Form(0.5, ge=0.5, le=10), cm_px: float | None = Form(None, gt=0.01, le=50)):
    check_model(model)
    name = Path(file.filename or "upload").name[:120]
    ext = Path(name).suffix.lower()
    if ext not in jobs.PHOTO | jobs.VIDEO:
        raise HTTPException(400, "Use a photo (JPG, PNG, HEIC) or a video (MP4, MOV).")
    path = DATA / "uploads" / (uuid.uuid4().hex + ext)
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"job": jobs.submit(path, name, model, height_m, lens, cm_px, Origin().model_dump())}


@app.get("/api/jobs/{jid}")
def job(jid: str):
    if jid not in jobs.jobs:
        raise HTTPException(404, "This upload is no longer known. Please upload it again.")
    return jobs.jobs[jid]


@app.get("/api/sessions")
def sessions():
    return session.list_all()


def get(sid):
    d = session.load(sid)
    if d is None:
        raise HTTPException(404, "Survey not found.")
    return d


@app.get("/api/sessions/{sid}")
def one(sid: str):
    return get(sid)


@app.delete("/api/sessions/{sid}")
def remove(sid: str):
    if not session.delete(sid):
        raise HTTPException(409, "This survey is still running or was already deleted.")
    return {"ok": True}


@app.patch("/api/sessions/{sid}/findings/{fid}")
def review(sid: str, fid: int, r: Review):
    if r.status not in ("new", "confirmed", "rejected"):
        raise HTTPException(400, "Unknown status.")
    stats = session.review(sid, fid, r.status)
    if stats is None:
        raise HTTPException(404, "Finding not found.")
    return stats


@app.get("/api/sessions/{sid}/file/{name:path}")
def file(sid: str, name: str):
    d = get(sid)
    if name == "mosaic.png" and sid in session.OPEN:
        return Response(session.OPEN[sid].mosaic_png(), media_type="image/png")
    if not re.fullmatch(r"mosaic\.png|annotated\.(mp4|jpg)|thumbs/\d+\.jpg", name):
        raise HTTPException(404)
    p = session.ROOT / sid / name
    if not p.exists() or (d["live"] and name == "annotated.mp4"):
        raise HTTPException(404, "Not ready yet.")
    return FileResponse(p, headers={"Cache-Control": "no-cache"})


@app.get("/api/sessions/{sid}/export.{fmt}")
def export(sid: str, fmt: str):
    d = get(sid)
    if fmt == "csv":
        cols = ["id", "status", "conf", "size_cm", "t", "lat", "lon", "east_m", "north_m"]
        buf = io.StringIO()
        w = csv.DictWriter(buf, cols + ["location"], extrasaction="ignore")
        w.writeheader()
        w.writerows({**f, "location": "simulated"} for f in d["findings"])
        body, kind = buf.getvalue(), "text/csv"
    elif fmt == "geojson":
        def feat(kind, coords, props):
            return {"type": "Feature", "geometry": {"type": kind, "coordinates": coords}, "properties": props}
        feats = [feat("Point", [f["lon"], f["lat"]],
                      {k: f[k] for k in ("id", "status", "conf", "size_cm", "t")} | {"location": "simulated"})
                 for f in d["findings"]]
        if len(d["path"]) > 1:
            feats.append(feat("LineString", [[p[1], p[0]] for p in d["path"]],
                              {"name": "flight path", "location": "simulated"}))
        body, kind = json.dumps({"type": "FeatureCollection", "features": feats}), "application/geo+json"
    else:
        raise HTTPException(404)
    return Response(body, media_type=kind,
                    headers={"Content-Disposition": f'attachment; filename="enviroscan-{sid}.{fmt}"'})


@app.get("/")
def index():
    return FileResponse(ROOT / "static/index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


def site_answers(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as r:
            return "default_model" in json.load(r)
    except (OSError, ValueError):
        return False


def open_when_ready(port):
    for _ in range(120):
        if site_answers(port):
            webbrowser.open(f"http://localhost:{port}")
            return
        time.sleep(0.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to let other devices open the site")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--open", action="store_true", help="open the site in the browser once it is ready")
    a = ap.parse_args()
    if site_answers(a.port):
        print(f"EnviroScan is already running in another window: http://localhost:{a.port}")
        if a.open:
            webbrowser.open(f"http://localhost:{a.port}")
        return
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", a.port)) == 0:
            raise SystemExit(f"Another program is using port {a.port}. Close it, or start with --port 8001.")
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is needed. Install it with: brew install ffmpeg")
    print(f"\nEnviroScan: http://localhost:{a.port}\nKeep this window open. Closing it stops the site.\n", flush=True)
    if a.open:
        threading.Thread(target=open_when_ready, args=(a.port,), daemon=True).start()
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
