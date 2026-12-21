"""Exercise the same Rust history module in a local-only test process."""

import json
import os
import subprocess
from pathlib import Path


def operation(items, budget=1536, *, lookup=None, thread="audit-thread", mode=None):
    exe = Path(os.environ["BOOMERANG_AUDIT"])
    env = {"CODEX_HISTORY_IMAGE_KIB": str(budget)}
    if mode is not None:
        env["CODEX_IMAGE_MODE"] = mode
    if lookup is not None:
        env.update(AUDIT_ORIGINAL_REF=lookup, AUDIT_THREAD=thread)
    data = json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode()
    proc = subprocess.run(
        [str(exe), "--local-pipe"],
        env=env,
        input=data,
        capture_output=True,
        timeout=90,
        check=False,
    )
    if proc.returncode:
        raise RuntimeError(f"Native adapter exited with {proc.returncode}")
    return json.loads(proc.stdout), proc.stderr.decode().strip()
