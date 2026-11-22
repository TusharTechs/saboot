"""Render synthetic router-panel photos with known light states, for testing the
router-light reader without a real device. Writes eval/router/<name>.jpg and labels.json.

    .venv/bin/python scripts/router_images.py
"""
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "eval" / "router"
COLORS = {"green": (40, 220, 90), "red": (235, 40, 40), "off": (55, 58, 62)}

STATES = {
    "all_green": {"power": "on", "pon": "on", "los": "off", "internet": "on"},
    "los_red": {"power": "on", "pon": "off", "los": "red", "internet": "off"},
    "no_internet": {"power": "on", "pon": "on", "los": "off", "internet": "off"},
    "powered_off": {"power": "off", "pon": "off", "los": "off", "internet": "off"},
}


def render(state: dict, seed: int, glare: bool = False, blur: float = 0.0) -> Image.Image:
    rnd = random.Random(seed)
    w, h = 960, 640
    img = Image.new("RGB", (w, h), (rnd.randint(170, 210), rnd.randint(160, 200), rnd.randint(140, 180)))
    d = ImageDraw.Draw(img)
    # router body
    x0, y0 = 120 + rnd.randint(-30, 30), 180 + rnd.randint(-30, 30)
    d.rounded_rectangle([x0, y0, x0 + 720, y0 + 260], radius=36, fill=(236, 238, 240), outline=(190, 192, 196), width=4)
    d.text((x0 + 40, y0 + 30), "LineOne ONT-G4", fill=(90, 94, 100), font=ImageFont.load_default(size=30))
    leds = [("POWER", "green" if state["power"] == "on" else "off"),
            ("PON", "green" if state["pon"] == "on" else "off"),
            ("LOS", "red" if state["los"] == "red" else "off"),
            ("INTERNET", "green" if state["internet"] == "on" else "off"),
            ("LAN", "green" if state["power"] == "on" else "off")]
    font = ImageFont.load_default(size=22)
    for i, (label, colour) in enumerate(leds):
        cx, cy = x0 + 90 + i * 135, y0 + 150
        c = COLORS[colour]
        if colour != "off":
            glow = Image.new("RGB", img.size, (0, 0, 0))
            ImageDraw.Draw(glow).ellipse([cx - 34, cy - 34, cx + 34, cy + 34], fill=tuple(v // 2 for v in c))
            img = Image.blend(img, Image.composite(glow, img, glow.convert("L").point(lambda v: 255 if v else 0)), 0.35)
            d = ImageDraw.Draw(img)
        d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=c, outline=(120, 120, 120))
        d.text((cx - 30, cy + 34), label, fill=(70, 72, 78), font=font)
    if glare:
        g = Image.new("L", img.size, 0)
        ImageDraw.Draw(g).ellipse([x0 + 200, y0 + 60, x0 + 520, y0 + 260], fill=150)
        img = Image.composite(Image.new("RGB", img.size, (255, 255, 255)), img, g.filter(ImageFilter.GaussianBlur(40)))
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    return img.rotate(rnd.uniform(-6, 6), expand=False, fillcolor=(120, 110, 100))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    labels = {}
    n = 0
    for name, state in STATES.items():
        for variant, kw in [("clean", {}), ("glare", {"glare": True}), ("blur", {"blur": 2.5})]:
            n += 1
            fname = f"{name}_{variant}.jpg"
            render(state, seed=n, **kw).save(OUT / fname, quality=85)
            labels[fname] = {**state, "variant": variant}
    (OUT / "labels.json").write_text(json.dumps(labels, indent=2))
    print(f"wrote {len(labels)} images to {OUT}")


if __name__ == "__main__":
    main()
