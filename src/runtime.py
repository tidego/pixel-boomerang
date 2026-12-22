"""Stage and verify a self-contained local runtime. Nothing here modifies npm."""

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from apply import BASE, EXTRA
from upstream import ROOT, Installation, tool_environment

GIB = 1024**3
RUNTIMES = ROOT / "runtime"
STATE = ROOT / ".state"
BUILD = ROOT / ".build"
AUTO = STATE / "auto"
EXES = ("bin/codex", "bin/codex-code-mode-host", "codex-path/rg", "tools/media-audit")
ENCODER = "stable-webp-1"


def write_json(path, obj):
    path.parent.mkdir(exist_ok=True, mode=0o700, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as fp:
        json.dump(obj, fp, indent=2, sort_keys=True)
        fp.write("\n")
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(fp.name, path)


def digest(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def fingerprint(path):
    if path.is_symlink() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError("Missing or unexpected executable: " + path.name)
    st = path.stat()
    return [st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def resources(root):
    """Hash the npm resources and require real files in both copies."""
    path = root / "codex-resources"
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Missing npm resources")
    result = {}
    for entry in path.rglob("*"):
        if entry.is_symlink():
            raise ValueError("Unexpected symlink in the npm resources")
        if entry.is_file():
            result[str(entry.relative_to(path))] = digest(entry)
    return result


def check_package(package, npm, deep=False):
    """Fast file identity checks at launch. Recompute hashes for status and publication."""
    if package.is_symlink() or not package.is_dir():
        raise ValueError("No matching runtime")
    receipt = json.loads((package / "verified.json").read_bytes())
    if receipt.get("encoder") != ENCODER:
        raise ValueError("The local runtime predates the current image encoder")
    if (
        receipt["release"]["version"] != npm.version
        or (npm.version == BASE["version"] and receipt["release"] != BASE)
        or (package / "codex-package.json").read_bytes() != npm.manifest.read_bytes()
    ):
        raise ValueError("The npm and local package manifests differ")
    for rel in EXES:
        path = package / rel
        expected = receipt["files"][rel]
        current = fingerprint(path)
        identity = expected["identity"]
        if not isinstance(identity, list) or len(identity) != 4 or current[:3] != identity[:3]:
            raise ValueError("Executable changed since verification: " + rel)
        if current != identity:
            # macOS file metadata can change ctime without changing the bytes.
            # Never refresh the stored fingerprint or trust a new digest.
            st = path.stat()
            if st.st_uid != os.getuid() or st.st_nlink != 1 or st.st_mode & 0o6022:
                raise ValueError("Unexpected executable permissions or links: " + rel)
        if deep or current != identity:
            if digest(path) != expected["sha256"] or fingerprint(path) != current:
                raise ValueError("Checksum mismatch or change during verification: " + rel)
    if deep:
        if resources(package) != resources(npm.vendor):
            raise ValueError("The npm and local resources differ")
        for rel in ("bin/codex-code-mode-host", "codex-path/rg"):
            if digest(npm.vendor / rel) != receipt["files"][rel]["sha256"]:
                raise ValueError("The npm helper changed: " + rel)
    return receipt


def clone(src, dest):
    """Prefer copy-on-write on APFS, but never link a runtime to the npm install."""
    result = subprocess.run(
        ["/bin/cp", "-c", str(src), str(dest)], capture_output=True, check=False
    )
    if result.returncode:
        shutil.copy2(src, dest)
    return str(dest)


def check_version(exe, version, env):
    output = subprocess.check_output(
        [str(exe), "--version"], env=env, text=True, cwd=ROOT, timeout=30
    ).strip()
    if output != "codex-cli " + version:
        raise ValueError("Unexpected version for " + str(exe))


def check_sources(work, release):
    source = work / "upstream/codex-rs"
    if digest(source / "Cargo.lock") != release["lock_resolved"]:
        raise ValueError("The dependency lock changed during compilation")
    for rel, (_, expected) in release["patches"].items():
        if digest(source / rel) != expected:
            raise ValueError("A patched source changed during compilation: " + rel)
    for rel, local in EXTRA.items():
        if digest(source / rel) != digest(local):
            raise ValueError("A local source changed during compilation: " + rel)


def stage(work, npm, env, release):
    check_sources(work, release)
    out = work / "upstream/codex-rs/target/release"
    package = work / "candidate"
    (package / "bin").mkdir(parents=True)
    (package / "tools").mkdir()
    clone(out / "codex", package / "bin/codex")
    clone(out / "media-audit", package / "tools/media-audit")
    for rel in ("bin/codex-code-mode-host", "codex-package.json", "codex-path", "codex-resources"):
        src = npm.vendor / rel
        if src.is_symlink() or (src.is_dir() and any(p.is_symlink() for p in src.rglob("*"))):
            raise ValueError("Unexpected symlink in the npm package: " + rel)
        if src.is_dir():
            shutil.copytree(src, package / rel, copy_function=clone)
        else:
            clone(src, package / rel)
    for rel in ("bin/codex", "bin/codex-code-mode-host", "tools/media-audit"):
        subprocess.run(["/usr/bin/codesign", "--verify", str(package / rel)], check=True)
    if digest(out / "codex") != digest(package / "bin/codex") or digest(
        out / "media-audit"
    ) != digest(package / "tools/media-audit"):
        raise ValueError("The staged binaries differ from the build")
    check_version(package / "bin/codex", npm.version, env)
    check_version(npm.official, npm.version, env)
    return package


def ensure_current(npm, automatic=False):
    if automatic and not AUTO.is_file():
        raise RuntimeError("Automatic builds were disabled")
    if Installation.read(npm.package) != npm:
        raise RuntimeError("The installed npm version changed while building")


def run_step(cmd, env, limit, npm, automatic=False):
    """Stop a long build if npm moved on, disk space is low or the user opted out."""
    proc = subprocess.Popen(
        cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, start_new_session=True
    )
    try:
        deadline = time.monotonic() + limit
        while True:
            try:
                code = proc.wait(timeout=10)
                if code != 0:
                    raise subprocess.CalledProcessError(code, cmd)
                return
            except subprocess.TimeoutExpired:
                if time.monotonic() > deadline:
                    raise TimeoutError("Timed out waiting for " + str(cmd[0])) from None
                if shutil.disk_usage(ROOT).free < 2 * GIB:
                    raise RuntimeError("Stopped to keep 2 GiB free") from None
                ensure_current(npm, automatic)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()


def build_environment(work):
    home = work / "build-home"
    home.mkdir(exist_ok=True, mode=0o700)
    env = tool_environment(home)
    env.update(CODEX_MEDIA_BUILD_DIR=str(work), UV_CACHE_DIR=str(work / "uv-cache"))
    return env


def test_interpreter(work, env, npm, automatic=False):
    uv = shutil.which("uv")
    if not uv or not Path(uv).is_absolute():
        raise ValueError("Install uv to provision the isolated test environment")
    test = work / "test-env"
    run_step([uv, "venv", "--python", sys.executable, str(test)], env, 180, npm, automatic)
    python = str(test / "bin/python")
    run_step(
        [
            uv,
            "pip",
            "install",
            "--python",
            python,
            "--only-binary",
            ":all:",
            "--require-hashes",
            "-r",
            str(ROOT / "tests/requirements-macos.lock"),
        ],
        env,
        900,
        npm,
        automatic,
    )
    return python


def verify(work, package, npm, env, automatic=False, benchmark_runs=0, *, holdout=False):
    python = test_interpreter(work, env, npm, automatic)
    test_env = env | {
        "BOOMERANG_AUDIT": str(package / "tools/media-audit"),
        "BOOMERANG_CLI": str(package / "bin/codex"),
        "BOOMERANG_OFFICIAL": str(npm.official),
        "BOOMERANG_VERSION": npm.version,
    }
    if holdout:
        ocr = shutil.which("tesseract")
        if not ocr:
            raise ValueError("Install Tesseract with eng data for the optional holdout test")
        test_env["PATH"] += os.pathsep + str(Path(ocr).resolve().parent)
        run_step([python, "tests/holdout.py"], test_env, 3600, npm)
        return
    if benchmark_runs:
        run_step([python, "tests/benchmark.py", "--runs", str(benchmark_runs)], test_env, 7200, npm)
        return
    cli = str(package / "bin/codex")
    for name, args in [
        ("test_manager", []),
        ("test_update", []),
        ("cases", []),
        ("stable", []),
        ("transport", [cli]),
        ("recall", [cli]),
        ("migration", []),
        ("stability", []),
    ]:
        run_step([python, f"tests/{name}.py", *args], test_env, 1200, npm, automatic)


def publish_local(work, npm, release, automatic=False):
    """The candidate is unselectable until all tests pass and the directory is renamed."""
    ensure_current(npm, automatic)
    if release["version"] != npm.version:
        raise ValueError("Build metadata does not match npm")
    env = build_environment(work)
    package = stage(work, npm, env, release)
    files = {
        rel: {"sha256": digest(package / rel), "identity": fingerprint(package / rel)}
        for rel in EXES
    }
    verify(work, package, npm, env, automatic)
    ensure_current(npm, automatic)
    write_json(package / "verified.json", {"release": release, "files": files, "encoder": ENCODER})
    check_package(package, npm, deep=True)
    RUNTIMES.mkdir(mode=0o700, exist_ok=True)
    target = RUNTIMES / npm.version
    if target.exists() or target.is_symlink():
        raise ValueError("Refusing to overwrite an existing runtime")
    ensure_current(npm, automatic)
    package.rename(target)
    print(f"Verified and activated {npm.version} for ./boomerang run", flush=True)
    return target
