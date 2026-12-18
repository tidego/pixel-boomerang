"""Resume an npm-created session using the staged CLI, without user accounts."""

import asyncio
import os
from pathlib import Path

from recall import one_recall

if __name__ == "__main__":
    official = Path(os.environ["BOOMERANG_OFFICIAL"])
    patched = Path(os.environ["BOOMERANG_CLI"])
    asyncio.run(one_recall(patched, "ws", started_by=official))
    print("PASS official to patched resume", os.environ["BOOMERANG_VERSION"])
