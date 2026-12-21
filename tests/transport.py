"""Black-box CLI regression tests against a loopback-only mock Responses endpoint.

Synthetic images, an isolated home, no real tokens or remote inference calls.
"""

import argparse
import asyncio
import base64
import hashlib
import io
import json
import os
import random
import tempfile
from compression import zstd
from pathlib import Path

from aiohttp import WSMsgType, web
from notices import PREFIX, inspect_images
from PIL import Image


def events(identity, step, tool_image=None):
    evs = [{"type": "response.created", "response": {"id": identity}}]
    if step == 1 and tool_image:
        item = {
            "type": "function_call",
            "call_id": "call_1",
            "name": "view_image",
            "arguments": json.dumps({"path": str(tool_image)}),
        }
    elif step > 0 and step <= 2:
        # No shell command. Simulate a safe tool loop with a deliberately absent tool.
        item = {
            "type": "function_call",
            "call_id": f"call_{step}",
            "name": "nonexistent_fixture_tool",
            "arguments": "{}",
        }
    else:
        item = {
            "type": "message",
            "role": "assistant",
            "id": "msg_" + identity,
            "content": [{"type": "output_text", "text": "fixture-complete"}],
        }
    if step:
        evs.append({"type": "response.output_item.done", "item": item})
    evs.append(
        {
            "type": "response.completed",
            "response": {
                "id": identity,
                "usage": {"input_tokens": 2000, "output_tokens": 4, "total_tokens": 2004},
            },
        }
    )
    return evs


def urls(data):
    for entry in data["input"]:
        parts = entry.get("content") if entry["type"] == "message" else entry.get("output")
        if isinstance(parts, list):
            for p in parts:
                if p["type"] == "input_image":
                    yield p["image_url"]


class Fixture:
    def __init__(self, protocol):
        self.protocol = protocol
        self.observations = []
        self.step = 0
        self.drop = False
        self.tool_image = None
        self.seq = 0
        self.body_size = None

    def receive(self, data, protocol):
        self.seq += 1
        images = list(urls(data))
        refs = [ref for _, ref in inspect_images(data["input"]) if ref]
        formats = []
        for url in images:
            with Image.open(
                io.BytesIO(base64.b64decode(url.split(",", 1)[1], validate=True))
            ) as img:
                img.load()
                formats.append(f"{img.format} {img.width}x{img.height}")
        obs = {
            "frame": self.seq,
            "transport": protocol,
            "mode": ("delta" if data.get("previous_response_id") else "full"),
            "bytes": len(json.dumps(data, separators=(",", ":")).encode()),
            "body_bytes": self.body_size,
            "formats": formats,
            "images": [len(u) for u in images],
            "image_hashes": [hashlib.sha256(u.encode()).hexdigest() for u in images],
            "notices": refs,
            "previous": data.get("previous_response_id"),
            "warm": data.get("generate") is False,
        }
        self.observations.append(obs)
        if obs["warm"]:
            return events(f"resp_{self.seq}", 0)
        if (
            self.protocol in ("drop", "fallback")
            and protocol == "ws"
            and self.step == 1
            and not self.drop
        ):
            self.drop = True
            obs["dropped"] = True
            return None
        self.step += 1
        return events(f"resp_{self.seq}", self.step, self.tool_image)

    async def handle(self, req):
        if req.method == "GET" and req.headers.get("Upgrade", "").lower() == "websocket":
            ws = web.WebSocketResponse(max_msg_size=64 << 20, compress=True)
            await ws.prepare(req)
            async for msg in ws:
                if msg.type not in [WSMsgType.TEXT, WSMsgType.BINARY]:
                    break
                self.body_size = len(msg.data.encode() if isinstance(msg.data, str) else msg.data)
                result = self.receive(json.loads(msg.data), "ws")
                if result is None:
                    await ws.close(
                        code=1009 if self.protocol == "fallback" else 1001,
                        message=b"controlled reconnect",
                    )
                    break
                for evt in result:
                    await ws.send_json(evt)
            return ws
        if req.method == "POST":
            raw = await req.read()
            if raw.startswith(b"\x28\xb5\x2f\xfd"):
                raw = zstd.decompress(raw)
            self.body_size = len(raw)
            result = self.receive(json.loads(raw), "http")
            if result is None:
                return web.Response(status=503)
            return web.Response(
                body="".join(
                    [
                        "event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n"
                        for event in result
                    ]
                ).encode(),
                content_type="text/event-stream",
            )
        return web.Response(status=404)


def generate(path, seed=30117):
    rng = random.Random(seed)
    size = 1280, 960
    img = Image.frombytes("RGB", size, rng.randbytes(3 * size[0] * size[1]))
    img.save(path, format="PNG")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def original_url(path):
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


