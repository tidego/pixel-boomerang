"""Plan against the official archive and apply only unambiguous, exact patch hunks."""

import hashlib
import json
import re
import sys
import tarfile
import tomllib
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
BASE = json.loads((SOURCE / "release.json").read_text())
EXTRA = {
    "core/src/client/replay_images.rs": SOURCE / "replay_images.rs",
    "core/src/client/stable_webp.rs": SOURCE / "stable_webp.rs",
    "core/src/bin/media-audit.rs": SOURCE.parent / "tests/media-audit.rs",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def patched(rel, original):
    """Allow unrelated line shifts. Never guess a new location or drop context."""
    patch = (SOURCE / (Path(rel).stem + ".patch")).read_bytes()
    header = f"--- a/{rel}\n+++ b/{rel}\n".encode()
    if not patch.startswith(header):
        raise ValueError(f"Wrong patch header for {rel}")
    parts = re.split(rb"^@@ -\d+,(\d+) \+\d+,(\d+) @@\n", patch[len(header) :], flags=re.MULTILINE)
    if parts[0] or len(parts) < 4:
        raise ValueError(f"Unsupported patch syntax for {rel}")
    result = bytearray(
        b"// Modified by Pixel Boomerang. See the corresponding source patch and NOTICE.\n"
    )
    cursor = 0
    for at in range(1, len(parts), 3):
        old_count, new_count, body = parts[at : at + 3]
        lines = body.splitlines(keepends=True)
        if any(x[:1] not in (b" ", b"-", b"+") for x in lines):
            raise ValueError(f"Bad patch line for {rel}")
        before = b"".join(x[1:] for x in lines if x[:1] != b"+")
        after = b"".join(x[1:] for x in lines if x[:1] != b"-")
        if before.count(b"\n") != int(old_count) or after.count(b"\n") != int(new_count):
            raise ValueError(f"Invalid hunk lengths for {rel}")
        pos = original.find(before)
        if (
            not before
            or pos < cursor
            or original.find(before, pos + 1) >= 0
            or (pos and original[pos - 1 : pos] != b"\n")
        ):
            raise ValueError(f"Patch context changed or ambiguous in {rel} (hunk {at // 3 + 1})")
        result.extend(original[cursor:pos])
        result.extend(after)
        cursor = pos + len(before)
    result.extend(original[cursor:])
    return bytes(result)


def plan(archive, version, commit):
    """Compute the per-release lock after the registry and Git tag agree."""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(
        r"[a-f0-9]{40}", commit
    ):
        raise ValueError("Bad release identifier")
    prefix = f"codex-rust-v{version}"
    files = {}
    with tarfile.open(archive, "r:gz") as tar:
        if tar.pax_headers.get("comment") != commit:
            raise ValueError("Wrong upstream commit")
        names = set()
        total = 0
        for member in tar:
            path = Path(member.name)
            total += member.size
            if (
                not path.parts
                or path.parts[0] != prefix
                or ".." in path.parts
                or member.name in names
                or total > 800 * 1024 * 1024
                or not (member.isfile() or member.isdir() or member.issym())
            ):
                raise ValueError("Unexpected source archive layout or size")
            names.add(member.name)
            if path.parts[:2] != (prefix, "codex-rs"):
                continue
            rel = "/".join(path.parts[2:])
            if rel in EXTRA:
                raise ValueError(f"Unexpected upstream file at {rel}")
            if rel in BASE["patches"] or rel in ("Cargo.lock", "Cargo.toml", "rust-toolchain.toml"):
                if not member.isfile() or member.size > 10 * 1024 * 1024:
                    raise ValueError(f"Unexpected file at {rel}")
                files[rel] = tar.extractfile(member).read()
    manifest = tomllib.loads(files["Cargo.toml"].decode())
    if manifest["workspace"]["package"]["version"] != version:
        raise ValueError("Workspace version differs from npm")
    rust = tomllib.loads(files["rust-toolchain.toml"].decode())["toolchain"]["channel"]
    v8 = manifest["patch"]["crates-io"]["v8"]
    if not re.fullmatch(r"1\.[0-9]+\.[0-9]+", rust):
        raise ValueError("Unpinned Rust toolchain")
    if v8["git"] != "https://github.com/openai-oss-forks/rusty_v8.git" or not re.fullmatch(
        r"[0-9a-f]{40}", v8["rev"]
    ):
        raise ValueError("Unexpected V8 source")
    lock = files["Cargo.lock"]
    deps = tomllib.loads(lock.decode())["package"]
    if any(p["version"] == "0.0.0" and "source" in p for p in deps):
        raise ValueError("Refusing to renumber an external dependency")
    if not any(p.get("source") == f"git+{v8['git']}?rev={v8['rev']}#{v8['rev']}" for p in deps):
        raise ValueError("V8 lock mismatch")
    resolved = lock.replace(b'\nversion = "0.0.0"\n', f'\nversion = "{version}"\n'.encode())
    with archive.open("rb") as fp:
        digest = hashlib.file_digest(fp, "sha256").hexdigest()
    release = {
        "version": version,
        "commit": commit,
        "source_sha256": digest,
        "lock_archive": sha(lock),
        "lock_resolved": sha(resolved),
        "rust": rust,
        "v8_rev": v8["rev"],
        "patches": {
            rel: [sha(files[rel]), sha(patched(rel, files[rel]))] for rel in BASE["patches"]
        },
    }
    if version == BASE["version"] and release != BASE:
        raise ValueError("Source does not match the pinned version")
    return release


def apply(root, release):
    if (
        tomllib.loads((root / "Cargo.toml").read_text())["workspace"]["package"]["version"]
        != release["version"]
    ):
        raise ValueError("Unsupported source version")
    if release["patches"].keys() != BASE["patches"].keys():
        raise ValueError("Unexpected patch set")
    work = {}
    for rel, (before, after) in release["patches"].items():
        path = root / rel
        data = path.read_bytes()
        if sha(data) == after:
            continue
        if sha(data) != before:
            raise ValueError(f"Unrecognized source at {rel}")
        output = patched(rel, data)
        if sha(output) != after:
            raise ValueError(f"Patched file checksum mismatch for {rel}")
        work[path] = output
    for rel, src in EXTRA.items():
        path = root / rel
        if not path.exists() or path.read_bytes() != src.read_bytes():
            work[path] = src.read_bytes()
    for path, content in work.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


if __name__ == "__main__":
    apply(
        Path(sys.argv[1]).resolve(),
        json.loads(Path(sys.argv[2]).read_text()) if len(sys.argv) > 2 else BASE,
    )
