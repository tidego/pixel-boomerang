#!/bin/bash
# Build the CLI and offline test adapter in the verified, isolated work directory.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
[[ "$(uname -ms)" = "Darwin arm64" ]] || { echo 'This local build targets Apple Silicon.' >&2; exit 1; }
umask 077
export BUILD_HOME="${CODEX_MEDIA_BUILD_DIR:-$root/.build}"
release="$root/src/release.json"
if [[ -n "${CODEX_MEDIA_BUILD_DIR:-}" ]]; then
    release="$BUILD_HOME/release.json"
fi
python="${BOOMERANG_PYTHON:-python3.14}"
release_field() {
    "$python" -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$release" "$1"
}
version="$(release_field version)"
[[ "$version" =~ ^[0-9]+[.][0-9]+[.][0-9]+$ ]] || exit 1
source_sha="$(release_field source_sha256)"
RUSTUP_TOOLCHAIN="$(release_field rust)"
export CARGO_HOME="$BUILD_HOME/cargo" RUSTUP_HOME="$BUILD_HOME/rustup" RUSTUP_TOOLCHAIN
[[ "$RUSTUP_TOOLCHAIN" =~ ^1[.][0-9]+[.][0-9]+$ ]] || exit 1
export PATH="$CARGO_HOME/bin:$PATH"
export CARGO_NET_RETRY=5 CARGO_HTTP_TIMEOUT=100 CARGO_NET_GIT_FETCH_WITH_CLI=true
export CARGO_PROFILE_RELEASE_DEBUG=0 CARGO_PROFILE_RELEASE_LTO=false CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
export CARGO_INCREMENTAL=0 CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-5}" CARGO_PROFILE_RELEASE_STRIP=symbols CARGO_PROFILE_RELEASE_OPT_LEVEL=2
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.version GIT_CONFIG_VALUE_0=HTTP/1.1
export RUSTUP_NO_UPDATE_CHECK=1
mkdir -p "$BUILD_HOME"
cd "$BUILD_HOME"
if [[ ! -x "$CARGO_HOME/bin/cargo" ]]; then
    /usr/bin/curl -q --proto '=https' --retry 4 --retry-all-errors --connect-timeout 15 --max-time 300 -fLsS \
        "https://static.rust-lang.org/rustup/archive/1.29.4/aarch64-apple-darwin/rustup-init" -o rustup-init
    echo "217d1f3386b158fa54c14e234bf59b060abfb955d511e2603e94ace0467796f8  rustup-init" | shasum -a 256 -c -
    chmod u+x rustup-init
    ./rustup-init --no-modify-path -y --profile minimal --default-toolchain "$RUSTUP_TOOLCHAIN" --component rustfmt
fi
rustc --version | grep -F "rustc $RUSTUP_TOOLCHAIN "
if [[ ! -f source.tar.gz ]]; then
    /usr/bin/curl -q --proto '=https' --http1.1 --retry 4 --retry-all-errors --connect-timeout 15 -fsSL "https://codeload.github.com/openai/codex/tar.gz/refs/tags/rust-v${version}" -o source.tar.gz.part
    echo "$source_sha  source.tar.gz.part" | shasum -a 256 -c -
    mv source.tar.gz.part source.tar.gz
fi
echo "$source_sha  source.tar.gz" | shasum -a 256 -c -
"$python" - "$release" <<'PYTAG'
import json,sys,tarfile
from pathlib import Path
rel=json.loads(Path(sys.argv[1]).read_text())
with tarfile.open('source.tar.gz','r:gz') as data:
    if data.pax_headers.get('comment')!=rel['commit']:
        raise SystemExit('Wrong upstream commit')
PYTAG
if [[ ! -d upstream ]]; then
    "$python" -c 'import tarfile; tarfile.open("source.tar.gz","r:gz").extractall(filter="data")'
    ln -s "codex-rust-v${version}" upstream
fi

# Resolve the V8 manifest without pulling Chromium submodules. The official
# prebuilt code-mode host is reused by src/runtime.py. This CLI does not build V8.
rev="$(release_field v8_rev)"
[[ "$rev" =~ ^[0-9a-f]{40}$ ]] || exit 1
url=https://github.com/openai-oss-forks/rusty_v8.git
if [[ ! -f git-vendor/v8/.cargo-checksum.json ]]; then
    git init -q --bare v8.git
    git -C v8.git fetch --depth=1 --no-tags "$url" "$rev"
    test "$(git -C v8.git rev-parse FETCH_HEAD)" = "$rev"
    mkdir -p git-vendor/v8
    git -C v8.git archive "$rev" | tar -x -C git-vendor/v8
    "$python" - <<'PY'
from pathlib import Path
import json,hashlib
p=Path('git-vendor/v8')
files={str(x.relative_to(p)): hashlib.sha256(x.read_bytes()).hexdigest() for x in p.rglob('*') if x.is_file() and not x.is_symlink() and x.name!='.cargo-checksum.json'}
(p/'.cargo-checksum.json').write_text(json.dumps({'files':files,'package':None}))
PY
fi
cat > "$CARGO_HOME/config.toml" <<EOF
[source.openai-v8]
git = "$url"
rev = "$rev"
replace-with = "pinned-v8"
[source.pinned-v8]
directory = "$BUILD_HOME/git-vendor"
EOF
cd upstream/codex-rs
# Only synchronize local workspace versions. Reject any other dependency change.
"$python" - "$release" <<'PYLOCK'
from pathlib import Path
import hashlib,json,sys
r=json.loads(Path(sys.argv[1]).read_text())
p=Path("Cargo.lock")
s=p.read_bytes()
if hashlib.sha256(s).hexdigest()==r["lock_archive"]:
    s=s.replace(b'\nversion = "0.0.0"\n', ('\nversion = "'+r["version"]+'"\n').encode())
if hashlib.sha256(s).hexdigest()!=r["lock_resolved"]:
    raise SystemExit('Unknown dependency lockfile')
if p.read_bytes()!=s:p.write_bytes(s)
PYLOCK
"$python" "$root/src/apply.py" "$PWD" "$release"
/bin/bash "$root/bin/build-webp.sh" "$python"
export CARGO_ENCODED_RUSTFLAGS="-Lnative=$BUILD_HOME/native"
nice -n 12 cargo build --locked --release -p codex-core --bin media-audit -p codex-cli --bin codex
