#!/usr/bin/env python3
"""
build_world.py - generates the Heliopolis street world.

Outputs
  models/<name>/model.config + model.sdf (+ meshes/*.obj)  - reusable models
  worlds/heliopolis_street.sdf                              - the world
  worlds/litter_ground_truth.csv                            - where every litter item is

KEY IDEAS (read these first)
  1. A world is a list of MODELS placed at POSES (x y z roll pitch yaw).
     A model is defined ONCE in models/ and <include>d many times. Gazebo
     loads each mesh/texture once and shares it between copies -> 16
     buildings cost about as much memory as 4.
  2. Primitive shapes (box, cylinder) can't repeat a texture: one image is
     stretched over the whole face. So for textured surfaces we write tiny
     OBJ meshes whose texture coordinates (UVs) go beyond 1.0, which tells
     the GPU to REPEAT the texture (e.g. every 8 m of asphalt).
  3. Many small pieces with the same look (lane dashes, curbs, palm fronds)
     are MERGED into one mesh = one draw call for the GPU instead of
     hundreds. Draw calls, not triangles, are what slow down integrated GPUs.
  4. Everything is <static>: the physics engine skips static models
     entirely, so the CPU only simulates what moves (later: the drone).
  5. Detail goes where the drone's downward camera looks: roofs, road,
     sidewalks, litter. Building sides are simpler.

Run:  python3 tools/build_world.py
"""
import csv
import math
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS, WORLDS = ROOT / "models", ROOT / "worlds"
TEX = "model://helio_materials/textures"

# Where (0,0) of the world is on Earth: a street in Heliopolis (Korba area), Cairo.
ORIGIN_LAT, ORIGIN_LON, ORIGIN_ELEV = 30.0898, 31.3226, 55.0

# Street layout (metres). x runs along the main street (east), y across it (north).
HALF_LEN = 80          # main street from x=-80 to x=+80
MEDIAN = 2.0           # central reservation from y=-2 to y=+2
ROAD = 9.0             # each carriageway from |y|=2 to |y|=9
WALK = 13.0            # sidewalk from |y|=9 to |y|=13, buildings start at |y|=13
SIDE_HALF = 6.0        # side street crosses at x=-6..6
rng = random.Random(42)  # fixed seed: the same litter layout every time (needed later as ground truth)


