# Gazebo street simulation

A small 3D street in Heliopolis, Cairo, with buildings, parked cars, trees and litter. A drone flies a fixed route above it with a camera pointing straight down and a GPS sensor.

The position of every litter item is known, so the simulation gives a repeatable scene with an exact answer to compare detections against.

## What is in the scene

- A 160 m main street with a central median, two carriageways, sidewalks and a crossing side street.
- 80 litter items: paper, chip bags, cans, cardboard, bags, bottles and cups.
- A real map location: the centre of the world is set to 30.0898, 31.3226.

## Requirements

- Gazebo Harmonic (the `gz sim` command)
- Its Python bindings, for the flight script. On Ubuntu with the Gazebo package repository added:

```bash
sudo apt install gz-harmonic python3-gz-transport13 python3-gz-msgs10
```

## Run it

Run these from the `gazebo_simulation` folder.

**1. Open the world:**

```bash
./run_world.sh
```

To run it without the 3D window, use `./run_world.sh -s`.

**2. In a second terminal, fly the drone:**

```bash
python3 flight/fly_route.py
```

| Option | Effect |
|---|---|
| `--loop` | Repeats the route until you press Ctrl+C |
| `--speed 3` | Sets the cruise speed in m/s (default 5) |

The script prints the drone's position and GPS reading once a second.

## The flight

The drone takes off at the west end of the street and climbs to 15 m. It flies east to the junction, goes 40 m up the side street and back, then continues to the east end and lands.

The script moves the drone directly along the route. Flight physics, wind and motor control are not simulated.

## Sensor data

| Sensor | Gazebo topic | Details |
|---|---|---|
| Camera | `/heliopolis/drone/camera` | 640 × 480, 10 frames per second, facing straight down |
| GPS | `/heliopolis/drone/navsat` | Latitude, longitude and altitude, 5 times per second |

At 15 m the camera sees an area of about 20 × 15 m, or roughly 3.2 cm per pixel.

To watch the GPS readings directly:

```bash
gz topic -e -t /heliopolis/drone/navsat
```

## Files

| Path | Contents |
|---|---|
| `run_world.sh` | Starts Gazebo with this world |
| `flight/fly_route.py` | The route and the script that flies it |
| `worlds/heliopolis_street.sdf` | The street world |
| `worlds/litter_ground_truth.csv` | Type, position and GPS location of every litter item |
| `models/` | Buildings, cars, trees, litter, the drone and textures |
| `gui/` | Window layout and starting view |
| `tools/` | Scripts that generate the world and its textures |

## Rebuilding the world

The world and textures are already included, so this is only needed after editing the scripts in `tools/`. It overwrites the generated files. The texture script needs NumPy and Pillow.

```bash
python3 tools/make_textures.py
python3 tools/build_world.py
```

The litter layout uses a fixed random seed, so rebuilding without changes gives the same layout.

## Connection to the website

The simulation runs on its own. The [EnviroScan website](../EnviroScan/) uses recorded video and does not read the simulated camera or GPS.
