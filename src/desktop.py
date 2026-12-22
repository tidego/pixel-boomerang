"""Opt-in macOS launch. Leave ChatGPT.app and the login environment intact."""

import json
import mmap
import os
import platform
import plistlib
import subprocess
import tempfile
import time
from pathlib import Path

import runtime as rt
from upstream import Installation, npm_package

APP = Path("/Applications/ChatGPT.app")
CONTENTS = APP / "Contents"
APP_EXE = CONTENTS / "MacOS/ChatGPT"
RESOURCES = CONTENTS / "Resources"
BUNDLED = RESOURCES / "codex-cli/bin/codex"
SIGNER = (
    'anchor apple generic and identifier "com.openai.codex" '
    'and certificate leaf[subject.OU] = "2DC432GLL2"'
)


def app_version():
    if platform.system() != "Darwin" or platform.machine() != "arm64" or not APP.is_dir():
        raise ValueError("Expected /Applications/ChatGPT.app on an Apple Silicon Mac")
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", "-R=" + SIGNER, APP],
        check=True,
        timeout=30,
    )
    info = plistlib.loads((CONTENTS / "Info.plist").read_bytes())
    if info.get("CFBundleExecutable") != "ChatGPT" or not BUNDLED.is_file():
        raise ValueError("Unrecognized desktop layout or missing bundled Codex")
    # A marker is only a preflight hint. Check the actual child after launch.
    with (RESOURCES / "app.asar").open("rb") as fp:
        with mmap.mmap(fp.fileno(), 0, access=mmap.ACCESS_READ) as archive:
            if archive.find(b"CODEX_CLI_PATH") < 0:
                raise ValueError("Desktop runtime selection is unrecognized in this release")
    return info["CFBundleShortVersionString"]


def startup_version(exe, version, overrides):
    client = {"name": "codex_desktop", "title": "Codex Desktop", "version": version}
    with tempfile.TemporaryDirectory(prefix="boomerang-desktop-") as tmp:
        home = Path(tmp) / "codex"
        home.mkdir(mode=0o700)
        probe = subprocess.check_output(
            [
                exe,
                "app-server",
                "--print-startup-config",
                "--startup-client-info",
                json.dumps(client),
            ],
            env={
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "HOME": tmp,
                "TMPDIR": tmp,
                "CODEX_HOME": str(home),
                "CODEX_INTERNAL_ORIGINATOR_OVERRIDE": "Codex Desktop",
                **overrides,
            },
            stdin=subprocess.DEVNULL,
            cwd=tmp,
            timeout=20,
        )
    config = json.loads(probe)
    if not isinstance(config.get("configRequirements"), dict) or not config.get("appServerVersion"):
        raise ValueError("Unexpected app-server startup response")
    return config["appServerVersion"]


def desktop_package():
    private = rt.STATE / "desktop-npm/lib/node_modules/@openai/codex"
    if private.is_dir() and not os.environ.get("BOOMERANG_NPM_ROOT"):
        return private.resolve()
    return npm_package()


def check():
    version = app_version()
    npm = Installation.read(desktop_package())
    package = rt.RUNTIMES / npm.version
    rt.check_package(package, npm, deep=True)
    exe = package / "bin/codex"
    overrides = {
        "CODEX_CLI_PATH": str(exe),
        "CODEX_IMAGE_MODE": "webp",
        "CODEX_HISTORY_IMAGE_KIB": "1536",
    }
    original = startup_version(BUNDLED, version, {})
    patched = startup_version(exe, version, overrides)
    if patched != npm.version:
        raise ValueError("Unexpected patched app-server version")
    print(f"ChatGPT {version} | bundled Codex {original} | patched Codex {patched}")
    if original != patched:
        print(
            "Versions differ. Desktop features can break. Use the original app icon to revert after quitting."
        )
    print("Local server startup checks passed. Chat and Work uploads are unverified.", flush=True)
    return npm, version, exe, overrides


def process_state(exe):
    # Read executable names only. Ignore unrelated terminals running the same CLI.
    table = subprocess.check_output(
        ["/bin/ps", "-axww", "-o", "pid=,ppid=,comm="], text=True, errors="replace", timeout=5
    )
    rows = [s.split(None, 2) for s in table.splitlines()]
    processes = {row[0]: row[1:] for row in rows if len(row) == 3}
    roots = {pid for pid, (_, name) in processes.items() if name == str(APP_EXE)}
    for parent, name in processes.values():
        if name == str(exe) and parent in roots:
            return "patched"
    return "running" if roots else "stopped"


def verify(npm, version, exe):
    rt.BUILD.mkdir(exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="desktop-", dir=rt.BUILD) as tmp:
        work = Path(tmp)
        env = rt.build_environment(work)
        python = rt.test_interpreter(work, env, npm)
        rt.run_step(
            [python, "tests/desktop_probe.py", version, str(BUNDLED), str(exe)], env, 240, npm
        )
    print("Local app-server image tests passed. The desktop UI was not opened.")


def desktop(action):
    npm, version, exe, overrides = check()
    if action == "verify":
        verify(npm, version, exe)
        return 0
    state = process_state(exe)
    if action == "check":
        print("Desktop process:", state)
        return 0
    if action != "run":
        raise ValueError("Choose desktop check, verify, or run")
    if state == "patched":
        print("ChatGPT already has a patched Codex child process.")
        return 0
    if state == "running":
        raise ValueError(
            "Quit ChatGPT when your work is saved, then retry. No process was stopped."
        )
    if os.environ.get("CODEX_HISTORY_IMAGE_KIB") == "0":
        raise ValueError("Compression is disabled. Open ChatGPT normally.")
    args = ["/usr/bin/open"]
    for key, value in overrides.items():
        args.extend(["--env", f"{key}={value}"])
    subprocess.run([*args, "-a", APP], check=True, timeout=15)
    deadline = time.monotonic() + 20
    seen = False
    while time.monotonic() < deadline:
        # Startup-config probes can also spawn short-lived Codex processes.
        active = process_state(exe) == "patched"
        if active and seen:
            print(
                "ChatGPT started a patched Codex child. Image delivery is not verified by this check."
            )
            return 0
        seen = active
        time.sleep(1)
    raise RuntimeError("No patched child confirmed. Check again with ./boomerang desktop check.")