# ==========================================================================
# 1. Tiny OBJ mesh writer
# ==========================================================================
class Mesh:
    """Collects boxes/quads and writes one Wavefront .obj file.

    OBJ format in one breath: 'v x y z' = corner, 'vt u v' = texture coord,
    'vn x y z' = normal (which way the face points, used for lighting),
    'f a/b/c ...' = a triangle built from those lists (1-based indices)."""

    def __init__(self):
        self.v, self.vt, self.vn, self.f = [], [], [], []

    def _face(self, corners, uvs, normal):
        # Make sure corners go counter-clockwise when seen from outside;
        # GPUs skip ("cull") faces seen from behind, so wrong order = invisible face.
        a, b, c = corners[0], corners[1], corners[2]
        cross = ((b[1]-a[1])*(c[2]-a[2]) - (b[2]-a[2])*(c[1]-a[1]),
                 (b[2]-a[2])*(c[0]-a[0]) - (b[0]-a[0])*(c[2]-a[2]),
                 (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0]))
        if sum(x * y for x, y in zip(cross, normal)) < 0:
            corners, uvs = corners[::-1], uvs[::-1]
        base_v, base_t = len(self.v) + 1, len(self.vt) + 1
        self.v += corners
        self.vt += uvs
        self.vn.append(normal)
        n = len(self.vn)
        i = [(base_v + k, base_t + k) for k in range(4)]
        for tri in ((0, 1, 2), (0, 2, 3)):
            self.f.append(" ".join(f"{i[k][0]}/{i[k][1]}/{n}" for k in tri))

    def box(self, x0, y0, z0, x1, y1, z1, tu=1.0, tv=1.0, bottom=False, rot=None):
        """Axis-aligned box. tu/tv = metres covered by one copy of the texture.
        UVs are measured from the box's own corner so patterns (window bays,
        tiles) start cleanly at the box edge. `rot(p)` optionally rotates/moves
        every corner (used for palm fronds)."""
        R = rot or (lambda p: p)
        RN = (lambda n: tuple(a - b for a, b in zip(R(n), R((0, 0, 0))))) if rot else (lambda n: n)
        def U(val, lo, t):
            return (val - lo) / t
        faces = [  # (normal, 4 corners, uv function)
            ((1, 0, 0), [(x1, y, z) for y, z in ((y0, z0), (y1, z0), (y1, z1), (y0, z1))],
             lambda p: (U(p[1], y0, tu), U(p[2], z0, tv))),
            ((-1, 0, 0), [(x0, y, z) for y, z in ((y0, z0), (y1, z0), (y1, z1), (y0, z1))],
             lambda p: (U(y1 - p[1] + y0, y0, tu), U(p[2], z0, tv))),
            ((0, 1, 0), [(x, y1, z) for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))],
             lambda p: (U(x1 - p[0] + x0, x0, tu), U(p[2], z0, tv))),
            ((0, -1, 0), [(x, y0, z) for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))],
             lambda p: (U(p[0], x0, tu), U(p[2], z0, tv))),
            ((0, 0, 1), [(x, y, z1) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))],
             lambda p: (U(p[0], x0, tu), U(p[1], y0, tv))),
        ]
        if bottom:
            faces.append(((0, 0, -1), [(x, y, z0) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))],
                          lambda p: (U(p[0], x0, tu), U(p[1], y0, tv))))
        for normal, corners, uv in faces:
            self._face([R(c) for c in corners], [uv(c) for c in corners], RN(normal))

    def quad(self, x0, y0, x1, y1, z, tu=1.0, tv=1.0):
        """Flat horizontal rectangle facing up (roads, ground)."""
        corners = [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]
        self._face(corners, [(c[0] / tu, c[1] / tv) for c in corners], (0, 0, 1))

    def write(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as fh:
            fh.write("# generated by build_world.py\n")
            fh.writelines(f"v {x:.4f} {y:.4f} {z:.4f}\n" for x, y, z in self.v)
            fh.writelines(f"vt {u:.4f} {v:.4f}\n" for u, v in self.vt)
            fh.writelines(f"vn {x:.4f} {y:.4f} {z:.4f}\n" for x, y, z in self.vn)
            fh.writelines(f"f {face}\n" for face in self.f)


# ==========================================================================
# 2. SDF snippet helpers (SDF = the XML format Gazebo reads)
# ==========================================================================
def pose(x=0, y=0, z=0, r=0, p=0, yaw=0):
    return f"<pose>{x:.3f} {y:.3f} {z:.3f} {r:.4f} {p:.4f} {yaw:.4f}</pose>"


def mat_color(r, g, b, a=1.0):
    # ambient = colour in shadow, diffuse = colour in light, specular = shine.
    return (f"<material><ambient>{r} {g} {b} {a}</ambient><diffuse>{r} {g} {b} {a}</diffuse>"
            f"<specular>0.1 0.1 0.1 1</specular></material>")


def mat_tex(name, roughness=0.9):
    # PBR material: the albedo map is the texture's colour; roughness 0.9 = matte.
    return (f"<material><diffuse>1 1 1 1</diffuse><specular>0.05 0.05 0.05 1</specular>"
            f"<pbr><metal><albedo_map>{TEX}/{name}</albedo_map>"
            f"<roughness>{roughness}</roughness><metalness>0</metalness></metal></pbr></material>")


def visual(name, geometry, material, p="", shadows=True):
    cs = "" if shadows else "<cast_shadows>false</cast_shadows>"
    return f"<visual name='{name}'>{p}<geometry>{geometry}</geometry>{material}{cs}</visual>"


def g_mesh(model, file):
    return f"<mesh><uri>model://{model}/meshes/{file}</uri></mesh>"


def g_box(x, y, z):
    return f"<box><size>{x} {y} {z}</size></box>"


def g_cyl(r, length):
    return f"<cylinder><radius>{r}</radius><length>{length}</length></cylinder>"


def g_sphere(r):
    return f"<sphere><radius>{r}</radius></sphere>"


def g_ellipsoid(a, b, c):
    return f"<ellipsoid><radii>{a} {b} {c}</radii></ellipsoid>"


def write_model(name, body, description, collision=""):
    """One reusable model = a folder with model.config (metadata) + model.sdf."""
    d = MODELS / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.config").write_text(
        f"<?xml version='1.0'?>\n<model><name>{name}</name><version>1.0</version>"
        f"<sdf version='1.9'>model.sdf</sdf><description>{description}</description></model>\n")
    (d / "model.sdf").write_text(
        f"<?xml version='1.0'?>\n<sdf version='1.9'>\n<model name='{name}'>\n  <static>true</static>\n"
        f"  <link name='link'>\n    {collision}\n    " + "\n    ".join(body) +
        "\n  </link>\n</model>\n</sdf>\n")


