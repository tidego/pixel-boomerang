"""Render the fixed offline evaluation screens and score two separate visual tasks."""

import io
import math
import random
import shutil
import subprocess
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont, ImageOps

COLORS = [(229, 57, 70), (234, 157, 30), (35, 183, 85), (47, 133, 238), (163, 82, 229)]


@lru_cache
def font(n):
    return ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", n)


def make(fam, seed, idx):
    rng = random.Random(seed)
    dims = [(1280, 880), (1440, 900), (1600, 1000), (1366, 768)]
    W, H = dims[idx % len(dims)]
    dark = fam in ("terminal", "editor", "photo-overlay")
    bg = "#161d2d" if dark else "#f9fafb"
    fg = "#e7ebf7" if dark else "#1d2636"
    light = "#384459" if dark else "#e1e6ef"
    softness = "#98a8c5" if dark else "#5e7894"
    im = Image.new("RGB", (W, H), bg)
    draw = ImageDraw.Draw(im)
    if fam == "photo-overlay":
        # Deliberately hard synthetic photographic texture, no external assets.
        field = Image.frombytes("RGB", (W, H), rng.randbytes(W * H * 3))
        low = Image.frombytes(
            "RGB", (W // 75, H // 75), rng.randbytes((W // 75) * (H // 75) * 3)
        ).resize((W, H), Image.Resampling.BICUBIC)
        im = Image.blend(low, field, [0.06, 0.14, 0.24, 0.46][idx % 4])
        draw = ImageDraw.Draw(im)
        for j in range(8):
            a, b = rng.randrange(270, W - 150), rng.randrange(120, H - 140)
            draw.ellipse((a, b, a + 120, b + 120), outline=rng.choice(COLORS), width=4)
    elif fam == "dashboard":
        for block in range(3):
            top = 82 + (H - 105) * block // 3
            step = (H - 120) // 3
            for i in range(7):
                y = top + i * step // 7
                draw.line((245, y, W - 40, y), fill=light, width=1)
            for k, color in enumerate(COLORS):
                path = []
                for x in range(257, W - 40, 3):
                    path.append(
                        (
                            x,
                            top
                            + int(
                                (
                                    0.5
                                    + 0.17 * math.sin(x / 56 + k)
                                    + 0.1 * math.sin(x / 14 + k)
                                    + rng.uniform(-0.16, 0.16)
                                )
                                * step
                            ),
                        )
                    )
                draw.line(path, fill=color, width=1 + block)
            draw.text(
                (252, top), "service latencies    " + str(seed % 100000), font=font(13), fill=fg
            )
    elif fam == "diagram":
        for n in range(130):
            x0, y0 = rng.randrange(242, W - 162), rng.randrange(76, H - 42)
            x1, y1 = rng.randrange(242, W - 162), rng.randrange(76, H - 42)
            draw.line(
                [(x0, y0), (x1, y0), (x1, y1)], fill=rng.choice(COLORS), width=rng.randrange(1, 4)
            )
        for i in range(7):
            for j in range(6):
                x = 256 + j * (W - 254) // 6
                y = 105 + i * (H - 140) // 7
                draw.rounded_rectangle(
                    (x, y, x + 136, y + 51), 5, fill=bg, outline=rng.choice(COLORS), width=2
                )
                draw.text(
                    (x + 8, y + 12), f"node {rng.randrange(10000):04d}", font=font(15), fill=fg
                )
    elif fam == "form":
        for i in range((H - 100) // 36):
            y = 81 + i * 36
            draw.line((234, y + 32, W - 26, y + 32), fill=light)
            for j, v in enumerate(
                [
                    "Order " + str(rng.randrange(1000000)),
                    str(rng.randrange(100, 9999)) + ".00",
                    rng.choice(["Approved", "Refunded", "Pending"]),
                    f"11/{rng.randrange(1, 29):02d}/26",
                    f"item-{rng.randrange(10000):04d}",
                ]
            ):
                draw.text(
                    (251 + j * (W - 245) // 5, y + 6),
                    v,
                    font=font(13 + idx % 5),
                    fill=fg if j != 2 else rng.choice(COLORS),
                )
    else:
        for i in range((H - 90) // 19):
            y = 73 + i * 19
            draw.text((234, y), str(i).zfill(3), font=font(12), fill=softness)
            if fam == "editor":
                words = [
                    "    " * rng.randrange(3) + "let ",
                    f"obj{rng.randrange(500):03d}",
                    " = parse(",
                    f'"value_{rng.getrandbits(24):06x}"',
                    ").unwrap_or(",
                    str(rng.randrange(30000)),
                    ");",
                ]
            else:
                words = [
                    f"{rng.randrange(24):02d}:{rng.randrange(60):02d}:{rng.randrange(60):02d} ",
                    rng.choice(["INFO  ", "WARN  ", "ERROR "]),
                    f"mod{rng.randrange(1000):03d}/test{rng.randrange(10000):04d}  ",
                    f"{rng.getrandbits(64):016x}   ",
                    str(rng.randrange(2500)) + "ms",
                ]
            x = 288
            for k, word in enumerate(words):
                draw.text(
                    (x, y),
                    word,
                    fill=fg if k % 2 == 0 else COLORS[(i + k) % len(COLORS)],
                    font=font(13 + (idx % 3)),
                )
                x += int(font(13 + (idx % 3)).getlength(word))
    draw.rectangle((0, 0, W, 55), fill=light)
    draw.text((24, 14), f"{fam.upper()}  {idx + 1:02d}   /   RESULTS", font=font(20), fill=fg)
    draw.rectangle((0, 56, 212, H), fill=bg)
    draw.text((24, 86), "TRACE IDs", font=font(15), fill=softness)
    codes = [str(x) for x in rng.sample(range(100000, 1000000), 5)]
    for j, code in enumerate(codes):
        draw.text((34, 127 + 33 * j), code, font=font([11, 13, 15, 17, 20][j]), fill=fg)
    draw.text((24, 320), "STATUS", font=font(15), fill=softness)
    dots = []
    for i in range(8):
        x, y, r = 34, 376 + 37 * i, [1, 2, 3, 5][i % 4]
        color = rng.randrange(5)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=COLORS[color])
        draw.text((58, y - 10), f"node-{i:02d}", font=font(14), fill=fg)
        dots.append([x, y, color])
    # Include both PNG and JPEG inputs; the initial attachment is always PNG.
    kind = "JPEG" if idx in (2, 6) or (fam == "photo-overlay" and idx in (1, 5, 7)) else "PNG"
    buf = io.BytesIO()
    im.save(buf, format=kind, quality=94, subsampling=0)
    return buf.getvalue(), dict(
        family=fam, width=W, height=H, codes=codes, dots=dots, dark=dark, kind=kind
    )


def score(im, truth):
    im = im.convert("RGB")
    if im.size != (truth["width"], truth["height"]):
        im = im.resize((truth["width"], truth["height"]), Image.Resampling.LANCZOS)
    crop = im.crop((18, 110, 158, 301)).convert("L")
    if truth["dark"]:
        crop = ImageOps.invert(crop)
    gray = crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS)
    s = io.BytesIO()
    gray.save(s, "PNG")
    p = subprocess.run(
        [
            shutil.which("tesseract"),
            "stdin",
            "stdout",
            "-l",
            "eng",
            "--psm",
            "6",
            "-c",
            "tessedit_char_whitelist=0123456789",
        ],
        input=s.getvalue(),
        capture_output=True,
        timeout=15,
        env={"OMP_THREAD_LIMIT": "1", "PATH": "/opt/homebrew/bin:/bin:/usr/bin"},
    )
    if p.returncode:
        raise RuntimeError("Tesseract failed")
    recognized = p.stdout.decode().strip().split()
    text = [int(z in recognized) for z in truth["codes"]]
    hits = []
    for x, y, k in truth["dots"]:
        rgb = im.getpixel((x, y))
        pred = min(
            range(len(COLORS)),
            key=lambda n: sum((value - anchor) ** 2 for value, anchor in zip(rgb, COLORS[n])),
        )
        hits.append(int(k == pred))
    return text, hits
