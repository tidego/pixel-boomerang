"""Test that an actual Codex CLI can request exactly one original from history.

After the initial turn, delete both test files and resume in a separate process.
One image came from a user attachment, the other from a normal view_image call.
Assertions run against the input seen by a loopback-only Responses server.
"""

import argparse
import asyncio
import hashlib
import json
import tempfile
from pathlib import Path

from aiohttp import web
from notices import PREFIX, inspect_images
from transport import Fixture, cli, events, generate, urls


def ask(identity, call_id, path, code=False):
    out = events(identity, 1, path)
    if code:
        script = "image(await tools.view_image(" + json.dumps({"path": str(path)}) + "));"
        out[1]["item"] = {
            "type": "custom_tool_call",
            "name": "exec",
            "call_id": call_id,
            "input": script,
        }
    else:
        out[1]["item"]["call_id"] = call_id
    return out


def digest(url):
    return hashlib.sha256(url.encode()).digest()


class Recall(Fixture):
    def __init__(self, protocol, invalid_ref=None, code=False):
        super().__init__(protocol)
        self.invalid_ref = invalid_ref or "codex-history://" + "0" * 20
        self.code = code
        self.hashes = []
        self.refs = []
        self.first_ref = None
        self.schema = False
        self.failure = None

    def receive(self, data, protocol):
        try:
            return self.transition(data, protocol)
        except Exception as exc:  # noqa: BLE001 - surface the failure to the test after the CLI exits
            self.failure = exc
            return events("failed_fixture", 3)

    def transition(self, data, protocol):
        self.seq += 1
        identity = f"r_{self.seq}"
        if data.get("generate") is False:
            return events(identity, 0)
        rows = inspect_images(data["input"])
        self.step += 1
        tools = data.get("tools") or []
        if self.code:
            self.schema |= any(t.get("name") == "exec" for t in tools)
        else:
            self.schema |= any(
                t.get("name") == "view_image" and "codex-history://" in json.dumps(t) for t in tools
            )
        fresh = [digest(url) for url, ref in rows if not ref]
        previews = [ref for url, ref in rows if ref]
        self.observations.append((protocol, self.step, len(previews), len(fresh)))
        if self.step == 1:
            assert len(fresh) == 1 and not previews
            self.hashes += fresh
            return ask(identity, "call_fixture_local", self.tool_image, self.code)
        if self.step == 2:
            assert len(fresh) == 1 and fresh[0] != self.hashes[0]
            self.hashes += fresh
            assert len(previews) == (1 if protocol == "http" else 0)
            self.first_ref = previews[0] if previews else None
            return events(identity, 3)
        if self.step == 3:
            assert len(previews) == 2 and len(set(previews)) == 2 and not fresh
            assert all(len(url) < 220 * 1024 for url, ref in rows)
            self.refs = previews
            if self.first_ref:
                assert self.first_ref == previews[0], "reference changed when the chat was resumed"
            assert self.invalid_ref not in previews
            return ask(identity, "call_history_tool", self.refs[1], self.code)
        if self.step == 4:
            assert fresh == [self.hashes[1]], "requested tool image did not match original"
            assert previews == (self.refs if protocol == "http" else [])
            return ask(identity, "call_history_user", self.refs[0], self.code)
        if self.step == 5:
            assert fresh == [self.hashes[0]], "requested user image did not match original"
            assert previews == (self.refs + [self.refs[1]] if protocol == "http" else [])
            return ask(identity, "call_missing", self.invalid_ref, self.code)
        if self.step == 6:
            assert not fresh, "invalid reference yielded an image"
            result = next(
                x["output"]
                for x in data["input"]
                if x["type"] in ("function_call_output", "custom_tool_call_output")
                and x.get("call_id") == "call_missing"
            )
            assert "unavailable in the current chat" in str(result)
            assert "unable to locate image" not in str(result)
            return events(identity, 3)
        raise AssertionError("extra model request")


async def one_recall(exe, protocol, invalid_ref=None, code=False, *, started_by=None):
    f = Recall(protocol, invalid_ref, code)
    app = web.Application(client_max_size=64 << 20)
    app.router.add_route("*", "/v1/responses", f.handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    base = f"http://127.0.0.1:{runner.addresses[0][1]}/v1"
    try:
        with tempfile.TemporaryDirectory(prefix="codex-recall-") as td:
            root = Path(td).resolve()
            (root / "codex").mkdir()
            user = root / "probe.png"
            f.tool_image = root / "other.png"
            generate(user)
            generate(f.tool_image, 7761)
            await cli(root, base, started_by or exe, protocol, code=code)
            if f.failure:
                raise f.failure
            assert f.step == 2 and len(f.hashes) == 2
            if not started_by:
                assert f.schema
            f.schema = False
            user.unlink()
            f.tool_image.unlink()
            await cli(root, base, exe, protocol, resume=True, code=code)
            if f.failure:
                raise f.failure
            assert f.step == 6 and f.schema
            assert not user.exists() and not f.tool_image.exists()
            saved = set()
            for p in (root / "codex/sessions").rglob("*.jsonl"):
                with p.open("rb") as fixture:
                    for line in fixture:
                        event = json.loads(line)
                        if event["type"] != "response_item":
                            continue
                        assert PREFIX.encode() not in line
                        saved.update(digest(url) for url in urls({"input": [event["payload"]]}))
            assert saved == set(f.hashes)
            print(
                "PASS",
                protocol,
                "code mode" if code else "direct",
                "resumed without files, both originals matched independently, invalid lookup rejected, no preview in history",
                flush=True,
            )
            return f.refs[0]
    finally:
        print("frames (transport, step, previews, fresh)", f.observations, flush=True)
        await runner.cleanup()


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    args = parser.parse_args()
    exe = args.exe.resolve()
    old = await one_recall(exe, "http")
    # Same synthetic images in another conversation, with a real reference
    # from the first. It must fail even though the bytes also exist here.
    new = await one_recall(exe, "ws", old)
    assert old != new
    print("PASS references are scoped to the current conversation")
    await one_recall(exe, "http", old, code=True)


if __name__ == "__main__":
    asyncio.run(main())
