"""Explicit launcher and optional on-demand rebuilds for Pixel Boomerang."""

import contextlib
import datetime as dt
import fcntl
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import runtime as rt
from upstream import ROOT, Installation, npm_package, source, tool_environment

HELP = """Pixel Boomerang — smaller history images for the Codex CLI

  ./boomerang build                 Build and test the installed npm version
  ./boomerang run [CODEX_ARGS...]   Use a matching build or fall back to npm
  ./boomerang status                Check the runtime and show update status
  ./boomerang auto on|off           Opt in or out of upgrade-triggered builds
  ./boomerang verify                Re-run local integration tests
  ./boomerang benchmark [RUNS]      Compare official and patched reconnects (1–30)
  ./boomerang holdout               Test 96 generated images (Menlo and Tesseract)
  ./boomerang desktop check         Check ChatGPT for Mac and both local servers
  ./boomerang desktop verify        Compare desktop app servers using synthetic images
  ./boomerang desktop run           Try the patched local Codex for one app launch

Plain codex remains unchanged. CODEX_HISTORY_IMAGE_KIB=0 selects npm.
CODEX_IMAGE_MODE=webp (default) encodes on first send. Use legacy for the history budget.
"""
INPUT_ERRORS = (OSError, KeyError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError)


def auto_enabled():
    return (
        rt.AUTO.is_file()
        and os.environ.get("CODEX_MEDIA_AUTO_PATCH") != "0"
        and os.environ.get("CODEX_HISTORY_IMAGE_KIB") != "0"
    )


def budget():
    value = os.environ.get("CODEX_HISTORY_IMAGE_KIB") or "1536"
    if value == "0":
        return value
    if not value.isascii() or not value.isdecimal() or not 128 <= int(value) <= 32768:
        raise ValueError("CODEX_HISTORY_IMAGE_KIB must be 0 or an integer from 128 to 32768")
    return value


def image_mode():
    mode = os.environ.get("CODEX_IMAGE_MODE", "webp")
    if mode not in ("webp", "legacy"):
        raise ValueError("CODEX_IMAGE_MODE must be webp or legacy")
    return mode


def record(version, phase, detail=""):
    now = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    rt.write_json(
        rt.STATE / "last-build.json",
        {"time": now, "version": version, "phase": phase, "detail": detail},
    )
    print(now, version, phase, detail, flush=True)


def last_build():
    try:
        result = json.loads((rt.STATE / "last-build.json").read_text())
        return result if isinstance(result, dict) else {}
    except OSError, ValueError:
        return {}


def cooling_down(version):
    info = last_build()
    try:
        age = time.time() - dt.datetime.fromisoformat(info["time"]).timestamp()
        return info["version"] == version and info["phase"] == "failed" and 0 <= age < 6 * 3600
    except KeyError, TypeError, ValueError:
        return False


@contextlib.contextmanager
def locked():
    rt.STATE.mkdir(exist_ok=True, mode=0o700)
    with (rt.STATE / "build.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another build is in progress") from None
        yield


