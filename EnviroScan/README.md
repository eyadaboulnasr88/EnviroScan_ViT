# EnviroScan

Finds street litter in video filmed from above, counts each piece once and puts it on a map.

- **Live video**: a second laptop (the virtual drone) streams a recorded walk with a simulated location.
- **Photo or video**: analyse an uploaded file.
- **Dashboard**: totals, area covered, hotspots, clean-up route, review and exports for every survey.

## Demo with two laptops

**Ground station laptop** (needs `brew install ffmpeg`)

1. Copy the whole `drone` folder to the other laptop (AirDrop or USB). Leave out `drone/.venv` if it exists.
2. Double-click `start_ground_station.command`. The site opens at http://localhost:8000. The first start
   installs the packages, which can take several minutes.

**Virtual drone laptop** (needs Python 3.10 or newer)

1. Double-click `start_drone.command` (Mac) or `start_drone.bat` (Windows). Do this once at home:
   the first start downloads two packages.
   If macOS blocks the file, open Terminal in the folder and run `sh start_drone.command`.
2. Allow incoming connections if the firewall asks. Open http://localhost:8765 to show the drone screen.

Put both laptops on the same network, then press **Live video**. University Wi-Fi often stops laptops
from seeing each other, so a phone hotspot is safer. If the drone is not listed, type the address shown
on the drone screen. The background map needs internet; the flight, dots and ground image do not.

## Demo with one laptop

Start only the ground station and press **Use this laptop as the drone**. The site starts the virtual
drone on its own port (8770, set in `config.yaml`) and streams from it in the same way. Press
**Open drone screen** to show the drone's side in a second window. This drone is not visible on the network.

## Models and demo flight

Two trained models are included in `models/`: **R2** (the default) and **M1**. Choose one at the top right of
the site. Their scales and cut-offs are in `config.yaml`.

A demo flight, `street-1`, is included in `drone/flights/`. To make a flight from another video, which also
creates its simulated location track:

`.venv/bin/python tools/prepare_flight.py path/to/video.MOV --name street-2`

## How it works

1. Each frame is resized by `image cm per pixel / model cm per pixel`, using the camera height.
2. Camera motion is measured from the video. Every counted piece is remembered and moved with the ground,
   so it keeps its number when it leaves the view and comes back.
3. Things that move with the camera (hands, shoes) are taken out of the count.
4. The simulated location follows the measured motion from a chosen start point. Location and frame travel
   in the same message, so they stay in sync. The place itself is not real.
5. Frames are painted onto the map. Area covered is the painted ground, with overlap counted once.

## Limits

- The count depends on the model: missed litter is not counted and false alarms are. Check it against a
  hand count before quoting it. False alarms can be marked "Not litter" on the dashboard.
- Sizes, distances and areas assume flat ground, a camera facing straight down and the right height.
- Very dense piles are counted roughly. Overlapping pieces can be merged or split.
- "Litter level" is our own scale, set in `config.yaml`.
- The drone sends its video to any device that connects to it, so use a network you trust.

## Tests

`.venv/bin/python -m pytest -q`

Ultralytics YOLO is licensed under AGPL-3.0, and Leaflet under BSD-2-Clause.
