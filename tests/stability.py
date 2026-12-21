"""Restart the same conversation repeatedly, then resume it with the official CLI."""

import asyncio
import hashlib
import json
import os
import tempfile
from pathlib import Path

from aiohttp import web
from notices import PREFIX
from transport import Fixture, cli, generate, original_url, urls


async def resume_chain(patched, official, rounds=10):
    server = Fixture("ws")
    app = web.Application(client_max_size=64 << 20)
    app.router.add_route("*", "/v1/responses", server.handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    base = f"http://127.0.0.1:{runner.addresses[0][1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="boomerang-resumes-") as tmp:
            root = Path(tmp).resolve()
            (root / "codex").mkdir()
            image = root / "probe.png"
            generate(image)
            original = hashlib.sha256(original_url(image).encode()).hexdigest()
            await cli(root, base, patched, "ws")
            assert server.step == 3
            first = next(row for row in server.observations if row["images"])
            assert len(first["images"]) == len(first["notices"]) == 1
            assert first["image_hashes"] != [original]
            image.unlink()
            refs, previews = set(), set()
            for i in range(rounds):
                mode = "http" if i % 2 == 0 else "ws"
                cutoff = len(server.observations)
                await cli(root, base, patched, mode, resume=True)
                assert server.step == i + 4
                seen = [r for r in server.observations[cutoff:] if r["images"]]
                assert seen
                for row in seen:
                    assert row["transport"] == mode
                    assert len(row["notices"]) == len(row["images"]) == 1
                    assert row["image_hashes"] == first["image_hashes"]
                    assert row["notices"] == first["notices"]
                    refs.update(row["notices"])
                    previews.update(row["image_hashes"])
            assert len(refs) == len(previews) == 1
            # Switching back to npm should deliver the exact original, even after
            # several independent restarts with no access to the source file.
            cutoff = len(server.observations)
            await cli(root, base, official, "http", resume=True)
            rollback = [r for r in server.observations[cutoff:] if r["images"]]
            assert rollback and not image.exists()
            assert all(r["image_hashes"] == [original] and not r["notices"] for r in rollback)
            saved = set()
            for path in (root / "codex/sessions").rglob("*.jsonl"):
                with path.open("rb") as stream:
                    for line in stream:
                        entry = json.loads(line)
                        if entry["type"] != "response_item":
                            continue
                        assert PREFIX.encode() not in line
                        saved.update(
                            hashlib.sha256(v.encode()).hexdigest()
                            for v in urls({"input": [entry["payload"]]})
                        )
            assert saved == {original}
            return {
                "restarts": rounds,
                "unique_previews": len(previews),
                "unique_references": len(refs),
                "same_as_first_send": True,
                "npm_rollback_original_matched": True,
                "source_file_deleted": True,
            }
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    print(
        "PASS",
        asyncio.run(
            resume_chain(Path(os.environ["BOOMERANG_CLI"]), Path(os.environ["BOOMERANG_OFFICIAL"]))
        ),
    )
