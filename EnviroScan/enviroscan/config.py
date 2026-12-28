from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CFG = yaml.safe_load((ROOT / "config.yaml").read_text())
DATA = ROOT / "data"


def image_cm_px(width, height, height_m, photo=False, lens=0.5):
    """Ground size of one pixel, in cm, for the iPhone at this height.

    Video: the short side is the reference, since cropped clips keep it.
    Photo: 4:3 photos show more on the short side than video does, so the long
    side is the reference. A 1x lens sees half as much ground as the 0.5x lens.
    """
    c = CFG["camera"]
    ref = (c["ref_long_side_px"] / max(width, height) if photo
           else c["ref_short_side_px"] / min(width, height))
    return c["ref_cm_px"] * (height_m / c["ref_height_m"]) * ref * (0.5 / lens)


def model_list():
    return [{"id": k, "name": m["name"], "cm_px": m["cm_px"], "mode": m["mode"],
             "conf": m["conf"], "available": (ROOT / m["path"]).exists()}
            for k, m in CFG["models"].items()]