# ==========================================================================
# 3. The street itself (ground, asphalt, median, sidewalks, curbs, markings)
# ==========================================================================
def build_street():
    m = "heliopolis_street"
    L, S = HALF_LEN, SIDE_HALF
    # Ground: 400 x 400 m of desert sand, texture repeats every 25 m (bigger = less visible repetition).
    g = Mesh(); g.quad(-200, -200, 200, 200, 0.0, 25, 25); g.write(MODELS / m / "meshes/ground.obj")
    # Asphalt: main street + both arms of the side street (same texture -> one mesh).
    a = Mesh()
    a.quad(-L, -ROAD, L, ROAD, 0.02, 8, 8)
    a.quad(-S, ROAD, S, 60, 0.02, 8, 8)
    a.quad(-S, -60, S, -ROAD, 0.02, 8, 8)
    a.write(MODELS / m / "meshes/asphalt.obj")
    # Median (raised 20 cm, soil + grass), split where the side street crosses.
    med = Mesh()
    for x0, x1 in ((-L, -S), (S, L)):
        med.box(x0, -MEDIAN, 0, x1, MEDIAN, 0.2, 4, 4)
    med.write(MODELS / m / "meshes/median.obj")
    # Sidewalks (15 cm high, tiled).
    sw = Mesh()
    for x0, x1 in ((-L, -S), (S, L)):
        for y0, y1 in ((ROAD, WALK), (-WALK, -ROAD)):
            sw.box(x0, y0, 0, x1, y1, 0.15, 4, 4)
    sw.write(MODELS / m / "meshes/sidewalk.obj")
    # Curbs: black/white striped, all merged into ONE mesh.
    cb = Mesh()
    for x0, x1 in ((-L, -S), (S, L)):
        for yc in (ROAD, -ROAD, MEDIAN, -MEDIAN):
            cb.box(x0, yc - 0.1, 0, x1, yc + 0.1, 0.25 if abs(yc) == MEDIAN else 0.18, 1, 1)
        for xe in (x0, x1):                            # median ends
            cb.box(xe - 0.1, -MEDIAN, 0, xe + 0.1, MEDIAN, 0.25, 1, 1)
    cb.write(MODELS / m / "meshes/curbs.obj")
    # Road markings: dashed lane dividers + two zebra crossings, ONE mesh.
    mk = Mesh()
    for yc in (5.5, -5.5):
        x = -L + 2
        while x < L - 5:
            if not (-S - 4 < x < S + 1):               # no dashes in the intersection
                mk.quad(x, yc - 0.075, x + 3, yc + 0.075, 0.035)
            x += 9
    for xc in (-S - 3.5, S + 3.5):                    # zebra crossings beside the junction
        for sign in (1, -1):                           # both carriageways
            y = MEDIAN + 0.3
            while y + 0.5 < ROAD - 0.2:                # 50 cm white bar, 50 cm gap
                y0, y1 = sorted((sign * y, sign * (y + 0.5)))
                mk.quad(xc - 1.5, y0, xc + 1.5, y1, 0.035)
                y += 1.0
    mk.write(MODELS / m / "meshes/markings.obj")

    body = [
        # Shadows off for flat surfaces: nothing to cast, saves a GPU pass.
        visual("ground", g_mesh(m, "ground.obj"), mat_tex("sand.png"), shadows=False),
        visual("asphalt", g_mesh(m, "asphalt.obj"), mat_tex("asphalt.png", 0.95), shadows=False),
        visual("markings", g_mesh(m, "markings.obj"), mat_color(0.92, 0.92, 0.88), shadows=False),
        visual("median", g_mesh(m, "median.obj"), mat_tex("median.png"), shadows=False),
        visual("sidewalk", g_mesh(m, "sidewalk.obj"), mat_tex("sidewalk.png", 0.8), shadows=False),
        visual("curbs", g_mesh(m, "curbs.obj"), mat_tex("curb.png", 0.7), shadows=False),
    ]
    # A flat plane is the cheapest possible collision shape for the ground.
    coll = "<collision name='collision'><geometry><plane><normal>0 0 1</normal><size>400 400</size></plane></geometry></collision>"
    write_model(m, body, "Heliopolis boulevard: road, median, sidewalks, curbs, markings", coll)


# ==========================================================================
# 4. Buildings
# ==========================================================================
GROUND_H, FLOOR_H, DEPTH = 4.5, 3.6, 12.0


