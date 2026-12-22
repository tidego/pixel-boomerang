"""Compare app-server processes directly. No GUI, account or remote model."""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from aiohttp import web
from transport import Fixture, events, generate, original_url


class DesktopFixture(Fixture):
    def receive(self, data, protocol):
        super().receive(data, protocol)
        # Finish each turn immediately, so the next request is a new user input.
        return events(f"resp_{self.seq}", 0 if self.observations[-1]["warm"] else 3)


async def conversation(proc, version, root, paths):
    async def receive(matches):
        while line := await proc.stdout.readline():
            msg = json.loads(line)
            if "error" in msg or msg.get("method") == "error":
                raise RuntimeError("Desktop probe received an app-server error")
            if matches(msg):
                return msg.get("result", msg.get("params"))
        raise RuntimeError("Desktop probe lost its local app-server")

    async def send(number, method, params):
        message = {"method": method, "params": params}
        if number is not None:
            message["id"] = number
        proc.stdin.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        await proc.stdin.drain()
        if number is not None:
            return await receive(lambda m: m.get("id") == number and "method" not in m)

    client = {"name": "codex_desktop", "title": "Codex Desktop", "version": version}
    await send(1, "initialize", {"clientInfo": client, "capabilities": {"experimentalApi": True}})
    await send(None, "initialized", {})
    thread = await send(
        2,
        "thread/start",
        dict(
            cwd=str(root),
            approvalPolicy="never",
            modelProvider="loop",
            model="gpt-5.4",
            sandbox="read-only",
            ephemeral=True,
        ),
    )
    attachments = [
        [{"type": "localImage", "path": str(paths[0])}],
        [{"type": "image", "url": original_url(paths[1])}],
        [],
    ]
    for number, extra in enumerate(attachments, start=3):
        parts = [{"type": "text", "text": f"Synthetic probe {number}"}, *extra]
        params = {"threadId": thread["thread"]["id"], "input": parts}
        turn = (await send(number, "turn/start", params))["turn"]
        result = await receive(
            lambda m, expected=turn["id"]: (
                m.get("method") == "turn/completed" and m["params"]["turn"]["id"] == expected
            )
        )
        assert result["turn"]["status"] == "completed"


async def send_images(exe, version, protocol, patched, root, port, paths):
    env = {k: os.environ[k] for k in ("LANG", "PATH", "USER") if k in os.environ}
    env.update(
        HOME=str(root),
        TMPDIR=str(root),
        CODEX_HOME=str(root / "codex"),
        CODEX_INTERNAL_ORIGINATOR_OVERRIDE="Codex Desktop",
        NO_PROXY="localhost,127.0.0.1,::1",
        no_proxy="localhost,127.0.0.1,::1",
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
        ALL_PROXY="http://127.0.0.1:1",
        TERM="dumb",
        RUST_LOG="warn",
    )
    if patched:
        env.update(CODEX_IMAGE_MODE="webp", CODEX_HISTORY_IMAGE_KIB="1536", CODEX_CLI_PATH=exe)
    provider = (
        'model_providers.loop={name="local fixture",base_url="http://127.0.0.1:'
        + str(port)
        + '/v1",wire_api="responses",supports_websockets='
        + str(protocol == "ws").lower()
        + ",requires_openai_auth=false,stream_max_retries=1,request_max_retries=0,stream_idle_timeout_ms=8000}"
    )
    args = [exe, "app-server", "--listen", "stdio://"]
    for setting in (
        provider,
        'model_provider="loop"',
        'model="gpt-5.4"',
        "features.code_mode_host=true",
        "analytics.enabled=false",
        "check_for_update_on_startup=false",
        "features.enable_request_compression=false",
    ):
        args.extend(["-c", setting])
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=root,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=24 << 20,
    )
    try:
        async with asyncio.timeout(40):
            await conversation(proc, version, root, paths)
    finally:
        if proc.returncode is None:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except TimeoutError:
                proc.kill()
                await proc.wait()


async def probe(exe, version, protocol, patched):
    with tempfile.TemporaryDirectory(prefix="boomerang-app-server-") as tmp:
        root = Path(tmp)
        (root / "codex").mkdir()
        paths = [root / "first.png", root / "second.png"]
        for i, path in enumerate(paths):
            generate(path, seed=30117 + i)
        fixture = DesktopFixture(protocol)
        app = web.Application(client_max_size=64 << 20)
        app.router.add_route("*", "/v1/responses", fixture.handle)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = runner.addresses[0][1]
            await send_images(exe, version, protocol, patched, root, port, paths)
        finally:
            await runner.cleanup()
        rows = [r for r in fixture.observations if not r["warm"]]
        assert all(r["transport"] == protocol for r in rows)
        assert [len(r["images"]) for r in rows] == ([1, 1, 0] if protocol == "ws" else [1, 2, 2])
        expected = "WEBP 1280x960" if patched else "PNG 1280x960"
        assert all(fmt == expected for row in rows for fmt in row["formats"])
        if protocol == "ws":
            assert rows[1]["mode"] == rows[2]["mode"] == "delta"
            assert rows[0]["image_hashes"] != rows[1]["image_hashes"]
        else:
            assert rows[0]["image_hashes"][0] == rows[1]["image_hashes"][0]
            assert rows[1]["image_hashes"] == rows[2]["image_hashes"]
            assert rows[1]["notices"] == rows[2]["notices"]
        print(protocol, "patched" if patched else "bundled", [r["images"] for r in rows])
        return rows


async def main(version, bundled, patched):
    for protocol in ("ws", "http"):
        before = await probe(bundled, version, protocol, False)
        after = await probe(patched, version, protocol, True)
        for old, new in zip(before[:2], after[:2], strict=True):
            assert new["images"][-1] < old["images"][-1]


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