async def cli(root, base, exe, mode, resume=False, budget=1536, code=False, legacy=False):
    env = {k: os.environ[k] for k in ["PATH", "LANG", "TMPDIR", "USER"] if k in os.environ}
    env.update(
        HOME=str(root),
        CODEX_HOME=str(root / "codex"),
        CODEX_HISTORY_IMAGE_KIB=str(budget),
        NO_PROXY="localhost,127.0.0.1,::1",
        no_proxy="localhost,127.0.0.1,::1",
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
        ALL_PROXY="http://127.0.0.1:1",
        TERM="dumb",
        RUST_LOG="warn",
    )
    if legacy:
        env["CODEX_IMAGE_MODE"] = "legacy"
    provider = (
        'model_providers.loop={name="local fixture",base_url="'
        + base
        + '",wire_api="responses",supports_websockets='
        + str(mode not in ("http", "tool")).lower()
        + ",requires_openai_auth=false,stream_max_retries=2,request_max_retries=0,stream_idle_timeout_ms=10000}"
    )
    cmd = [
        str(exe),
        "--no-daemon",
        "exec",
        "--json",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--ignore-user-config",
        "-c",
        provider,
        "-c",
        'model_provider="loop"',
        "-c",
        ('model="gpt-5.5"' if code else 'model="gpt-5.4"'),
        "-c",
        "features.enable_request_compression=false",
        "-c",
        "features.code_mode=" + str(code).lower(),
        "-c",
        "analytics.enabled=false",
        "-c",
        "check_for_update_on_startup=false",
    ]
    if resume:
        cmd += ["resume", "--last", "Continue the local fixture."]
    elif mode == "tool":
        cmd += ["Read the synthetic test fixture with view_image."]
    else:
        cmd += ["Run the local fixture.", "--image", str(root / "probe.png")]
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=root, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=45)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    if proc.returncode or b"fixture-complete" not in out:
        # Output here is solely from the isolated synthetic test.
        raise RuntimeError(
            f"fixture CLI exit {proc.returncode}: {err[-900:].decode(errors='replace')} {out[-600:].decode(errors='replace')}"
        )


async def one(exe, mode, patched, *, quiet=False, legacy=False):
    f = Fixture(mode)
    app = web.Application(client_max_size=64 << 20)
    app.router.add_route("*", "/v1/responses", f.handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    base = f"http://127.0.0.1:{port}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="codex-transport-") as td:
            root = Path(td).resolve()
            (root / "codex").mkdir()
            orig = generate(root / "probe.png")
            original = original_url(root / "probe.png")
            source_hash = hashlib.sha256(original.encode()).hexdigest()
            if mode == "tool":
                f.tool_image = root / "probe.png"
            await cli(root, base, exe, mode, legacy=legacy)
            assert f.step == 3
            cutoff = len(f.observations)
            await cli(root, base, exe, mode, resume=True, legacy=legacy)
            assert (
                f.step == 4
                and orig == hashlib.sha256((root / "probe.png").read_bytes()).hexdigest()
            )
            frames = [x for x in f.observations if x["images"]]
            assert frames and len(frames[0]["images"]) == 1 and len(original) > 1536 * 1024
            assert any(x["images"] for x in f.observations[cutoff:])
            fresh = frames[0]["images"][0]
            if mode == "http":
                assert len(frames) == 4
            if mode == "tool":
                assert not f.observations[0]["images"] and len(frames) == 3
            if mode in ("ws", "drop", "fallback"):
                assert any(
                    x["mode"] == "delta" and not x["images"] for x in f.observations[:cutoff]
                )
            if mode == "fallback":
                assert f.drop
                assert (
                    len(
                        [
                            o
                            for o in f.observations[:cutoff]
                            if o["transport"] == "http" and o["images"]
                        ]
                    )
                    == 2
                )
            if mode == "drop":
                assert f.drop and len(frames) >= 3
                dropped = next(x["frame"] for x in f.observations if x.get("dropped"))
                after = f.observations[dropped:cutoff]
                assert after[0]["mode"] == "full" and after[0]["images"]
                assert any(x["mode"] == "delta" and not x["images"] for x in after[1:])
            assert all(not o["notices"] for o in f.observations if not o["images"])
            if patched and not legacy:
                assert 0 < fresh < len(original) // 2
                assert frames[0]["formats"] == ["WEBP 1280x960"]
                assert len(frames[0]["notices"]) == 1
                for row in frames:
                    assert row["image_hashes"] == frames[0]["image_hashes"]
                    assert row["notices"] == frames[0]["notices"]
            else:
                assert not frames[0]["notices"] and frames[0]["image_hashes"] == [source_hash]
                for x in frames[1:]:
                    assert len(x["notices"]) == (1 if patched else 0)
                    if patched:
                        assert 0 < x["images"][0] < fresh // 3
                    else:
                        assert x["image_hashes"] == [source_hash]
            # Verify saved history still holds the original supplied to Codex.
            saved = set()
            for p in (root / "codex/sessions").rglob("*.jsonl"):
                with p.open("rb") as file:
                    for line in file:
                        event = json.loads(line)
                        if event["type"] == "response_item":
                            assert PREFIX.encode() not in line
                            for url in urls({"input": [event["payload"]]}):
                                saved.add(hashlib.sha256(url.encode()).hexdigest())
            # No historical preview was persisted, including in the resumed rollout.
            assert saved == {source_hash}
    finally:
        await runner.cleanup()
        if not quiet:
            print(
                mode,
                ("legacy" if legacy else "webp") if patched else "stock",
                [
                    (
                        o["transport"],
                        o["mode"],
                        o["warm"],
                        o["bytes"],
                        o["images"],
                        bool(o.get("dropped")),
                    )
                    for o in f.observations
                ],
                flush=True,
            )
    if not quiet:
        print(mode, "PASS", flush=True)
    return f.observations


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exe", type=Path)
    ap.add_argument("--stock", action="store_true")
    ap.add_argument(
        "--mode", choices=["http", "ws", "drop", "fallback", "tool", "all"], default="all"
    )
    opt = ap.parse_args()
    for mode in ["http", "ws", "drop", "fallback", "tool"] if opt.mode == "all" else [opt.mode]:
        await one(opt.exe.resolve(), mode, not opt.stock)
    if opt.mode == "all" and not opt.stock:
        await one(opt.exe.resolve(), "drop", True, legacy=True)


if __name__ == "__main__":
    asyncio.run(main())