def build_building(name, width, floors, tone, tower_side=0):
    """Heliopolis-style block. Model origin = middle of the facade at street
    level; the building extends into +y, facade faces -y (toward the street).
    tower_side = -1 / +1 adds a domed corner tower at that end (x<0 / x>0)."""
    W, H = width, GROUND_H + floors * FLOOR_H
    wall = (0.91, 0.83, 0.66) if tone == "cream" else (0.86, 0.64, 0.45)
    trim = tuple(round(c * 0.93, 3) for c in wall)
    lo, up = Mesh(), Mesh()
    lo.box(-W / 2, 0, 0, W / 2, DEPTH, GROUND_H, 4, GROUND_H)            # one arch every 4 m
    up.box(-W / 2, 0, GROUND_H, W / 2, DEPTH, H, 4, FLOOR_H)              # one window bay per 4 m per floor
    lo.write(MODELS / name / "meshes/ground_floor.obj")
    up.write(MODELS / name / "meshes/upper_floors.obj")
    # Balconies + railings for every upper floor, merged.
    bal, rail = Mesh(), Mesh()
    for k in range(floors):
        z = GROUND_H + k * FLOOR_H
        for bx in range(int(W // 4)):
            cx = -W / 2 + 2 + bx * 4
            bal.box(cx - 1.1, -0.7, z, cx + 1.1, 0, z + 0.15)
            rail.box(cx - 1.1, -0.72, z + 0.15, cx + 1.1, -0.66, z + 1.0)
            rail.box(cx - 1.1, -0.7, z + 0.15, cx - 1.04, 0, z + 1.0)
            rail.box(cx + 1.04, -0.7, z + 0.15, cx + 1.1, 0, z + 1.0)
    bal.write(MODELS / name / "meshes/balconies.obj")
    rail.write(MODELS / name / "meshes/railings.obj")
    roof = Mesh(); roof.quad(-W / 2 + 0.3, 0.3, W / 2 - 0.3, DEPTH - 0.3, H + 0.61, 8, 8)
    roof.write(MODELS / name / "meshes/roof.obj")

    body = [
        visual("ground_floor", g_mesh(name, "ground_floor.obj"), mat_tex(f"arcade_{tone}.png")),
        visual("upper_floors", g_mesh(name, "upper_floors.obj"), mat_tex(f"facade_{tone}.png")),
        visual("balconies", g_mesh(name, "balconies.obj"), mat_color(*trim)),
        visual("railings", g_mesh(name, "railings.obj"), mat_color(0.12, 0.12, 0.12), shadows=False),
        visual("ledge", g_box(W + 0.3, DEPTH + 0.3, 0.3), mat_color(*trim), pose(0, DEPTH / 2, GROUND_H)),
        visual("cornice", g_box(W + 0.6, DEPTH + 0.6, 0.6), mat_color(*trim), pose(0, DEPTH / 2, H + 0.3)),
        visual("roof", g_mesh(name, "roof.obj"), mat_tex("roof.png"), shadows=False),
        # Roof clutter seen from the drone: stair hut, black water tanks, satellite dish, AC unit.
        visual("stair_hut", g_box(3, 3, 2.4), mat_color(*wall), pose(W / 4, DEPTH * 0.6, H + 1.8)),
        visual("tank1", g_cyl(0.6, 1.2), mat_color(0.08, 0.08, 0.08), pose(-W / 4, DEPTH * 0.7, H + 1.2)),
        visual("tank2", g_cyl(0.6, 1.2), mat_color(0.85, 0.85, 0.82), pose(-W / 4 + 1.6, DEPTH * 0.7, H + 1.2)),
        visual("dish", g_cyl(0.45, 0.05), mat_color(0.9, 0.9, 0.9), pose(W / 2 - 2, 2, H + 1.2, 0.6, 0, 0)),
        visual("ac_unit", g_box(0.9, 0.6, 0.6), mat_color(0.75, 0.75, 0.72), pose(-W / 2 + 2, DEPTH - 2, H + 0.9)),
    ]
    if tower_side:
        tx, r, th = tower_side * (W / 2 - 2.5), 2.5, H + 3.5
        body += [  # The domed corner tower - THE Heliopolis landmark detail.
            visual("tower", g_cyl(r, th), mat_color(*wall), pose(tx, 2.5, th / 2)),
            visual("tower_ring", g_cyl(r + 0.25, 0.4), mat_color(*trim), pose(tx, 2.5, th)),
            visual("dome", g_sphere(r), mat_color(0.95, 0.92, 0.85), pose(tx, 2.5, th)),
            visual("finial", g_cyl(0.12, 1.5), mat_color(0.55, 0.45, 0.25), pose(tx, 2.5, th + r + 0.6)),
        ]
    coll = (f"<collision name='collision'>{pose(0, DEPTH / 2, H / 2)}"
            f"<geometry>{g_box(W, DEPTH, H)}</geometry></collision>")
    write_model(name, body, f"Heliopolis-style {floors + 1}-storey block, {W} m wide", coll)
    return W


def build_filler(name):
    """Background block behind the street: only roof + plain walls. It's seen
    at an angle from far away, so it gets the cheapest possible look."""
    roof = Mesh(); roof.quad(-15, 0, 15, 14, 12.01, 8, 8); roof.write(MODELS / name / "meshes/roof.obj")
    body = [visual("walls", g_box(30, 14, 12), mat_color(0.84, 0.74, 0.58), pose(0, 7, 6)),
            visual("roof", g_mesh(name, "roof.obj"), mat_tex("roof.png"), shadows=False),
            visual("tank", g_cyl(0.6, 1.2), mat_color(0.08, 0.08, 0.08), pose(5, 9, 12.6))]
    write_model(name, body, "Low-detail background block")


# ==========================================================================
# 5. Street furniture: palms, trees, lamps, cars
# ==========================================================================
def build_palm():
    name = "palm_tree"
    crown = Mesh()
    for k in range(9):                    # 9 fronds radiating out, drooping 30 degrees
        yaw, pitch = 2 * math.pi * k / 9, math.radians(-30)
        def rot(p, yaw=yaw, pitch=pitch):
            x, y, z = p
            x, z = x * math.cos(pitch) - z * math.sin(pitch), x * math.sin(pitch) + z * math.cos(pitch)
            x, y = x * math.cos(yaw) - y * math.sin(yaw), x * math.sin(yaw) + y * math.cos(yaw)
            return (x, y, z + 7.0)
        crown.box(0, -0.25, -0.03, 3.2, 0.25, 0.03, rot=rot, bottom=True)
    crown.write(MODELS / name / "meshes/crown.obj")
    body = [visual("trunk", g_cyl(0.22, 7), mat_color(0.48, 0.38, 0.27), pose(0, 0, 3.5)),
            visual("crown", g_mesh(name, "crown.obj"), mat_color(0.22, 0.42, 0.16))]
    write_model(name, body, "Date palm (median planting)")


def build_ficus():
    body = [visual("trunk", g_cyl(0.2, 3), mat_color(0.40, 0.33, 0.25), pose(0, 0, 1.5)),
            visual("canopy", g_ellipsoid(2.2, 2.2, 1.6), mat_color(0.20, 0.36, 0.17), pose(0, 0, 4.2))]
    write_model("ficus_tree", body, "Sidewalk shade tree")


def build_lamp():
    body = [visual("pole", g_cyl(0.09, 8), mat_color(0.25, 0.27, 0.28), pose(0, 0, 4)),
            visual("arms", g_box(0.08, 3.0, 0.08), mat_color(0.25, 0.27, 0.28), pose(0, 0, 7.9)),
            visual("head1", g_box(0.35, 0.6, 0.12), mat_color(0.85, 0.85, 0.8), pose(0, 1.5, 7.85)),
            visual("head2", g_box(0.35, 0.6, 0.12), mat_color(0.85, 0.85, 0.8), pose(0, -1.5, 7.85))]
    write_model("street_lamp", body, "Double-arm median street lamp")


def build_car(name, rgb, taxi=False):
    glass = mat_color(0.10, 0.12, 0.14)
    body = [visual("body", g_box(4.4, 1.8, 0.75), mat_color(*rgb), pose(0, 0, 0.65)),
            visual("cabin", g_box(2.4, 1.6, 0.55), glass, pose(-0.2, 0, 1.3)),
            visual("roof", g_box(2.0, 1.62, 0.06), mat_color(*rgb), pose(-0.2, 0, 1.6))]
    for i, (x, y) in enumerate(((1.4, 0.85), (1.4, -0.85), (-1.4, 0.85), (-1.4, -0.85))):
        body.append(visual(f"wheel{i}", g_cyl(0.32, 0.22), mat_color(0.05, 0.05, 0.05),
                           pose(x, y, 0.32, math.pi / 2, 0, 0), shadows=False))
    if taxi:  # Cairo taxi: white with a black-and-white checker stripe -> simplified to a black band
        body.append(visual("stripe", g_box(4.42, 1.82, 0.12), mat_color(0.05, 0.05, 0.05), pose(0, 0, 0.75)))
    coll = f"<collision name='collision'>{pose(0, 0, 0.8)}<geometry>{g_box(4.4, 1.8, 1.6)}</geometry></collision>"
    write_model(name, body, "Parked car", coll)


# ==========================================================================
# 6. Litter (the thing we will detect later)
# ==========================================================================
# name -> (geometry, material, z offset so it lies ON the ground, roll)
LITTER = {
    "litter_bottle":    (g_cyl(0.04, 0.25),            mat_color(0.65, 0.85, 0.95, 0.75), 0.04, math.pi / 2),
    "litter_can":       (g_cyl(0.033, 0.12),           mat_color(0.80, 0.10, 0.10),       0.033, math.pi / 2),
    "litter_can_green": (g_cyl(0.033, 0.12),           mat_color(0.10, 0.55, 0.20),       0.033, math.pi / 2),
    "litter_bag":       (g_ellipsoid(0.25, 0.18, 0.05), mat_color(0.95, 0.95, 0.95),      0.03, 0),
    "litter_paper":     (g_box(0.30, 0.21, 0.004),      mat_color(0.93, 0.92, 0.88),      0.002, 0),
    "litter_cup":       (g_cyl(0.045, 0.11),            mat_color(0.97, 0.97, 0.97),      0.045, math.pi / 2),
    "litter_chips":     (g_box(0.22, 0.15, 0.02),       mat_color(0.95, 0.60, 0.10),      0.01, 0),
    "litter_cardboard": (g_box(0.55, 0.40, 0.01),       mat_color(0.60, 0.45, 0.28),      0.005, 0),
}


def build_litter():
    for name, (geom, mat, z, roll) in LITTER.items():
        # No collision: litter never needs physics, and skipping it saves CPU.
        write_model(name, [visual("visual", geom, mat, pose(0, 0, z, roll, 0, 0), shadows=False)],
                    f"Litter item: {name[7:]}")


def scatter_litter(count=50):
    """Realistic placement: most litter collects in gutters along curbs, some
    on sidewalks and the median, a little in the traffic lanes."""
    items = []
    for i in range(count):
        kind = rng.choice(list(LITTER))
        r = rng.random()
        side = rng.choice((-1, 1))
        if r < 0.45:   # gutter next to the sidewalk curb or the median curb
            y = side * rng.choice((rng.uniform(8.45, 8.85), rng.uniform(2.15, 2.5)))
            surface = 0.02
        elif r < 0.75:  # sidewalk
            y, surface = side * rng.uniform(9.3, 12.8), 0.15
        elif r < 0.9:   # median
            y, surface = rng.uniform(-1.8, 1.8), 0.2
        else:           # traffic lanes
            y, surface = side * rng.uniform(2.6, 8.4), 0.02
        x = rng.uniform(-HALF_LEN + 3, HALF_LEN - 3)
        if surface in (0.15, 0.2) and abs(x) < SIDE_HALF + 0.5:
            x += 8 * (1 if x >= 0 else -1)                 # no sidewalk/median inside the junction
        items.append((f"{kind}_{i:02d}", kind, x, y, surface, rng.uniform(0, 2 * math.pi)))
    return items


def to_latlon(x, y):
    """Local metres -> GPS. Near one point, the Earth is flat enough that 1 deg
    of latitude ~ 111,320 m and 1 deg of longitude ~ 111,320 m * cos(latitude).
    (Gazebo's NavSat sensor does the exact WGS84 maths; this is within a few cm here.)"""
    lat = ORIGIN_LAT + y / 111320.0
    lon = ORIGIN_LON + x / (111320.0 * math.cos(math.radians(ORIGIN_LAT)))
    return lat, lon


# ==========================================================================
# 6b. The drone ("camera on rails")
# ==========================================================================
DRONE_START = (-70.0, 0.0, 0.2)   # on the median at the west end of the boulevard
DRONE_CAMERA_TOPIC = "/heliopolis/drone/camera"
DRONE_NAVSAT_TOPIC = "/heliopolis/drone/navsat"


def build_drone():
    """A quadcopter that does NOT fly by physics. fly_route.py moves it by
    setting its pose ~30 times a second, like sliding a chess piece.

    Why not <static>? Static models are skipped by physics and their sensors
    are not meant to move. Instead: a normal (dynamic) link with gravity OFF
    and no collisions -> nothing pushes it, it stays exactly where we put it,
    and its sensors follow it.
    """
    name = "helio_drone"
    dark, grey, prop = (0.12, 0.12, 0.13), (0.55, 0.56, 0.58), (0.75, 0.75, 0.78, 0.6)
    visuals = [
        visual("body", g_box(0.28, 0.18, 0.09), mat_color(*dark), pose(0, 0, 0.17)),
        visual("top_shell", g_box(0.22, 0.14, 0.03), mat_color(0.85, 0.85, 0.87), pose(0, 0, 0.23)),
        # Two crossed arms (X frame), rotated 45 degrees.
        visual("arm1", g_box(0.62, 0.035, 0.025), mat_color(*grey), pose(0, 0, 0.18, 0, 0, math.pi / 4)),
        visual("arm2", g_box(0.62, 0.035, 0.025), mat_color(*grey), pose(0, 0, 0.18, 0, 0, -math.pi / 4)),
        # Landing skids so it sits on the ground before take-off.
        visual("skid_l", g_box(0.30, 0.02, 0.02), mat_color(*dark), pose(0, 0.09, 0.01)),
        visual("skid_r", g_box(0.30, 0.02, 0.02), mat_color(*dark), pose(0, -0.09, 0.01)),
        visual("leg_l", g_box(0.02, 0.02, 0.13), mat_color(*dark), pose(0, 0.09, 0.075)),
        visual("leg_r", g_box(0.02, 0.02, 0.13), mat_color(*dark), pose(0, -0.09, 0.075)),
        # Front LED (red) so you can tell which way it faces.
        visual("led_front", g_box(0.02, 0.06, 0.02), mat_color(1.0, 0.1, 0.1), pose(0.145, 0, 0.17), shadows=False),
    ]
    for i in range(4):                                   # 4 propeller discs at the arm tips
        a = math.pi / 4 + i * math.pi / 2
        visuals.append(visual(f"prop{i}", g_cyl(0.12, 0.008), mat_color(*prop),
                              pose(0.22 * math.cos(a), 0.22 * math.sin(a), 0.205), shadows=False))

    sensors = f"""
    <!-- DOWNWARD CAMERA. A camera looks along its own +x axis; pitching it
         +90 deg (1.5708 rad) turns +x to point straight down. The top of the
         image is then the drone's front. -->
    <sensor name="camera" type="camera">
      {pose(0, 0, 0.1, 0, 1.5708, 0)}
      <always_on>true</always_on>
      <update_rate>10</update_rate>              <!-- 10 fps: plenty for YOLO on a CPU, cheap to render -->
      <topic>{DRONE_CAMERA_TOPIC}</topic>
      <camera>
        <horizontal_fov>1.2</horizontal_fov>      <!-- ~69 deg, like a typical drone camera -->
        <image><width>640</width><height>480</height><format>R8G8B8</format></image>
        <clip><near>0.1</near><far>300</far></clip>
      </camera>
    </sensor>

    <!-- GPS. The NavSat system (in the world) converts this link's position
         into latitude/longitude using the world's <spherical_coordinates>. -->
    <sensor name="navsat" type="navsat">
      <always_on>true</always_on>
      <update_rate>5</update_rate>                <!-- 5 Hz: enough for a smooth map marker -->
      <topic>{DRONE_NAVSAT_TOPIC}</topic>
    </sensor>"""

    d = MODELS / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.config").write_text(
        f"<?xml version='1.0'?>\n<model><name>{name}</name><version>1.0</version>"
        f"<sdf version='1.9'>model.sdf</sdf><description>Kinematic survey quadcopter with "
        f"downward camera and GPS</description></model>\n")
    (d / "model.sdf").write_text(f"""<?xml version='1.0'?>
<sdf version='1.9'>
<model name='{name}'>
  <link name='base_link'>
    <gravity>false</gravity>                       <!-- don't fall: fly_route.py decides the height -->
    <inertial><mass>1.2</mass>
      <inertia><ixx>0.01</ixx><iyy>0.01</iyy><izz>0.02</izz><ixy>0</ixy><ixz>0</ixz><iyz>0</iyz></inertia>
    </inertial>
    <!-- No <collision>: it can't bump into anything, which is exactly what we want. -->
    {chr(10).join('    ' + v for v in visuals)}
    {sensors}
  </link>
</model>
</sdf>
""")


# ==========================================================================
# 7. Assemble the world
# ==========================================================================
def include(uri, name, p):
    return f"    <include><uri>model://{uri}</uri><name>{name}</name>{p}</include>"


def main():
    print("Building models...")
    build_street()
    widths = {"heliopolis_block_a": build_building("heliopolis_block_a", 20, 3, "cream"),
              "heliopolis_block_b": build_building("heliopolis_block_b", 16, 10, "ochre"),
              "heliopolis_corner_w": build_building("heliopolis_corner_w", 16, 3, "cream", tower_side=-1),
              "heliopolis_corner_e": build_building("heliopolis_corner_e", 16, 3, "cream", tower_side=+1)}
    build_filler("filler_block")
    build_palm(); build_ficus(); build_lamp()
    build_car("car_white", (0.92, 0.92, 0.92)); build_car("car_taxi", (0.95, 0.95, 0.95), taxi=True)
    build_car("car_blue", (0.15, 0.25, 0.55)); build_car("car_red", (0.60, 0.10, 0.10))
    build_litter()
    build_drone()

    inc = [include("heliopolis_street", "street", pose()),
           # The drone waits on the median; its <name> "drone" is what fly_route.py moves.
           include("helio_drone", "drone", pose(*DRONE_START))]

    # --- Buildings: each block walks outward from the junction corner. -----
    # North side faces south (yaw 0); south side is rotated 180 deg to face north.
    for side, y, yaw in ((+1, WALK, 0.0), (-1, -WALK, math.pi)):
        for direction in (-1, +1):                      # west block, east block
            # The tower must point at the side street (toward x=0). On the south
            # side the model is turned around, so its local x is flipped.
            tower_world = -direction
            corner = "heliopolis_corner_e" if tower_world * (1 if side > 0 else -1) > 0 else "heliopolis_corner_w"
            sequence = [corner, "heliopolis_block_b", "heliopolis_block_a", "heliopolis_block_b"]
            edge = SIDE_HALF + 2.0
            for k, model in enumerate(sequence):
                w = widths[model]
                cx = direction * (edge + w / 2)
                inc.append(include(model, f"{model}_{'n' if side > 0 else 's'}{'w' if direction < 0 else 'e'}{k}",
                                   pose(cx, y, 0, 0, 0, yaw)))
                edge += w + 1.0                         # 1 m gap between blocks
            # Two background blocks behind each street block.
            for k in range(2):
                fx = direction * (SIDE_HALF + 20 + k * 34)
                inc.append(include("filler_block", f"filler_{'n' if side > 0 else 's'}{'w' if direction < 0 else 'e'}{k}",
                                   pose(fx, side * 30, 0, 0, 0, yaw)))

    # --- Median: palms every 10 m, lamps every 20 m in between. ------------
    for x in [v for v in range(-75, 76, 10) if abs(v) > SIDE_HALF + 3]:
        inc.append(include("palm_tree", f"palm_{x:+d}", pose(x, 0, 0.2, 0, 0, rng.uniform(0, 6.28))))
    for x in (-70, -50, -30, 30, 50, 70):
        inc.append(include("street_lamp", f"lamp_{x:+d}", pose(x, 0, 0.2)))
    # --- Sidewalk trees, staggered between the two sides. ------------------
    for side in (1, -1):
        for x in (-72, -56, -40, -24, 24, 40, 56, 72):
            inc.append(include("ficus_tree", f"ficus_{'n' if side > 0 else 's'}{x:+d}",
                               pose(x + (8 if side < 0 else 0), side * 9.9, 0.15)))
    # --- Parked cars along both outer curbs. -------------------------------
    cars, k = ["car_white", "car_taxi", "car_blue", "car_red", "car_white", "car_taxi"], 0
    for side in (1, -1):
        x = -HALF_LEN + 6 + rng.uniform(0, 5)
        while x < HALF_LEN - 6:
            if abs(x) > SIDE_HALF + 8 and rng.random() < 0.55:
                inc.append(include(cars[k % len(cars)], f"car_{k:02d}",
                                   pose(x, side * 7.9, 0.02, 0, 0, 0 if side > 0 else math.pi)))
                k += 1
            x += rng.uniform(6, 11)
    # --- Litter + ground-truth file. ----------------------------------------
    litter = scatter_litter(80)
    WORLDS.mkdir(parents=True, exist_ok=True)
    with open(WORLDS / "litter_ground_truth.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["name", "type", "x_m", "y_m", "lat", "lon"])
        for name, kind, x, y, z, yaw in litter:
            inc.append(include(kind, name, pose(x, y, z, 0, 0, yaw)))
            lat, lon = to_latlon(x, y)
            w.writerow([name, kind[7:], f"{x:.2f}", f"{y:.2f}", f"{lat:.7f}", f"{lon:.7f}"])

    world = f"""<?xml version="1.0"?>
<!-- GENERATED by tools/build_world.py - edit the script, not this file. -->
<sdf version="1.9">
  <world name="heliopolis">

    <!-- Physics: 1 ms steps, try to run at real time (factor 1.0).
         Only the drone (added in milestone 2) will be simulated; everything here is static. -->
    <physics name="1ms" type="ignored">
      <max_step_size>0.001</max_step_size>
      <real_time_factor>1.0</real_time_factor>
    </physics>

    <!-- Systems = plugins that add features to the simulation. -->
    <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
    <plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
    <plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
    <!-- Renders camera sensors (the drone camera). ogre2 works on your Radeon via Mesa. -->
    <plugin filename="gz-sim-sensors-system" name="gz::sim::systems::Sensors">
      <render_engine>ogre2</render_engine>
    </plugin>
    <!-- Turns positions into GPS lat/lon for NavSat sensors (the drone GPS). -->
    <plugin filename="gz-sim-navsat-system" name="gz::sim::systems::NavSat"/>

    <!-- Where this world is on Earth: x = East, y = North, z = Up from this point. -->
    <spherical_coordinates>
      <surface_model>EARTH_WGS84</surface_model>
      <world_frame_orientation>ENU</world_frame_orientation>
      <latitude_deg>{ORIGIN_LAT}</latitude_deg>
      <longitude_deg>{ORIGIN_LON}</longitude_deg>
      <elevation>{ORIGIN_ELEV}</elevation>
      <heading_deg>0</heading_deg>
    </spherical_coordinates>

    <scene>
      <ambient>0.55 0.53 0.50 1</ambient>
      <background>0.62 0.78 0.93 1</background>   <!-- Cairo sky blue -->
      <shadows>true</shadows>
      <grid>false</grid>
    </scene>

    <!-- Late-afternoon Cairo sun: the only light, and the only one casting shadows. -->
    <light type="directional" name="sun">
      <cast_shadows>true</cast_shadows>
      <pose>0 0 50 0 0 0</pose>
      <diffuse>1.0 0.95 0.85 1</diffuse>
      <specular>0.3 0.3 0.3 1</specular>
      <direction>-0.45 0.35 -0.82</direction>
    </light>

{chr(10).join(inc)}

  </world>
</sdf>
"""
    (WORLDS / "heliopolis_street.sdf").write_text(world)
    print(f"Wrote worlds/heliopolis_street.sdf with {len(inc)} model instances "
          f"({len(litter)} litter items) and worlds/litter_ground_truth.csv")


if __name__ == "__main__":
    main()
