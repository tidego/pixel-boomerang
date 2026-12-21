"""Optional 96-image end-to-end evaluation. Uses only a local Responses server.

Run via ./boomerang holdout or use the same three binary paths as benchmark.py.
Requires Menlo, Tesseract with eng, and the pinned test environment.
"""

import asyncio
import base64
import hashlib
import io
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from adapter import operation
from aiohttp import web
from cases import answer, marker, output, user
from golden_screens import make, score
from notices import is_note
from PIL import Image, __version__ as pillow_version
from transport import Fixture, cli, events

FAMILIES = ("terminal", "form", "dashboard", "diagram", "editor", "photo-overlay")
# SHA-256 of the concatenated binary SHA-256 values of the 96 original files.
SOURCE_SET = "278da9565ef31002945f2ee40c2390bd4a1b44f0d796fa9a73df125c9afcf3a1"


def slots(data):
    for item in data["input"]:
        parts = item.get("content", item.get("output"))
        if isinstance(parts, list):
            for i, part in enumerate(parts):
                if part["type"] == "input_image":
                    note = parts[i - 1] if i and is_note(parts[i - 1]) else None
                    yield note, part


class Sequence(Fixture):
    def __init__(self, paths):
        super().__init__("ws")
        self.paths = paths
        self.first = []
        self.replays = {}
        self.deltas = 0
        self.sizes = {}

    def receive(self, data, protocol):
        self.seq += 1
        identity = f"resp_{self.seq}"
        if data.get("generate") is False:
            return events(identity, 0)
        if self.step < len(self.paths):
            self.deltas += int(self.step > 0 and bool(data.get("previous_response_id")))
            self.first.append(list(slots(data)))
            self.step += 1
            if self.step < len(self.paths):
                result = events(identity, 1, self.paths[self.step])
                result[1]["item"]["call_id"] = f"call_{self.step}"
                return result
        else:
            self.replays[protocol] = list(slots(data))
            self.sizes[protocol] = self.body_size
        return events(identity, 3)


async def capture(exe, sources, *, legacy=False):
    with tempfile.TemporaryDirectory(prefix="boomerang-holdout-") as tmp:
        root = Path(tmp).resolve()
        home = root / "codex"
        home.mkdir()
        paths = []
        for i, (blob, truth) in enumerate(sources):
            name = ("probe" + (str(i) if i else "")) + (
                ".png" if truth["kind"] == "PNG" else ".jpg"
            )
            path = root / name
            path.write_bytes(blob)
            paths.append(path)
        seq = Sequence(paths)
        app = web.Application(client_max_size=64 << 20)
        app.router.add_route("*", "/v1/responses", seq.handle)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            base = f"http://127.0.0.1:{runner.addresses[0][1]}/v1"
            await cli(root, base, exe, "ws", legacy=legacy)
            assert seq.step == 8 and seq.deltas == 7 and all(len(row) == 1 for row in seq.first)
            for path in paths:
                path.unlink()
            template = root / "seed"
            home.rename(template)
            for protocol in ("ws", "http"):
                shutil.copytree(template, home)
                await cli(root, base, exe, protocol, resume=True, legacy=legacy)
                shutil.rmtree(home)
            first = [row[0] for row in seq.first]
            # Compare full image parts, including detail and adjacent recall text.
            changed = sum(
                a != b or a != c
                for a, b, c in zip(first, seq.replays["ws"], seq.replays["http"], strict=True)
            )
            assert seq.replays["ws"] == seq.replays["http"]
            if not legacy:
                assert changed == 0, f"{changed} image slots changed on resume"
            return first, seq.replays["http"], seq.sizes, changed
        finally:
            await runner.cleanup()


