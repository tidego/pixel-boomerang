"""Resolve the installed npm CLI, its exact source release and the build environment."""

import base64
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from apply import BASE, plan

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/openai/codex"
REGISTRY = "https://registry.npmjs.org"
SLSA = "https://slsa.dev/provenance/v1"
PLATFORM = "@openai/codex-darwin-arm64"
TRIPLE = "aarch64-apple-darwin"


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}", value
    ):
        raise ValueError("Only stable numeric releases are supported")
    return tuple(map(int, value.split(".")))


def npm_package():
    """Resolve npm independently of any codex alias or shell startup script."""
    supplied = os.environ.get("BOOMERANG_NPM_ROOT")
    if supplied:
        root = Path(supplied).expanduser()
        if not root.is_absolute():
            raise ValueError("BOOMERANG_NPM_ROOT must be an absolute npm modules directory")
    else:
        npm = shutil.which("npm")
        if not npm or not Path(npm).is_absolute():
            raise ValueError("Install Node.js and npm, or set BOOMERANG_NPM_ROOT")
        result = subprocess.check_output(
            [npm, "root", "-g"], cwd="/", text=True, timeout=15
        ).strip()
        root = Path(result)
        if not root.is_absolute():
            raise ValueError("npm root -g did not return an absolute directory")
    package = (root / "@openai/codex").resolve()
    if not (package / "bin/codex.js").is_file():
        raise ValueError("No global npm installation of @openai/codex was found")
    return package


@dataclass(frozen=True)
class Installation:
    package: Path
    vendor: Path
    version: str

    @property
    def manifest(self):
        return self.vendor / "codex-package.json"

    @property
    def official(self):
        return self.vendor / "bin/codex"

    @classmethod
    def read(cls, package):
        meta = json.loads((package / "package.json").read_bytes())
        version = meta["version"]
        if version_tuple(version) < version_tuple(BASE["version"]):
            raise ValueError("This release predates the supported source baseline")
        platform = package / "node_modules" / PLATFORM
        platform_meta = json.loads((platform / "package.json").read_bytes())
        vendor = platform / "vendor" / TRIPLE
        info = json.loads((vendor / "codex-package.json").read_bytes())
        if not isinstance(info, dict):
            raise TypeError("Invalid npm manifest")
        expected = {
            "layoutVersion": 1,
            "version": version,
            "target": TRIPLE,
            "variant": "codex",
            "entrypoint": "bin/codex",
            "resourcesDir": "codex-resources",
            "pathDir": "codex-path",
        }
        if (
            meta["name"] != "@openai/codex"
            or platform_meta["name"] != "@openai/codex"
            or platform_meta["version"] != version + "-darwin-arm64"
            or meta["optionalDependencies"][PLATFORM]
            != "npm:@openai/codex@" + platform_meta["version"]
            or any(info.get(k) != v for k, v in expected.items())
            or not all(
                os.access(vendor / "bin" / tool, os.X_OK)
                for tool in ("codex", "codex-code-mode-host")
            )
        ):
            raise ValueError("Incomplete or unsupported npm package layout")
        return cls(package, vendor, version)


