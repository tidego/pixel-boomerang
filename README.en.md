# Pixel Boomerang

Sometimes you type “continue” in Codex CLI, but `Reconnecting` keeps appearing and the message never goes through.

Codex can resend earlier screenshots along with your new message. A few large images can push the request over 10 MB. If a server or proxy drops the connection because the request is too large, resending the same screenshots after reconnecting can hit the same limit again.

**Pixel Boomerang shrinks requests by compressing images when Codex resends them.** When those images exceed the budget, the patch tries to send smaller previews. New images go through as usual. The model can retrieve individual originals from the conversation when it needs a closer look.

**Community link** [LINUX DO](https://linux.do/)

## One-click installation with a coding agent

Copy this prompt into a coding agent that can run commands on your Mac. [中文说明](README.md)

```text
Install Pixel Boomerang for my Codex CLI and enable automatic rebuilds after Codex updates.
Clone https://github.com/tidego/pixel-boomerang.git into ~/.local/share/pixel-boomerang.
Check the origin and preserve local edits if it exists. Check system and disk requirements.
Review the scripts. Use my package manager for missing build tools. Avoid sudo.
Keep my codex command and settings intact. Run this in the checkout and wait for it to finish.
./boomerang build && ./boomerang auto on && ./boomerang status
Check for both Ready for ./boomerang run and Automatic builds: on.
Check ./boomerang run --version. If the patch is not ready, explain what failed.
Give me copyable commands to start, resume a conversation and switch back to the official CLI.
```

This prompt builds the patch locally and opts into automatic rebuilds after Codex updates. The tested setup is **Codex CLI 0.178.0 installed globally with npm on an Apple Silicon Mac**. Allow at least 9 GiB of free space for a fresh build. Manual installation leaves automatic rebuilds off.

## Smaller images during a single task

Ask Codex to inspect three screenshots in sequence. It looks at each one before calling the tool again. When the third screenshot goes to the model for the first time, the request may include the first two again. Pixel Boomerang checks their combined size **during that same task, even if the connection never dropped**.

| Image in this request | What happens |
| --- | --- |
| Two screenshots the model has already received | If they exceed 1.5 MiB together, the patch tries smaller previews |
| The third screenshot, just read by a tool | The first delivery follows Codex's normal image handling |
| A file a tool saved on disk without sending it to the model | The file stays untouched. The patch never scans your workspace |

**The two most recent historical images get the highest budget priority.** There is no two-turn waiting period. A large image can shrink on its next replay. A small one can stay unchanged for many turns if the historical images in that request still fit the budget.

### When does history travel again?

The patch covers HTTP requests, full WebSocket replays and history carried over after connection prewarm. These can occur during a tool loop, a reconnect or a session resume. Ordinary incremental WebSocket messages follow the upstream path.

The latest recognized model output marks the boundary between historical and new images. A tool call from the model counts as an output. If several tools return images in parallel, all new results keep their normal first delivery.

### What if the model needs to read small text?

A `codex-history://` reference accompanies each preview. The model can pass it to `view_image` to request just that image at its saved detail. Each lookup sends the image again.

Only the outgoing request copy changes. Files and saved conversation history stay intact. The original here means the version Codex saved after its initial image processing. References work only within the active history of the current conversation. Once compaction removes an image, supply it again or read the file.

## Local measurements

Replaying 12 synthetic terminal screenshots reduced image data **from 3.48 MB to 1.39 MB, down 60.01%**. A single screenshot fit the budget and went through byte for byte.

| Scenario | Before (bytes) | After (bytes) | Reduction |
| --- | ---: | ---: | ---: |
| One synthetic terminal screenshot | 284,134 | 284,134 | 0% |
| 12 synthetic terminal screenshots | 3,484,580 | 1,393,348 | 60.01% |
| First delivery of the noise image | 4,918,238 | 4,918,238 | 0% |
| Same noise image on reconnect | 4,918,238 | 98,655 | 97.99% |
| Full WebSocket message on reconnect | 4,959,962 | 140,714 | 97.16% |
| Full HTTP body after fallback | 4,959,884 | 140,636 | 97.16% |

The screenshot tests use the same Rust module as the patch. For reconnects and HTTP fallback, the official and patched CLIs connected to the same loopback server. The table reports medians over 10 paired trials for each transport scenario. The first image had the same SHA-256 in both clients. On replay, the 1280 × 960 noise PNG became a 460 × 345 JPEG preview that loses fine detail.

Image rows measure inline data URL bytes. Message rows measure the decoded JSON payload at the receiver, including the recall hints. Actual network traffic, disconnect rate, model usage and cost require separate measurements.

We also deleted the source file and resumed one conversation 10 times, alternating HTTP and WebSocket connections. Each restart yielded the same preview and reference. Switching back to the official CLI restored the exact bytes of the first image.

[Recorded results](docs/benchmark.json) · [Benchmark code](tests/benchmark.py) · [Restart test](tests/stability.py)

## Manual installation

You need Xcode Command Line Tools, Git, Node.js, npm, Python 3.14, [uv](https://docs.astral.sh/uv/) and a global npm installation of `@openai/codex`. The test Mac also had CMake installed. The builder targets Apple Silicon Macs. The desktop app, editor extensions and remote daemons are outside the tested scope.

The first build downloads source code, the Rust toolchain and dependencies. Cargo took 31 min 47 s on the test machine, plus toolchain setup and tests. The verified runtime and resources used about 412 MiB after cleanup.

Run the following as a regular user. For an existing checkout, confirm its origin, enter the directory and run only the last two commands.

```sh
mkdir -p "$HOME/.local/share" &&
git clone https://github.com/tidego/pixel-boomerang.git "$HOME/.local/share/pixel-boomerang" &&
cd "$HOME/.local/share/pixel-boomerang" &&
./boomerang build &&
./boomerang status
```

Look for `Ready for ./boomerang run (checksums match)`. Then switch to your working directory and start the patched CLI.

```sh
~/.local/share/pixel-boomerang/boomerang run
```

The launcher adds `--no-daemon` and uses your usual Codex account and settings. Your existing `codex` command stays intact.

| Goal | Command from your working directory |
| --- | --- |
| Resume the last conversation | `~/.local/share/pixel-boomerang/boomerang run resume --last` |
| Allow 3 MiB of historical images for one run | `CODEX_HISTORY_IMAGE_KIB=3072 ~/.local/share/pixel-boomerang/boomerang run` |
| Use the official CLI and skip automatic rebuilds once | `CODEX_HISTORY_IMAGE_KIB=0 ~/.local/share/pixel-boomerang/boomerang run` |
| Check the version, checksums and last build | `~/.local/share/pixel-boomerang/boomerang status` |

## After a Codex update

Manual installation leaves automatic rebuilds off. The agent prompt above opts in. Run the following commands from the Pixel Boomerang checkout.

```sh
./boomerang auto on
```

A successful built-in npm update from the patched CLI requests a background rebuild. After an external update, the next `./boomerang run` checks the installed version. The patch never upgrades Codex on its own, changes your shell profile or installs a scheduled task.

While a matching build is unavailable, the launcher uses the current npm CLI. Once the new build passes verification, it takes effect on the next launch. Running processes keep their current binary.

- **Disable automatic rebuilds** with `./boomerang auto off`. To skip a single rebuild, use `CODEX_MEDIA_AUTO_PATCH=0 ./boomerang run`.
- **Build failure.** Check `.state/build.log`. Only one build can run at a time. Automatic retries for a failed version pause for six hours. Use `./boomerang build` to retry manually.
- **Source changes.** A `Patch context changed or ambiguous` error calls for a review of the upstream changes. Support for later stable versions depends on their package layout and interfaces.
- **Failed runtime verification.** Inspect `runtime/<version>` and move the affected directory aside before rebuilding. The launcher refuses to overwrite it.

## Implementation and testing

The [Python launcher](src/runner.py) selects the runtime for the installed global npm version. [Source checks](src/upstream.py) cross-check npm provenance, package integrity, release workflow, Git tag and commit. They do not independently verify the Sigstore signature chain. The [baseline manifest](src/release.json) pins the [Codex 0.178.0 source](https://github.com/openai/codex/tree/1009efd55b938f3e7c7e04d2ca19e4e54b2d389d).

The [patcher](src/apply.py) requires an exact, unique match for each hunk. The [build script](bin/build.sh) uses locked dependencies. [Runtime checks](src/runtime.py) compare the official helpers and resources for the same version. Only a tested candidate moves into `runtime/<version>`. The [update hook](src/main.patch) checks the opt-in after a successful built-in npm update.

The [client](src/client.patch) first decides which history to send. The [image module](src/replay_images.rs) counts inline PNG, JPEG and WebP images from user messages and tool results. The default budget is 1536 KiB, configurable from 128 to 32768 KiB. The two most recent images get weight 4, earlier user images get 2 and earlier tool images get 1.

The budget is a soft target. Transparent images use PNG previews and opaque images use JPEG. Animated, oversized or undecodable images stay unchanged, as do conversions with negligible savings. Up to 128 previews are cached in memory. [Recall by reference](src/view_image.patch) searches the current conversation only, without reading external files or contacting a server.

Building runs upstream and dependency code. A temporary home and a reduced environment isolate configuration. They do not provide an OS sandbox. The tests use synthetic images and loopback servers. Provisioning test dependencies requires internet access but no model key. During normal use, images still go to your configured model provider. Remove account information, conversations and images from issue reports.

```sh
./boomerang verify
./boomerang benchmark 10
```

After editing Rust code or patches, use a fresh checkout for `./boomerang build`. Both `build` and `verify` reuse an existing verified runtime for the installed version.

## License

[Apache License 2.0](LICENSE). Includes modifications to [OpenAI Codex](https://github.com/openai/codex) and preserves the upstream [NOTICE](NOTICE). Pixel Boomerang is an independent third-party source patch unaffiliated with OpenAI.