def evaluate(replay, sizes, sources, mode):
    counts = dict(digits=0, colors=0, lossy=0, lossless_webp=0, unchanged=0, resized=0)
    for (note, part), (original, truth) in zip(replay, sources, strict=True):
        raw = base64.b64decode(part["image_url"].split(",", 1)[1], validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            if image.size != (truth["width"], truth["height"]):
                assert mode == "legacy"
                counts["resized"] += 1
            if raw == original:
                assert not note
                counts["unchanged"] += 1
            elif mode == "legacy":
                assert note and image.format == "JPEG"
                counts["lossy"] += 1
            else:
                assert mode == "webp" and image.format == "WEBP"
                if note:
                    counts["lossy"] += 1
                else:
                    with Image.open(io.BytesIO(original)) as reference:
                        assert image.convert("RGB").tobytes() == reference.convert("RGB").tobytes()
                    counts["lossless_webp"] += 1
            text, dots = score(image, truth)
            counts["digits"] += sum(text)
            counts["colors"] += sum(dots)
    return {**counts, "replay_bytes": sizes}


def audit_cost(official, webp):
    # Time the Rust module in a fresh process, then again in the same process.
    # Do not include CLI startup, JSON parsing, transport or model inference.
    items = [user(official[0][1]["image_url"])]
    for i, (_, part) in enumerate(official[1:], 1):
        call = f"call_{i}"
        items.extend([{**marker(), "call_id": call}, output(part["image_url"], call=call)])
    results, timings = operation(items + [answer(), user()])
    for (marker1, row1), (marker2, row2) in zip(slots({"input": results}), webp, strict=True):
        assert row1["image_url"] == row2["image_url"] and bool(marker1) == bool(marker2)
    match = re.fullmatch(r"first_ms=(\d+) cached_ms=(\d+)", timings)
    assert match
    return dict(cold=int(match.group(1)), warm=int(match.group(2)))


def summarize(rows):
    largest = sorted(max(r["replay_bytes"].values()) for r in rows)
    return {
        **{k: sum(row[k] for row in rows) for k in rows[0] if k != "replay_bytes"},
        "median": int(statistics.median(largest)),
        "p90": largest[math.ceil(len(rows) * 0.9) - 1],
        "peak": largest[-1],
        "over_10_mib": sum(n > 10 * 1024**2 for n in largest),
        "sessions": rows,
    }


async def main():
    if not shutil.which("tesseract"):
        raise SystemExit(
            "Tesseract with English language data is required for the optional holdout."
        )
    programs = {
        "official": Path(os.environ["BOOMERANG_OFFICIAL"]).resolve(),
        "legacy": Path(os.environ["BOOMERANG_CLI"]).resolve(),
        "webp": Path(os.environ["BOOMERANG_CLI"]).resolve(),
    }
    versions = {
        subprocess.check_output([exe, "--version"], text=True).strip()
        for exe in set(programs.values())
    }
    assert len(versions) == 1
    rows = {name: [] for name in programs}
    costs = []
    digest = hashlib.sha256()
    for session in range(12):
        family = FAMILIES[session % len(FAMILIES)]
        print(f"Holdout {session + 1}/12, {family}", file=sys.stderr, flush=True)
        sources = [make(family, 896531000 + session * 10 + j, j) for j in range(8)]
        for blob, _ in sources:
            digest.update(hashlib.sha256(blob).digest())
        images = {}
        order = list(programs)
        start = session % len(order)
        for name in order[start:] + order[:start]:
            first, replay, sizes, changed = await capture(
                programs[name], sources, legacy=name == "legacy"
            )
            images[name] = first
            row = evaluate(replay, sizes, sources, name)
            rows[name].append({**row, "image_fields_changed_on_replay": changed})
        assert images["official"] == images["legacy"]
        costs.append(audit_cost(images["official"], images["webp"]))
    if digest.hexdigest() != SOURCE_SET:
        raise RuntimeError("Generated inputs differ from the frozen set. Check fonts and Pillow.")
    report = {
        "codex": versions.pop(),
        "pillow": pillow_version,
        "tesseract": subprocess.check_output(["tesseract", "--version"], text=True).splitlines()[0],
        "source_set": digest.hexdigest(),
        "method": "12 sessions, 8 images each. Maximum of WS and HTTP decoded JSON bytes per session. Nearest-rank P90. Visual scores use the replayed images at original display size. No provider traffic or KV telemetry.",
        "legacy_budget_kib": 1536,
        "families_in_order_twice": FAMILIES,
        "numeric_fields": 480,
        "color_dots": 768,
        "native_8_image_module_ms": {
            "median_cold": statistics.median(c["cold"] for c in costs),
            "median_warm": statistics.median(c["warm"] for c in costs),
            "sessions": costs,
        },
        **{name: summarize(r) for name, r in rows.items()},
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
