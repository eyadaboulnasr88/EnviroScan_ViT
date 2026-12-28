#!/usr/bin/env python3
"""
make_textures.py - paints every texture the Heliopolis world uses.

WHY generate textures with code instead of downloading photos?
  * No licensing worries, nothing to download, works offline.
  * Every texture is exactly 1024x1024 (the "1K" budget we agreed on for an
    integrated GPU). 1K RGB = ~3 MB of video memory each (+1/3 for mipmaps).
  * Every texture is SEAMLESS: its right edge matches its left edge and its
    top matches its bottom, so we can repeat (tile) it across a 160 m road
    without visible seams. That's the trick that makes a small texture cover
    a big area.

Run:  python3 tools/make_textures.py      (writes into models/helio_materials/textures)
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S = 1024                                  # texture size in pixels (1K)
OUT = Path(__file__).resolve().parent.parent / "models" / "helio_materials" / "textures"
rng = np.random.default_rng(7)            # fixed seed -> same textures every run


# --------------------------------------------------------------------------
# Noise helpers
# --------------------------------------------------------------------------
def seamless_noise(cells: int) -> np.ndarray:
    """Smooth random values in [0,1] that tile perfectly.

    HOW: make a small random grid, repeat it 3x3, upscale the whole thing
    smoothly (bicubic) and keep only the middle copy. Because the middle
    copy's neighbours are copies of itself, its edges blend into its own
    opposite edges -> seamless.
    """
    small = rng.random((cells, cells)).astype(np.float32)
    big = Image.fromarray(np.tile(small, (3, 3)), mode="F")
    big = big.resize((3 * S, 3 * S), Image.BICUBIC)
    return np.asarray(big)[S:2 * S, S:2 * S]


def fbm(octaves=(4, 8, 16, 32, 64)) -> np.ndarray:
    """'Fractal' noise: big soft blotches + smaller and smaller detail.
    Real surfaces (stucco, asphalt, sand) look like this at every scale."""
    total, weight, norm = np.zeros((S, S), np.float32), 1.0, 0.0
    for cells in octaves:
        total += weight * seamless_noise(cells)
        norm += weight
        weight *= 0.5
    total /= norm
    return (total - total.min()) / (total.max() - total.min())


def grain(amount: float) -> np.ndarray:
    """Per-pixel noise (sand grains, aggregate). Independent per pixel, so it
    is automatically seamless."""
    return (rng.random((S, S)).astype(np.float32) - 0.5) * amount


def colorize(base_rgb, variation: np.ndarray) -> np.ndarray:
    """Multiply a base colour by a brightness map -> HxWx3 float image."""
    return np.clip(np.array(base_rgb, np.float32)[None, None, :] * variation[..., None], 0, 1)


def save(img: np.ndarray, name: str):
    OUT.mkdir(parents=True, exist_ok=True)
    Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8), "RGB").save(OUT / name, optimize=True)
    print(f"  wrote {name}")


def to_np(pil_img) -> np.ndarray:
    return np.asarray(pil_img.convert("RGB"), np.float32) / 255.0


# --------------------------------------------------------------------------
# Ground surfaces (seen by the downward drone camera -> the most effort here)
# --------------------------------------------------------------------------
def asphalt():
    # Tiles every 8 m. Dark grey with soft patches, fine aggregate, light stones
    # and darker oil stains where cars park.
    patches = 0.85 + 0.25 * fbm()
    img = colorize((0.29, 0.29, 0.30), patches + grain(0.18))
    stones = rng.random((S, S)) > 0.985
    img[stones] = np.clip(img[stones] * 1.7, 0, 1)
    oil = fbm((3, 6, 12))
    img *= (1 - 0.12 * np.clip((oil - 0.66) * 4, 0, 1))[..., None]   # soft-edged stains
    save(img, "asphalt.png")


def sand():
    # Dusty desert ground around the city block (Heliopolis sits on the desert edge).
    img = colorize((0.80, 0.70, 0.53), 0.85 + 0.25 * fbm() + grain(0.12))
    pebbles = rng.random((S, S)) > 0.992
    img[pebbles] *= 0.6
    save(img, "sand.png")


def median_soil():
    # Central reservation: dry soil with patchy grass.
    soil = colorize((0.52, 0.42, 0.30), 0.85 + 0.3 * fbm() + grain(0.15))
    grass = colorize((0.33, 0.47, 0.20), 0.8 + 0.4 * fbm((16, 32, 64)) + grain(0.25))
    mask = np.clip((fbm((4, 8, 16)) - 0.45) * 6, 0, 1)[..., None]     # soft-edged grass patches
    save(soil * (1 - mask) + grass * mask, "median.png")


def sidewalk_tiles():
    # 4 m x 4 m texture = 8 x 8 tiles of 50 cm. Two-tone checker like many Cairo
    # pavements, grout lines, a few cracked/dirty tiles, overall grime.
    n, px = 8, S // 8
    img = np.zeros((S, S, 3), np.float32)
    terracotta, beige = np.array([0.62, 0.38, 0.30]), np.array([0.74, 0.70, 0.62])
    for i in range(n):
        for j in range(n):
            c = terracotta if (i + j) % 2 else beige
            c = c * rng.uniform(0.9, 1.08)                       # each tile slightly different
            if rng.random() < 0.06:
                c = c * 0.7                                      # stained / broken tile
            img[i * px:(i + 1) * px, j * px:(j + 1) * px] = c
    img *= (0.88 + 0.2 * fbm() + grain(0.08))[..., None]          # grime + texture
    grout = np.zeros((S, S), bool)
    for k in range(n):
        grout[k * px:k * px + 4, :] = True
        grout[:, k * px:k * px + 4] = True
    img[grout] = 0.35
    save(img, "sidewalk.png")


def curb_stripes():
    # Cairo curbs are painted black/white. Texture = 1 m: half black, half white.
    img = np.ones((S, S, 3), np.float32) * 0.88
    img[:, : S // 2] = 0.08
    img *= (0.85 + 0.25 * fbm() + grain(0.1))[..., None]          # chipped, dusty paint
    save(img, "curb.png")


def roof_concrete():
    # Flat concrete roofs (the drone sees these the most!). 8 m texture,
    # 2 m slabs, tar patches, stains.
    img = colorize((0.63, 0.61, 0.57), 0.82 + 0.3 * fbm() + grain(0.1))
    tar = np.clip((fbm((4, 8)) - 0.7) * 4, 0, 1)
    img *= (1 - 0.18 * tar)[..., None]                               # soft tar patches
    for k in range(4):
        p = k * S // 4
        img[p:p + 5, :] *= 0.7
        img[:, p:p + 5] *= 0.7
    save(img, "roof.png")


# --------------------------------------------------------------------------
# Facades (Heliopolis "Baron Empain" style: cream/ochre stucco, tall arched
# windows with wooden shutters, arcades on the ground floor)
# --------------------------------------------------------------------------
def stucco(base_rgb):
    return colorize(base_rgb, 0.9 + 0.12 * fbm() + grain(0.05))


def arch_shape(draw, x0, y0, x1, y1, fill):
    """Rectangle with a semicircular top - the signature Heliopolis arch.
    (PIL's y axis points DOWN, so y0 is the top.)"""
    r = (x1 - x0) / 2
    draw.rectangle([x0, y0 + r, x1, y1], fill=fill)
    draw.pieslice([x0, y0, x1, y0 + 2 * r], 180, 360, fill=fill)


def facade_upper(name, wall_rgb, shutter_rgb):
    """One window bay: 4 m wide x 3.6 m tall (one floor). The mesh repeats it."""
    base = Image.fromarray((stucco(wall_rgb) * 255).astype(np.uint8))
    d = ImageDraw.Draw(base)
    light = tuple(min(255, int(c * 255 * 1.1)) for c in wall_rgb)
    dark = tuple(int(c * 255 * 0.75) for c in wall_rgb)

    # Pilasters at both edges -> visible columns between neighbouring bays.
    d.rectangle([0, 0, 40, S], fill=light)
    d.rectangle([S - 40, 0, S, S], fill=light)
    # Moulded floor band at the bottom and a frieze under the next floor.
    d.rectangle([0, S - 70, S, S], fill=light)
    d.line([0, S - 70, S, S - 70], fill=dark, width=6)
    d.rectangle([0, 0, S, 30], fill=dark)
    # Window: frame, shutters, dark glass.
    x0, x1, y0, y1 = 300, 724, 150, S - 110
    arch_shape(d, x0 - 26, y0 - 26, x1 + 26, y1 + 10, light)          # stucco frame
    arch_shape(d, x0, y0, x1, y1, (32, 36, 42))                       # glass
    shutter = tuple(int(c * 255) for c in shutter_rgb)
    for sx0, sx1 in ((x0, x0 + 120), (x1 - 120, x1)):                 # half-open shutters
        d.rectangle([sx0, y0 + 212, sx1, y1], fill=shutter)
        for yy in range(y0 + 225, y1, 22):                            # louvres
            d.line([sx0 + 6, yy, sx1 - 6, yy], fill=tuple(int(c * 0.6) for c in shutter), width=5)
    d.polygon([(512, y0 - 60), (480, y0 - 20), (544, y0 - 20)], fill=dark)   # keystone
    # Ornamental rosettes on the wall either side of the window.
    for cx in (150, S - 150):
        d.ellipse([cx - 45, 330, cx + 45, 420], outline=dark, width=8)
        d.ellipse([cx - 15, 360, cx + 15, 390], fill=dark)
    img = to_np(base.filter(ImageFilter.GaussianBlur(1.2)))          # soften hard pixel edges
    img *= (0.95 + 0.08 * fbm((8, 16)))[..., None]                     # weathering
    save(img, name)


def facade_arcade(name, wall_rgb):
    """Ground-floor arcade bay: 4 m wide x 4.5 m tall. Deep shaded arch with a
    lit shop window inside."""
    base = Image.fromarray((stucco(np.array(wall_rgb) * 0.95) * 255).astype(np.uint8))
    d = ImageDraw.Draw(base)
    light = tuple(min(255, int(c * 255 * 1.08)) for c in wall_rgb)
    dark = tuple(int(c * 255 * 0.7) for c in wall_rgb)
    x0, x1, y0 = 150, 874, 120
    arch_shape(d, x0 - 30, y0 - 30, x1 + 30, S, light)                # arch moulding
    arch_shape(d, x0, y0, x1, S, (46, 38, 32))                        # shaded interior
    d.rectangle([x0 + 60, 560, x1 - 60, S - 40], fill=(150, 135, 105))  # shop window glow
    d.rectangle([x0 + 60, 470, x1 - 60, 540], fill=(120, 40, 35))      # shop sign
    for xx in range(x0 + 60, x1 - 60, 120):                            # window mullions
        d.line([xx, 560, xx, S - 40], fill=(60, 50, 40), width=10)
    d.rectangle([0, 470, x0 - 30, 500], fill=dark)                     # column capitals
    d.rectangle([x1 + 30, 470, S, 500], fill=dark)
    d.rectangle([0, S - 40, S, S], fill=dark)                          # base plinth
    img = to_np(base.filter(ImageFilter.GaussianBlur(1.2)))
    save(img, name)


if __name__ == "__main__":
    print(f"Painting textures into {OUT}")
    asphalt()
    sand()
    median_soil()
    sidewalk_tiles()
    curb_stripes()
    roof_concrete()
    CREAM, OCHRE = (0.91, 0.83, 0.66), (0.86, 0.64, 0.45)
    facade_upper("facade_cream.png", CREAM, (0.24, 0.36, 0.28))       # green shutters
    facade_upper("facade_ochre.png", OCHRE, (0.40, 0.26, 0.16))       # brown shutters
    facade_arcade("arcade_cream.png", CREAM)
    facade_arcade("arcade_ochre.png", OCHRE)
    print("done")
