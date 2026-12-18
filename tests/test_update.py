"""Run the actual CLI update path with an inert npm command and a fake checkout."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from runtime import clone


def check():
    with tempfile.TemporaryDirectory(prefix="boomerang-update-") as temp:
        home = Path(temp).resolve()
        root = home / "a directory with spaces"
        exe = root / "runtime" / os.environ["BOOMERANG_VERSION"] / "bin/codex"
        exe.parent.mkdir(parents=True)
        clone(Path(os.environ["BOOMERANG_CLI"]), exe)
        hook = root / "boomerang"
        hook.write_text(
            '#!/bin/sh\n[ "$1" = _updated ] || exit 41\nprintf ok > "$HOME/requested"\n'
        )
        hook.chmod(0o700)
        enabled = root / ".state/auto"
        enabled.parent.mkdir()
        fake = home / "stub/npm"
        fake.parent.mkdir()
        fake.write_text("""#!/bin/sh
[ "$PWD" = / ] || exit 38
printf '%s\\n' "$@" > "$HOME/npm.args"
exit "$RETURN_CODE"
""")
        fake.chmod(0o700)
        # The only command on PATH is the stub. Never invoke a package manager.
        env = {
            "HOME": str(home),
            "CODEX_HOME": str(home / ".codex"),
            "CODEX_MANAGED_BY_NPM": "1",
            "PATH": str(fake.parent),
            "LANG": "en_US.UTF-8",
            "TERM": "dumb",
        }
        for status, opt_in, auto, kib, expected in [
            (0, False, "1", "1536", False),
            (1, True, "1", "1536", False),
            (0, True, "0", "1536", False),
            (0, True, "1", "0", False),
            (0, True, "1", "1536", True),
        ]:
            (home / "requested").unlink(missing_ok=True)
            (home / "npm.args").unlink(missing_ok=True)
            if opt_in:
                enabled.touch()
            else:
                enabled.unlink(missing_ok=True)
            env.update(
                RETURN_CODE=str(status), CODEX_MEDIA_AUTO_PATCH=auto, CODEX_HISTORY_IMAGE_KIB=kib
            )
            result = subprocess.run(
                [str(exe), "--no-daemon", "update"],
                env=env,
                cwd=home,
                timeout=30,
                capture_output=True,
                check=False,
                text=True,
            )
            assert (result.returncode == 0) == (status == 0), result
            assert (home / "npm.args").read_text().splitlines() == [
                "install",
                "-g",
                "@openai/codex",
            ]
            assert (home / "requested").exists() == expected, result
    print("PASS only successful, opted-in npm updates request a rebuild")


if __name__ == "__main__":
    check()
