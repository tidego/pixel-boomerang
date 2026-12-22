"""Synthetic source, upgrade and failure tests. Never edit the installed CLI."""

import base64
import contextlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import apply
import desktop
import runner
import runtime as rt
import upstream as up

NATIVE = os.environ.get("BOOMERANG_CLI")
NATIVE_VERSION = os.environ.get("BOOMERANG_VERSION")
VERSION = apply.BASE["version"]
NEXT = ".".join(VERSION.split(".")[:2] + [str(int(VERSION.split(".")[-1]) + 1)])


def fixture_source(rel):
    # Only the required unmodified context, with unrelated text between hunks.
    patch_text = (apply.SOURCE / (Path(rel).stem + ".patch")).read_bytes()
    raw = bytearray()
    for line in patch_text.splitlines(keepends=True)[2:]:
        if line.startswith(b"@@"):
            raw.extend(b"// independent upstream change\n")
        elif line[:1] != b"+":
            raw.extend(line[1:])
    return bytes(raw)


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.exe = Path("/test directory/runtime/bin/codex")
        self.overrides = {
            "CODEX_CLI_PATH": str(self.exe),
            "CODEX_IMAGE_MODE": "webp",
            "CODEX_HISTORY_IMAGE_KIB": "1536",
        }
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(
            patch.object(desktop, "check", return_value=(None, "26", self.exe, self.overrides))
        )

    def test_cli_alone_is_not_a_patched_desktop(self):
        app = desktop.CONTENTS / "MacOS/ChatGPT"
        table = f"100 1 {app}\n110 1 {self.exe}\n"
        with patch.object(subprocess, "check_output", return_value=table):
            self.assertEqual(desktop.process_state(self.exe), "running")
        with patch.object(subprocess, "check_output", return_value=table + f"120 100 {self.exe}\n"):
            self.assertEqual(desktop.process_state(self.exe), "patched")

    def test_private_npm_applies_only_to_desktop_and_respects_explicit_root(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(rt, "STATE", Path(tmp)):
            private = rt.STATE / "desktop-npm/lib/node_modules/@openai/codex"
            private.mkdir(parents=True)
            with patch.object(desktop, "npm_package", return_value=self.exe) as lookup:
                self.assertEqual(desktop.desktop_package(), private.resolve())
                lookup.assert_not_called()
                with patch.dict(os.environ, BOOMERANG_NPM_ROOT="/explicit"):
                    self.assertEqual(desktop.desktop_package(), self.exe)
                private.rmdir()
                self.assertEqual(desktop.desktop_package(), self.exe)

    def test_no_launch_from_check_or_while_running(self):
        with (
            patch.object(subprocess, "run") as launch,
            patch.object(desktop, "process_state", side_effect=["stopped", "running", "patched"]),
        ):
            self.assertEqual(runner.main(["desktop", "check"]), 0)
            with self.assertRaisesRegex(ValueError, "Quit ChatGPT"):
                desktop.desktop("run")
            self.assertEqual(desktop.desktop("run"), 0)
            launch.assert_not_called()

    def test_single_launch_environment_and_observed_child(self):
        with (
            patch.object(subprocess, "run") as launch,
            patch.object(desktop.time, "sleep"),
            patch.object(desktop, "process_state", side_effect=["stopped", "patched", "patched"]),
        ):
            self.assertEqual(runner.main(["desktop", "run"]), 0)
            launch.assert_called_once_with(
                [
                    "/usr/bin/open",
                    "--env",
                    f"CODEX_CLI_PATH={self.exe}",
                    "--env",
                    "CODEX_IMAGE_MODE=webp",
                    "--env",
                    "CODEX_HISTORY_IMAGE_KIB=1536",
                    "-a",
                    desktop.APP,
                ],
                check=True,
                timeout=15,
            )
            self.assertNotIn("CODEX_CLI_PATH", os.environ)

    def test_unconfirmed_launch_and_disabled_mode(self):
        with (
            patch.object(desktop, "process_state", return_value="stopped"),
            patch.object(subprocess, "run") as launch,
            patch.object(desktop.time, "monotonic", side_effect=[0, 22]),
        ):
            with patch.dict(os.environ, CODEX_HISTORY_IMAGE_KIB="0"):
                with self.assertRaisesRegex(ValueError, "disabled"):
                    desktop.desktop("run")
            launch.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "No patched child"):
                desktop.desktop("run")