def request_build(package):
    """Called only by the opt-in launcher or after its successful npm update."""
    if not auto_enabled():
        return
    try:
        npm = Installation.read(package)
        if cooling_down(npm.version) or (rt.RUNTIMES / npm.version).exists():
            return
        env = tool_environment(Path.home())
        env["BOOMERANG_NPM_ROOT"] = str(package.parent.parent)
        with (rt.STATE / "build.log").open("ab") as log:
            subprocess.Popen(
                [sys.executable, "-I", "-u", str(ROOT / "boomerang"), "_worker"],
                cwd=ROOT,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
    except INPUT_ERRORS as exc:
        if sys.stderr.isatty():
            print(f"Pixel Boomerang skipped the rebuild ({exc})", file=sys.stderr)


def choose(package, kib):
    """Return a command and environment without changing the caller's cwd or arguments."""
    env = os.environ.copy()
    stock = package / "bin/codex.js"
    if kib == "0":
        return stock, env
    mode = image_mode()
    try:
        npm = Installation.read(package)
        runtime = rt.RUNTIMES / npm.version
        rt.check_package(runtime, npm)
    except INPUT_ERRORS as exc:
        if sys.stderr.isatty():
            print(f"Using the official npm CLI ({exc}). See ./boomerang status.", file=sys.stderr)
        request_build(package)
        return stock, env
    for other in ("BUN", "PNPM", "VITE_PLUS"):
        env.pop("CODEX_MANAGED_BY_" + other, None)
    env.update(
        CODEX_HISTORY_IMAGE_KIB=kib,
        CODEX_IMAGE_MODE=mode,
        CODEX_MANAGED_BY_NPM="1",
        CODEX_MANAGED_PACKAGE_ROOT=str(package),
        BOOMERANG_NPM_ROOT=str(package.parent.parent),
    )
    return runtime / "bin/codex", env


def run(args):
    command, env = choose(npm_package(), budget())
    if args[:1] == ["--"]:
        args = args[1:]
    if "--no-daemon" not in args:
        args = ["--no-daemon", *args]
    os.execve(command, [str(command), *args], env)


def build(automatic=False):
    if automatic and not auto_enabled():
        return 0
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError("The current build supports macOS on Apple Silicon")
    if os.geteuid() == 0:
        raise ValueError("Build as a normal user without sudo")
    with locked():
        npm = Installation.read(npm_package())
        version = npm.version
        target = rt.RUNTIMES / version
        if target.exists() or target.is_symlink():
            rt.check_package(target, npm, deep=True)
            print(f"Already verified for {version}")
            return 0
        if automatic and cooling_down(version):
            return 0
        try:
            if shutil.disk_usage(ROOT).free < 9 * rt.GIB:
                raise RuntimeError("A clean build needs at least 9 GiB free")
            for tool in ("uv", "cmake"):
                if not shutil.which(tool):
                    raise ValueError(f"Install {tool} before building")
            rt.BUILD.mkdir(exist_ok=True, mode=0o700)
            with tempfile.TemporaryDirectory(prefix="build-", dir=rt.BUILD) as tmp:
                work = Path(tmp)
                env = rt.build_environment(work)
                record(version, "checking source")
                release = source(work, version, env)
                rt.ensure_current(npm, automatic)
                record(version, "compiling")
                rt.run_step(
                    ["/bin/bash", str(ROOT / "bin/build.sh")], env, 3 * 3600, npm, automatic
                )
                record(version, "testing")
                rt.publish_local(work, npm, release, automatic)
            record(version, "ready")
        except Exception as exc:
            record(version, "failed", str(exc)[:500])
            raise
    return 0


def status():
    print("Automatic builds:", "on" if auto_enabled() else "off")
    info = last_build()
    if info:
        print(
            "Last build:",
            info.get("time"),
            info.get("version"),
            info.get("phase"),
            info.get("detail", ""),
        )
    package = npm_package()
    kib = budget()
    if kib == "0":
        print("Using the official npm CLI (compression disabled)")
        return 0
    mode = image_mode()
    npm = None
    try:
        npm = Installation.read(package)
        print("npm version:", npm.version)
        data = rt.check_package(rt.RUNTIMES / npm.version, npm, deep=True)
    except INPUT_ERRORS as exc:
        print(f"Using the official npm CLI ({exc})")
        if npm is not None and (rt.RUNTIMES / npm.version).exists():
            print(f"Inspect and move runtime/{npm.version} aside before running ./boomerang build.")
        else:
            print("Run ./boomerang build to prepare a matching runtime.")
        return 1
    print("Ready for ./boomerang run (checksums match)")
    print("Source commit:", data["release"]["commit"])
    if mode == "legacy":
        print("Image mode: legacy, history budget", kib, "KiB")
    else:
        print("Image mode: stable WebP from first send (lossless or quality 85, no resizing)")
    return 0


def test(runs, *, holdout=False):
    npm = Installation.read(npm_package())
    package = rt.RUNTIMES / npm.version
    rt.check_package(package, npm, deep=True)
    rt.BUILD.mkdir(exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="test-", dir=rt.BUILD) as tmp:
        work = Path(tmp)
        rt.verify(
            work, package, npm, rt.build_environment(work), benchmark_runs=runs, holdout=holdout
        )
    return 0


def main(args):
    try:
        if args[:1] == ["run"]:
            run(args[1:])
        os.umask(0o077)
        if not args or args in (["-h"], ["--help"], ["help"]):
            print(HELP)
            return 0
        if args == ["status"]:
            return status()
        if args in (["desktop", "check"], ["desktop", "verify"], ["desktop", "run"]):
            from desktop import desktop

            return desktop(args[1])
        if args == ["build"]:
            return build()
        if args == ["verify"]:
            return test(0)
        if args == ["holdout"]:
            return test(0, holdout=True)
        if args[:1] == ["benchmark"] and len(args) <= 2:
            runs = int(args[1]) if len(args) == 2 else 3
            if not 1 <= runs <= 30:
                raise ValueError("Choose a run count between 1 and 30")
            return test(runs)
        if args in (["auto", "on"], ["auto", "off"]):
            if args[1] == "on":
                rt.STATE.mkdir(exist_ok=True, mode=0o700)
                rt.AUTO.touch(mode=0o600)
            else:
                rt.AUTO.unlink(missing_ok=True)
            print("Automatic builds:", args[1])
            return 0
        if args == ["_updated"]:
            if auto_enabled():
                request_build(npm_package())
            return 0
        if args == ["_worker"]:
            return build(automatic=True)
        print(HELP, file=sys.stderr)
        return 2
    except INPUT_ERRORS as exc:
        print(f"Pixel Boomerang: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped. The npm installation is unchanged.", file=sys.stderr)
        return 130