def tool_environment(home):
    """Do not forward account keys, Git config, user build flags or Python startup hooks."""
    paths = [str(Path(sys.executable).parent), "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    for name in ("uv", "node", "npm", "python3.14", "cmake", "pkg-config"):
        path = shutil.which(name)
        if path and Path(path).is_absolute():
            paths.append(str(Path(path).parent))
    env = {
        "HOME": str(home),
        "PATH": os.pathsep.join(dict.fromkeys(paths)),
        "LANG": "en_US.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "PYTHONNOUSERSITE": "1",
        "UV_NO_CONFIG": "1",
        "BOOMERANG_PYTHON": sys.executable,
        "NO_PROXY": "localhost,127.0.0.1,::1",
        "no_proxy": "localhost,127.0.0.1,::1",
    }
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        value = os.environ.get(key)
        if not value:
            continue
        parts = urlsplit(value)
        if (
            parts.scheme in ("http", "https", "socks5", "socks5h")
            and parts.hostname
            and parts.username is None
            and parts.password is None
            and parts.path in ("", "/")
            and not parts.query
            and not parts.fragment
        ):
            env[key] = value
    return env


def fetch(url, dest, size, env):
    subprocess.run(
        [
            "/usr/bin/curl",
            "-q",
            "--proto",
            "=https",
            "--http1.1",
            "-fsSL",
            "--connect-timeout",
            "20",
            "--max-time",
            "240",
            "--max-filesize",
            str(size),
            "--retry",
            "3",
            "--retry-all-errors",
            "--output",
            str(dest),
            url,
        ],
        env=env,
        cwd=ROOT,
        check=True,
        timeout=1050,
    )


def confirmed_commit(version, npm, attest, refs):
    """Compare metadata over HTTPS. This does not verify the Sigstore signature chain."""
    version_tuple(version)
    tag = "refs/tags/rust-v" + version
    git = dict(line.split()[::-1] for line in refs.splitlines() if line.strip())
    commit = git.get(tag + "^{}") or git[tag]
    if not re.fullmatch("[0-9a-f]{40}", commit) or tag not in git:
        raise ValueError("Invalid upstream Git tag")
    if (
        npm["name"] != "@openai/codex"
        or npm["version"] != version
        or npm["repository"]["url"] != "git+" + REPO + ".git"
    ):
        raise ValueError("Wrong npm release")
    statements = [s for s in attest["attestations"] if s["predicateType"] == SLSA]
    if len(statements) != 1:
        raise ValueError("Missing or ambiguous npm provenance")
    payload = statements[0]["bundle"]["dsseEnvelope"]["payload"]
    doc = json.loads(base64.b64decode(payload, validate=True))
    integrity = npm["dist"]["integrity"]
    sha512 = base64.b64decode(integrity.removeprefix("sha512-"), validate=True)
    subject = [{"name": "pkg:npm/%40openai/codex@" + version, "digest": {"sha512": sha512.hex()}}]
    build = doc["predicate"]["buildDefinition"]
    workflow = build["externalParameters"]["workflow"]
    expected = {"uri": f"git+{REPO}@{tag}", "digest": {"gitCommit": commit}}
    if (
        not integrity.startswith("sha512-")
        or len(sha512) != 64
        or doc["subject"] != subject
        or doc["predicateType"] != SLSA
        or workflow["ref"] != tag
        or workflow["repository"] != REPO
        or workflow["path"] != ".github/workflows/rust-release.yml"
        or expected not in build["resolvedDependencies"]
    ):
        raise ValueError("npm provenance does not match the official Git tag")
    return commit


def source(work, version, env):
    version_tuple(version)
    tag = "refs/tags/rust-v" + version
    refs = subprocess.check_output(
        [
            "/usr/bin/git",
            "-c",
            "http.version=HTTP/1.1",
            "ls-remote",
            "--exit-code",
            "--tags",
            REPO + ".git",
            tag,
            tag + "^{}",
        ],
        timeout=150,
        text=True,
        cwd=ROOT,
        env=env,
    )
    fetch(f"{REGISTRY}/@openai%2fcodex/{version}", work / "npm.json", 2 << 20, env)
    fetch(
        f"{REGISTRY}/-/npm/v1/attestations/@openai%2fcodex@{version}",
        work / "provenance.json",
        4 << 20,
        env,
    )
    commit = confirmed_commit(
        version,
        json.loads((work / "npm.json").read_bytes()),
        json.loads((work / "provenance.json").read_bytes()),
        refs,
    )
    archive = work / "source.tar.gz"
    fetch(f"https://codeload.github.com/openai/codex/tar.gz/{tag}", archive, 180 << 20, env)
    release = plan(archive, version, commit)
    (work / "release.json").write_text(json.dumps(release, indent=2) + "\n")
    print(f"Checked upstream {version} at {commit}", flush=True)
    return release