class ReleaseTests(unittest.TestCase):
    def test_context_may_move_but_must_be_unique(self):
        for rel in apply.BASE["patches"]:
            original = fixture_source(rel)
            self.assertIn(b"Modified by Pixel Boomerang", apply.patched(rel, original))
            for damaged in (original + original, original[:-2], b""):
                with self.assertRaises(ValueError):
                    apply.patched(rel, damaged)

    def test_next_release_and_idempotent_application(self):
        rev = "a" * 40
        commit = "d" * 40
        git = "https://github.com/openai-oss-forks/rusty_v8.git"
        files = {rel: fixture_source(rel) for rel in apply.BASE["patches"]}
        files.update(
            {
                "Cargo.toml": (
                    f'[workspace.package]\nversion="{NEXT}"\n[patch.crates-io.v8]\ngit="{git}"\nrev="{rev}"\n'
                ).encode(),
                "Cargo.lock": (
                    f'[[package]]\nname="v8"\nversion="1.2.3"\nsource="git+{git}?rev={rev}#{rev}"\n'
                    '[[package]]\nname="codex-cli"\nversion = "0.0.0"\n'
                ).encode(),
                "rust-toolchain.toml": b'[toolchain]\nchannel="1.99.1"\n',
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "source.tar.gz"
            root = Path(tmp) / "workspace"
            with tarfile.open(archive, "w:gz", pax_headers={"comment": commit}) as tar:
                for rel, body in files.items():
                    member = tarfile.TarInfo(f"codex-rust-v{NEXT}/codex-rs/{rel}")
                    member.size = len(body)
                    tar.addfile(member, io.BytesIO(body))
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / rel).write_bytes(body)
            with self.assertRaisesRegex(ValueError, "Wrong upstream commit"):
                apply.plan(archive, NEXT, "e" * 40)
            release = apply.plan(archive, NEXT, commit)
            self.assertNotEqual(release["lock_archive"], release["lock_resolved"])
            for _ in range(2):
                apply.apply(root, release)
                for rel, pair in release["patches"].items():
                    self.assertEqual(apply.sha((root / rel).read_bytes()), pair[1])
                for rel, path in apply.EXTRA.items():
                    self.assertEqual((root / rel).read_bytes(), path.read_bytes())

    def test_registry_provenance_and_tag_must_agree(self):
        tag = "refs/tags/rust-v" + NEXT
        commit = "b" * 40
        digest = b"a" * 64
        npm = {
            "name": "@openai/codex",
            "version": NEXT,
            "repository": {"url": "git+" + up.REPO + ".git"},
            "dist": {"integrity": "sha512-" + base64.b64encode(digest).decode()},
        }
        workflow = {"ref": tag, "repository": up.REPO, "path": ".github/workflows/rust-release.yml"}
        build = {
            "externalParameters": {"workflow": workflow},
            "resolvedDependencies": [
                {"uri": "git+" + up.REPO + "@" + tag, "digest": {"gitCommit": commit}}
            ],
        }
        doc = {
            "subject": [
                {"name": "pkg:npm/%40openai/codex@" + NEXT, "digest": {"sha512": digest.hex()}}
            ],
            "predicateType": up.SLSA,
            "predicate": {"buildDefinition": build},
        }
        refs = f"{'c' * 40}\t{tag}\n{commit}\t{tag}^{{}}\n"

        def check(lines=refs):
            payload = base64.b64encode(json.dumps(doc).encode()).decode()
            attest = {
                "attestations": [
                    {"predicateType": up.SLSA, "bundle": {"dsseEnvelope": {"payload": payload}}}
                ]
            }
            return up.confirmed_commit(NEXT, npm, attest, lines)

        self.assertEqual(check(), commit)
        with self.assertRaises(ValueError):
            check(refs.replace(commit, "a" * 40))
        with patch.dict(workflow, repository=up.REPO + ".other"), self.assertRaises(ValueError):
            check()
        with patch.dict(npm["dist"], integrity="sha512-AA=="), self.assertRaises(ValueError):
            check()
        for value in ("0.1", "0.1.2.3", "1.2.3-beta", "1.2.3/../4", "01.2.3"):
            with self.assertRaises(ValueError):
                up.version_tuple(value)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(contextlib.ExitStack())
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        state = self.root / ".state"
        stack.enter_context(
            patch.multiple(
                rt,
                STATE=state,
                AUTO=state / "auto",
                RUNTIMES=self.root / "runtime",
                BUILD=self.root / ".build",
            )
        )
        stack.enter_context(
            patch.dict(
                os.environ,
                {
                    "HOME": str(self.root),
                    "PATH": "/usr/bin:/bin",
                    "BOOMERANG_NPM_ROOT": str(self.root / "modules"),
                },
                clear=True,
            )
        )
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.package = self.root / "modules/@openai/codex"
        self.stock = self.package / "bin/codex.js"
        self.vendor = self.package / "node_modules" / up.PLATFORM / "vendor" / up.TRIPLE
        self.install(VERSION)
        self.npm = up.Installation.read(up.npm_package())
        self.target = rt.RUNTIMES / VERSION

    def install(self, version):
        platform = self.package / "node_modules" / up.PLATFORM
        platform_version = version + "-darwin-arm64"
        rt.write_json(
            self.package / "package.json",
            {
                "name": "@openai/codex",
                "version": version,
                "optionalDependencies": {up.PLATFORM: "npm:@openai/codex@" + platform_version},
            },
        )
        rt.write_json(
            platform / "package.json", {"name": "@openai/codex", "version": platform_version}
        )
        rt.write_json(
            self.vendor / "codex-package.json",
            {
                "version": version,
                "layoutVersion": 1,
                "target": up.TRIPLE,
                "variant": "codex",
                "entrypoint": "bin/codex",
                "resourcesDir": "codex-resources",
                "pathDir": "codex-path",
            },
        )
        (self.vendor / "codex-resources").mkdir(exist_ok=True)
        (self.vendor / "codex-resources/test.txt").write_text("synthetic resource")
        for path in [self.stock] + [self.vendor / name for name in rt.EXES]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/bin/sh\nexit 42\n")
            path.chmod(0o700)

    def promote(self, verify=None, automatic=False):
        candidate = self.root / "candidate"
        shutil.copytree(self.vendor, candidate)
        with (
            patch.object(rt, "stage", return_value=candidate),
            patch.object(rt, "verify", side_effect=verify),
        ):
            return rt.publish_local(self.root, self.npm, apply.BASE, automatic)

    def test_selection_bypass_and_tamper_fallback(self):
        self.assertEqual(runner.choose(self.package, "1536")[0], self.stock)
        self.assertEqual(self.promote(), self.target)
        command, env = runner.choose(self.package, "2048")
        self.assertEqual(command, self.target / "bin/codex")
        self.assertEqual(env["CODEX_HISTORY_IMAGE_KIB"], "2048")
        self.assertEqual(env["CODEX_IMAGE_MODE"], "webp")
        with patch.dict(os.environ, CODEX_IMAGE_MODE="legacy"):
            self.assertEqual(runner.choose(self.package, "512")[1]["CODEX_IMAGE_MODE"], "legacy")
        with patch.dict(os.environ, CODEX_IMAGE_MODE="unknown"):
            with self.assertRaisesRegex(ValueError, "CODEX_IMAGE_MODE"):
                runner.choose(self.package, "512")
            self.assertEqual(runner.choose(self.package, "0")[0], self.stock)
        self.assertEqual(runner.choose(self.package, "0")[0], self.stock)
        command.write_bytes(b"modified")
        self.assertEqual(runner.choose(self.package, "1536")[0], self.stock)
        with self.assertRaises(ValueError):
            rt.check_package(self.target, self.npm, deep=True)

    def test_ctime_only_change_requires_original_digest_and_safe_permissions(self):
        self.promote()
        command = self.target / "bin/codex"
        receipt = self.target / "verified.json"
        saved = receipt.read_bytes()
        before = command.stat()
        command.chmod(0o744)
        self.assertNotEqual(before.st_ctime_ns, command.stat().st_ctime_ns)
        with patch.object(rt, "digest", wraps=rt.digest) as hashed:
            self.assertEqual(runner.choose(self.package, "1536")[0], command)
            hashed.assert_called_once_with(command)
        self.assertEqual(receipt.read_bytes(), saved)
        command.chmod(0o722)
        self.assertEqual(runner.choose(self.package, "1536")[0], self.stock)
        command.chmod(0o700)
        command.write_bytes(command.read_bytes().replace(b"42", b"43"))
        os.utime(command, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(runner.choose(self.package, "1536")[0], self.stock)
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            rt.check_package(self.target, self.npm, deep=True)

    def test_deep_check_detects_different_resources(self):
        self.promote()
        (self.target / "codex-resources/test.txt").write_text("changed")
        with self.assertRaisesRegex(ValueError, "resources differ"):
            rt.check_package(self.target, self.npm, deep=True)

    def test_old_encoder_does_not_masquerade_as_webp(self):
        self.promote()
        path = self.target / "verified.json"
        receipt = json.loads(path.read_text())
        del receipt["encoder"]
        rt.write_json(path, receipt)
        self.assertEqual(runner.choose(self.package, "1536")[0], self.stock)

    def test_official_fallback_for_unsupported_versions(self):
        for version in ("0.0.1", "1.0.0-alpha.1", "1.0.0/unsafe"):
            self.install(version)
            self.assertEqual(runner.choose(self.package, "1536")[0], self.stock)

    def test_no_stale_build_after_upgrade(self):
        self.promote()
        self.install(NEXT)
        self.assertEqual(runner.choose(self.package, "1536")[0], self.stock)
        self.assertTrue(self.target.exists())
        self.assertFalse((rt.RUNTIMES / NEXT).exists())

    def test_failure_never_selects_a_candidate(self):
        with self.assertRaisesRegex(RuntimeError, "rejected"):
            self.promote(RuntimeError("test rejected"))
        self.assertFalse(self.target.exists())
        self.assertEqual(runner.choose(self.package, "1536")[0], self.stock)

    def test_version_changes_while_testing(self):
        with self.assertRaisesRegex(RuntimeError, "version changed"):
            self.promote(lambda *_: self.install(NEXT))
        self.assertFalse(self.target.exists())

    def test_disable_during_build(self):
        runner.main(["auto", "on"])
        with self.assertRaisesRegex(RuntimeError, "disabled"):
            self.promote(lambda *_: runner.main(["auto", "off"]), automatic=True)
        self.assertFalse(self.target.exists())
        self.assertEqual(runner.main(["_worker"]), 0)

    def test_lock_and_failure_cooldown(self):
        with runner.locked(), self.assertRaisesRegex(RuntimeError, "in progress"), runner.locked():
            self.fail("second lock admitted")
        with runner.locked():
            runner.record(VERSION, "failed")
        self.assertTrue(runner.cooling_down(VERSION))
        self.assertFalse(runner.cooling_down(NEXT))
        with patch.object(runner.time, "time", return_value=runner.time.time() + 6 * 3600 + 2):
            self.assertFalse(runner.cooling_down(VERSION))

    def test_environment_and_opt_in(self):
        os.environ.update(
            OPENAI_API_KEY="dummy",
            NODE_OPTIONS="ignored",
            PYTHONPATH="ignored",
            HTTP_PROXY="http://user:placeholder@proxy.invalid",
        )
        with patch.object(runner.subprocess, "Popen") as spawn:
            runner.request_build(self.package)
            self.assertFalse(spawn.called)
            runner.main(["auto", "on"])
            runner.main(["_updated"])
            spawn.assert_called_once()
            args, kwargs = spawn.call_args
            self.assertEqual(args[0][-1], "_worker")
            self.assertTrue(kwargs["start_new_session"])
            self.assertEqual(kwargs["env"]["BOOMERANG_NPM_ROOT"], str(self.package.parent.parent))
            for key in ("OPENAI_API_KEY", "NODE_OPTIONS", "PYTHONPATH", "HTTP_PROXY"):
                self.assertNotIn(key, kwargs["env"])
            for flag in ("CODEX_MEDIA_AUTO_PATCH", "CODEX_HISTORY_IMAGE_KIB"):
                with patch.dict(os.environ, {flag: "0"}):
                    runner.request_build(self.package)
            runner.record(VERSION, "failed")
            runner.request_build(self.package)
            spawn.assert_called_once()

    def copy_launcher(self):
        project = self.root / "checkout with spaces"
        project.mkdir()
        shutil.copy2(up.ROOT / "boomerang", project / "boomerang")
        shutil.copytree(
            up.ROOT / "src", project / "src", ignore=shutil.ignore_patterns("__pycache__")
        )
        return project

    def assert_worker_locked(self, log):
        expires = time.monotonic() + 10
        while time.monotonic() < expires:
            if log.exists() and "Another build is in progress" in log.read_text():
                return
            time.sleep(0.05)
        self.fail("Detached worker did not honor the existing build lock")

    @unittest.skipUnless(NATIVE and NATIVE_VERSION, "requires a staged native build")
    def test_native_update_hands_off_to_real_launcher(self):
        project = self.copy_launcher()
        exe = project / "runtime" / NATIVE_VERSION / "bin/codex"
        exe.parent.mkdir(parents=True)
        rt.clone(Path(NATIVE), exe)
        major, minor, patch_version = up.version_tuple(NATIVE_VERSION)
        following = f"{major}.{minor}.{patch_version + 1}"
        self.install(following)
        incoming = self.root / "incoming"
        self.package.rename(incoming)
        stub = self.root / "stub"
        stub.mkdir()
        (stub / "python3.14").symlink_to(sys.executable)
        npm = stub / "npm"
        npm.write_text(
            '#!/bin/sh\n[ "$*" = "install -g @openai/codex" ] || exit 41\n'
            '/bin/mv "$HOME/incoming" "$BOOMERANG_NPM_ROOT/@openai/codex"\n'
        )
        npm.chmod(0o700)
        env = dict(
            os.environ,
            PATH=str(stub),
            CODEX_HOME=str(self.root / ".codex"),
            CODEX_MANAGED_BY_NPM="1",
            LANG="en_US.UTF-8",
            TERM="dumb",
        )
        with patch.object(rt, "STATE", project / ".state"), runner.locked():
            enabled = project / ".state/auto"
            enabled.touch()
            try:
                subprocess.run(
                    [str(exe), "--no-daemon", "update"],
                    cwd=self.root,
                    env=env,
                    timeout=30,
                    check=True,
                    capture_output=True,
                )
                self.assertEqual(up.Installation.read(self.package).version, following)
                self.assert_worker_locked(project / ".state/build.log")
            finally:
                enabled.unlink(missing_ok=True)
        self.assertFalse((project / ".build").exists())
        self.assertFalse((project / "runtime" / following).exists())

    @unittest.skipUnless(
        platform.system() == "Darwin" and platform.machine() == "arm64" and os.geteuid() != 0,
        "detached worker requires a supported non-root Mac",
    )
    def test_detached_worker_and_real_fallback(self):
        # Hold the real file lock so a child can exercise the launcher end to
        # end without ever entering the download or compilation stage.
        project = self.copy_launcher()
        self.stock.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')

        def launch(*args):
            return subprocess.check_output(
                [sys.executable, "-I", str(project / "boomerang"), *args],
                cwd=self.root,
                text=True,
                timeout=10,
                stderr=subprocess.PIPE,
            )

        log = project / ".state/build.log"
        self.assertEqual(
            launch("run", "resume", "--last").splitlines(), ["--no-daemon", "resume", "--last"]
        )
        self.assertFalse(log.exists())
        with patch.object(rt, "STATE", project / ".state"), runner.locked():
            launch("auto", "on")
            try:
                with patch.dict(os.environ, CODEX_HISTORY_IMAGE_KIB="0"):
                    self.assertEqual(
                        launch("run", "--version").splitlines(), ["--no-daemon", "--version"]
                    )
                    self.assertFalse(log.exists())
                self.assertEqual(
                    launch("run", "--", "two words").splitlines(), ["--no-daemon", "two words"]
                )
                self.assert_worker_locked(log)
            finally:
                launch("auto", "off")
        self.assertFalse((project / ".build").exists())
        self.assertFalse((project / "runtime").exists())

    def test_budget_range(self):
        self.assertEqual(runner.budget(), "1536")
        for value in ("0", "128", "32768"):
            with patch.dict(os.environ, CODEX_HISTORY_IMAGE_KIB=value):
                self.assertEqual(runner.budget(), value)
        for value in ("-1", "1", "127", "32769", "3.14", "x"):
            with (
                patch.dict(os.environ, CODEX_HISTORY_IMAGE_KIB=value),
                self.assertRaises(ValueError),
            ):
                runner.budget()


if __name__ == "__main__":
    unittest.main(verbosity=2)
