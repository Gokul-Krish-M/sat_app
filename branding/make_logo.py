"""SAT Attendance logo: face-scan corner brackets around a check mark.

Draws at 8x and downsamples (anti-aliasing). Geometry is in a 108-unit canvas, the
Android adaptive-icon grid (content kept inside the central 66-unit safe zone).
"""

import sys
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(sys.argv[1])
TOP = (0x13, 0x4E, 0xC2)  # deep blue
BOTTOM = (0x0B, 0xA5, 0x8F)  # teal
WHITE = (255, 255, 255, 255)
SS = 8


def gradient(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))  # diagonal
            px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)) + (255,)
    return img


def mark(size: int, color=WHITE, scale: float = 1.0) -> Image.Image:
    """Brackets + check on transparent, in the 108-unit grid."""
    big = size * SS
    u = big / 108 * scale
    off = big / 2 - 54 * u
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def P(x, y):
        return (off + x * u, off + y * u)

    w = round(6.5 * u)
    lo, hi, arm = 27, 81, 13  # frame edges and bracket arm length
    r = w / 2
    for cx, cy, dx, dy in ((lo, lo, 1, 1), (hi, lo, -1, 1), (lo, hi, 1, -1), (hi, hi, -1, -1)):
        pts = [P(cx + dx * arm, cy), P(cx, cy), P(cx, cy + dy * arm)]
        d.line(pts, fill=color, width=w, joint="curve")
        for p in (pts[0], pts[2], pts[1]):
            d.ellipse((p[0] - r, p[1] - r, p[0] + r, p[1] + r), fill=color)
    # check mark
    wc = round(8 * u)
    rc = wc / 2
    pts = [P(41, 55), P(50.5, 64), P(68, 45)]
    d.line(pts, fill=color, width=wc, joint="curve")
    for p in pts:
        d.ellipse((p[0] - rc, p[1] - rc, p[0] + rc, p[1] + rc), fill=color)
    return img.resize((size, size), Image.LANCZOS)


def rounded_icon(size: int, radius_frac=0.22, mark_scale=1.35) -> Image.Image:
    """Full legacy / store icon: gradient rounded square + mark."""
    bg = gradient(size)
    mask = Image.new("L", (size * SS, size * SS), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, size * SS - 1, size * SS - 1), radius=size * SS * radius_frac, fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    icon.paste(bg, (0, 0), mask)
    icon.alpha_composite(mark(size, scale=mark_scale))
    return icon


def main():
    res = OUT / "res"
    densities = {"mdpi": 1, "hdpi": 1.5, "xhdpi": 2, "xxhdpi": 3, "xxxhdpi": 4}
    for name, f in densities.items():
        folder = res / f"mipmap-{name}"
        folder.mkdir(parents=True, exist_ok=True)
        rounded_icon(round(48 * f)).save(folder / "ic_launcher.png")
        fg = round(108 * f)
        mark(fg).save(folder / "ic_launcher_foreground.png")
        bgimg = gradient(fg)
        bgimg.save(folder / "ic_launcher_background.png")
    rounded_icon(512, radius_frac=0.0, mark_scale=1.35).save(OUT / "play_store_512.png")
    rounded_icon(1024).save(OUT / "logo_1024.png")
    # preview sheet: big icon, adaptive circle crop, small sizes, dark/light
    sheet = Image.new("RGBA", (1100, 420), (245, 246, 250, 255))
    sheet.alpha_composite(rounded_icon(360), (30, 30))
    circ = Image.new("RGBA", (216, 216), (0, 0, 0, 0))
    m = Image.new("L", (216, 216), 0)
    ImageDraw.Draw(m).ellipse((0, 0, 215, 215), fill=255)
    a = gradient(216)
    a.alpha_composite(mark(216))
    circ.paste(a, (0, 0), m)
    sheet.alpha_composite(circ, (430, 100))
    x = 690
    for s in (144, 96, 48):
        sheet.alpha_composite(rounded_icon(s), (x, 210 - s // 2))
        x += s + 30
    dark = Image.new("RGBA", (1100, 420), (32, 33, 36, 255))
    dark.alpha_composite(sheet.crop((0, 0, 1100, 420)).point(lambda v: v), (0, 0))
    sheet.save(OUT / "preview.png")


if __name__ == "__main__":
    main()
