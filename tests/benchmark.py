"""Reproduce the README measurements using fresh, deterministic, synthetic inputs."""

import argparse
import asyncio
import json
import os
import platform
import random
import statistics
import sys
from pathlib import Path

from adapter import operation
from cases import answer, decode, url, user
from notices import inspect_images
from PIL import Image, ImageDraw, ImageFont
from PIL import __version__ as pillow_version
from stability import resume_chain
from transport import one


def reduction(before, after):
    return round(100 * (before - after) / before, 2)


def screen(index):
    """A synthetic terminal window. No system font, screen capture or local file is read."""
    rng = random.Random(712 + index)
    image = Image.new("RGB", (1280, 880), "#161922")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=19)
    draw.rectangle((0, 0, 1279, 46), fill="#252936")
    for i, color in enumerate(("#ee766d", "#e4bb61", "#6cc987")):
        draw.ellipse((20 + i * 24, 16, 34 + i * 24, 30), fill=color)
    draw.text(
        (130, 11), f"Build {index + 1:02d}   /   synthetic test data", font=font, fill="#ccd4f1"
    )
    for i in range(31):
        label = rng.choice(("Checking", "Building", "Testing", "Indexing", "Reading"))
        name = rng.choice(("renderer", "transport", "graphics", "history", "storage", "buffers"))
        y = 62 + 26 * i
        draw.text((25, y), f"{i + 1:02d}", font=font, fill="#677394")
        draw.text((91, y), label, font=font, fill="#7adaab")
        draw.text(
            (255, y),
            f"{name}/case_{rng.randrange(9000):04d}  {rng.getrandbits(32):08x}",
            font=font,
            fill="#dfdef0",
        )
        draw.text((713, y), f"{rng.randrange(10, 990):3d} ms", font=font, fill="#ecbd72")
        draw.line((901, y + 11, 901 + rng.randrange(18, 321), y + 11), fill="#698be0", width=6)
    return url(image)


def screen_case(images):
    items = [user(*images), answer(), user()]
    initial, _ = operation(items[:1])
    output, _ = operation(items)
    assert initial == output[:1]
    rows = inspect_images(output)
    assert len(rows) == len(images)
    before = sum(map(len, images))
    after = sum(len(src) for src, _ in rows)
    sizes = []
    for old, (src, ref) in zip(images, rows):
        a, b = decode(old), decode(src)
        assert b.size == a.size
        if not ref:
            assert b.convert("RGB").tobytes() == a.convert("RGB").tobytes()
        sizes.append(b.size)
    return {
        "count": len(images),
        "dimensions": sorted(set(sizes)),
        "before": before,
        "after": after,
        "saved_pct": reduction(before, after),
        "webp": sum(src.startswith("data:image/webp;") for src, _ in rows),
        "lossy": sum(ref is not None for _, ref in rows),
        "changed_on_replay": 0,
    }


def replay(frames):
    dropped = next(i for i, f in enumerate(frames) if f.get("dropped"))
    first = next(f for f in frames if f["images"])
    repeated = frames[dropped + 1]
    assert repeated["mode"] == "full" and len(repeated["images"]) == 1
    return first, repeated


def summary(numbers):
    return {"min": min(numbers), "median": statistics.median(numbers), "max": max(numbers)}


async def benchmark(runs):
    cli = Path(os.environ["BOOMERANG_CLI"])
    stock = Path(os.environ["BOOMERANG_OFFICIAL"])
    screens = [screen(i) for i in range(12)]
    result = {
        "codex": os.environ["BOOMERANG_VERSION"],
        "platform": platform.system() + " " + platform.machine(),
        "python": platform.python_version(),
        "pillow": pillow_version,
        "policy": "stable WebP, method 4, lossless then optional Q85 above 128 KiB",
        "method": "Loopback Responses mock. Data URLs, compact JSON re-serialization (json), and received JSON payload (body) in bytes before transport framing or compression.",
        "fixture": "1280x960 PNG, RGB random bytes with seed 30117",
        "screens": [screen_case(screens[:1]), screen_case(screens)],
        "runs_per_transport_pair": runs,
    }
    assert all(r["webp"] == r["count"] and r["after"] < r["before"] for r in result["screens"])
    for mode in ("drop", "fallback"):
        rows = []
        formats = set()
        for run in range(runs):
            print(f"{mode} pair {run + 1}/{runs}", file=sys.stderr, flush=True)
            # Alternate order to avoid always giving the second binary a warm file cache.
            obs = {}
            for patched in (False, True) if run % 2 == 0 else (True, False):
                exe = cli if patched else stock
                obs[patched] = replay(await one(exe, mode, patched, quiet=True))
            (start1, full1), (start2, full2) = obs[False], obs[True]
            assert start1["image_hashes"] == full1["image_hashes"]
            assert start2["image_hashes"] == full2["image_hashes"]
            assert start2["notices"] == full2["notices"]
            assert full1["transport"] == full2["transport"] == ("ws" if mode == "drop" else "http")
            formats.add((start1["formats"][0], full2["formats"][0]))
            assert start1["formats"] == full1["formats"]
            assert start2["formats"] == full2["formats"]
            assert full1["body_bytes"] > full2["body_bytes"] > full2["images"][0]
            rows.append(
                {
                    "official_body": full1["body_bytes"],
                    "patched_body": full2["body_bytes"],
                    "body_saved_pct": reduction(full1["body_bytes"], full2["body_bytes"]),
                    "first_official_image": start1["images"][0],
                    "first_patched_image": start2["images"][0],
                    "official_image": full1["images"][0],
                    "patched_image": full2["images"][0],
                    "official_json": full1["bytes"],
                    "patched_json": full2["bytes"],
                    "image_saved_pct": reduction(full1["images"][0], full2["images"][0]),
                    "json_saved_pct": reduction(full1["bytes"], full2["bytes"]),
                }
            )
        assert len(formats) == 1
        result[mode] = {key: summary([r[key] for r in rows]) for key in rows[0]}
        result[mode]["original_format"], result[mode]["patched_format"] = formats.pop()
    result["resume_chain"] = await resume_chain(cli, stock)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, choices=range(1, 31), default=3)
    asyncio.run(benchmark(parser.parse_args().runs))
