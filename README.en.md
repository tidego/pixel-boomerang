# Pixel Boomerang

**Pixel Boomerang compresses Codex CLI screenshots on the first send and keeps each image stable on replay.** The model can retrieve an original from the conversation when it needs fine details.

A short message like “continue” can bring earlier screenshots along with it. A handful of images can push the request past 10 MB. If a proxy or server closes the connection because of a size limit, retrying the same payload can trigger another `Reconnecting` message. Even a successful upload takes time on a slow link.

This independent source patch encodes images locally. It uses no separate file upload service. Images still travel to the model provider you configured.

**Community link** [LINUX DO](https://linux.do/)

## Install for ChatGPT desktop or Codex CLI

Paste this prompt into an agent with access to your Mac's terminal. [中文说明](README.md)

- **Local Codex projects in ChatGPT for Mac** can try the [experimental launcher](#try-a-local-codex-project-in-chatgpt-for-mac). Only inline images sent through the patched local Codex service qualify.
- **Codex CLI in a terminal** uses the regular Pixel Boomerang launcher. Signing in with ChatGPT works here too.

[ChatGPT desktop](https://help.openai.com/en/articles/20001276-moving-to-the-new-chatgpt-desktop-app) includes Chat, Work and Codex. Uploads from Chat, Work and cloud tasks are unverified. The app name alone doesn't tell you which service handles an image.

```text
Install Pixel Boomerang on my Mac to reduce the size of images sent by Codex.
Identify whether I use a local Codex project in ChatGPT desktop or Codex CLI in a terminal.
If the target is clear, proceed. If I only said ChatGPT, ask whether I use Chat, Work or Codex.
For Chat, Work or cloud tasks, explain that these paths are unverified and skip installation.

Run the steps in my Mac's terminal if you have access. Otherwise guide me one step at a time and wait for redacted output. Don't install in a cloud sandbox or ask for credentials.
Check for an Apple Silicon Mac. A fresh build needs at least 9 GiB free.
Clone https://github.com/tidego/pixel-boomerang.git into ~/.local/share/pixel-boomerang.
If it exists, check the origin and keep local edits. If main is clean, update it with git pull --ff-only.
Enter the checkout. Follow the README to review the build scripts and install missing dependencies. Avoid sudo. Preserve my codex command, account and settings.
Reuse an existing npm installation of @openai/codex. For a desktop-only setup without a global CLI, use the README's private npm prefix.
If ./boomerang status reports an older encoder, follow the README to move the matching runtime to a backup first.
Run these commands to build and enable automatic rebuilds after npm Codex updates. Wait for completion.
./boomerang build && ./boomerang auto on && ./boomerang status
Check for Ready for ./boomerang run, Image mode: stable WebP and Automatic builds: on.
Check ./boomerang run --version. If a step fails, show the reason and stop.

For the terminal, give me commands to start, resume a session and switch back to the official CLI.
For local Codex projects in ChatGPT desktop, run ./boomerang desktop check && ./boomerang desktop verify.
Report the bundled and patched versions and test results. Leave the app bundle and global environment intact. Never force-quit the app.
Tell me to save my work, quit ChatGPT fully, then run ./boomerang desktop run from this checkout.
To revert, quit and reopen from the original icon. Distinguish server checks from an actual chat upload.
```

## Try a local Codex project in ChatGPT for Mac

**Experimental, Apple Silicon Macs only.** Install ChatGPT at `/Applications/ChatGPT.app`. If you already use npm Codex, follow the prompt above or the [manual instructions](#manual-installation).

**If you only have ChatGPT**, install the official Codex package under a private npm prefix. Prepare the [build tools](#manual-installation), clone the repository and run this in the checkout. The explicit prefix keeps the package inside the project and leaves your usual commands intact. If that directory already exists, verify its origin and version and skip the install command.

```sh
npm install --global --prefix "$PWD/.state/desktop-npm" --ignore-scripts --no-audit --no-fund @openai/codex@0.179.0
export BOOMERANG_NPM_ROOT="$PWD/.state/desktop-npm/lib/node_modules"
./boomerang build && ./boomerang status
```

The export applies to this terminal session. Later, `desktop` commands find the private package automatically. Update that package manually and repeat the export and build commands after an update.

**Check the local service.** Run these commands from the checkout. ChatGPT can stay open.

```sh
./boomerang desktop check
./boomerang desktop verify
```

`check` verifies the app signature, runtime files and startup configuration of both local servers. `verify` sends synthetic images to a loopback server in temporary test environments. Downloading the test dependencies requires a network connection. Neither command opens the desktop window or sends your chats.

After both checks pass, save your work and quit ChatGPT with ⌘Q. Run the following command, select **Codex** and open a project on this Mac.

```sh
~/.local/share/pixel-boomerang/boomerang desktop run
```

The [launcher](src/desktop.py) sets `CODEX_CLI_PATH` and image settings for this launch only. It leaves the original app, signature and global environment intact. It won't terminate an existing session. The message `patched Codex child` confirms the app started a patched process. Whether it handles a particular attachment depends on the task and the input type. File IDs and external URLs pass through unchanged.

**To revert**, quit with ⌘Q and open ChatGPT from the original icon. Repeat the checks after app or npm updates. The runtime override has no documented compatibility guarantee. Users have reported [issues with browser and computer use on custom builds](https://github.com/openai/codex/issues/34583).

**Local service test.** We compared the Codex 0.178.0-alpha.5 bundled with ChatGPT 26.1212.21740 against patched Codex 0.179.0. The [probe](tests/desktop_probe.py) used the [app-server protocol](https://developers.openai.com/codex/app-server/) to send one local PNG, one inline PNG and a text-only message. The WebSocket requests included 1, 1 and 0 images respectively. The first image dropped from 4,918,238 to 1,226,907 bytes, down 75.05%. On HTTP replay, each image matched its first send. An end-to-end upload through the desktop window remains unverified.

## Several screenshots in one task

Ask Codex to inspect three screenshots in sequence. The first image gets its encoding when it first reaches the model. Adding the second and third screenshots leaves that choice alone. Each decision depends on the image itself.

| What Codex sends | Default behavior |
| --- | --- |
| A new attachment or tool result | Try lossless WebP first. If the best data URL is still over 128 KiB and the image is opaque, also try quality 85 WebP |
| Ordinary WebSocket delta | Encode only the new items that Codex sends. Leave past images out of the delta |
| HTTP replay, WebSocket reconnect or restored conversation | Apply the same rules to the same originals, keeping the image parts and recall references stable |
| A file saved to disk but never shown to the model | Leave it alone. The patch does not scan the working directory |

Each conversion must save more than 384 bytes of the inline data URL. The patch preserves display dimensions and only tries lossless encoding for transparent images. **128 KiB is the threshold for trying lossy encoding.** There is no hard cap on a single image or a request. Large histories can still exceed a proxy limit.

### How does this affect the KV cache?

The older policy adjusted previews as the history grew. Adding another screenshot could change an earlier one. The default policy now keeps that part of the prompt stable from the start. [OpenAI's prompt caching guide](https://developers.openai.com/api/docs/guides/prompt-caching) explains that reuse depends on matching the rendered prefix, which includes instructions, tools and other inputs.

Switching from the official CLI or the older policy can change existing image parts once. When switching between WebSocket and HTTP, the OpenAI API's `image.context_compression` setting for tool images can also affect cache reuse. The patch leaves that setting alone. The local tests below compare image parts, detail settings and recall text. They cannot measure server-side cache hits.

### What if the model needs to read small text?

Lossy WebP can blur details. The patch adds a `codex-history://` reference next to each lossy image. The model can use that exact reference as the path to `view_image` to request the original. Recalled originals add bytes to that request and to subsequent full replays. Lossless conversions need no extra text.

Only the outbound copy changes. The original is the version Codex saved after its own image preparation. Lookups only search the active history of this conversation. They work without the source file or a file service. Once compaction removes the image, reopen the file or attach it again.

## Local measurements

**Across 12 sessions with 96 generated images, P90 full replay size fell from 16.13 MiB to 3.53 MiB, a 78.13% reduction.** Each session started with one attachment followed by seven WebSocket deltas with tool images. After deleting the test files, we restored each conversation over WebSocket and HTTP. All 96 image parts, detail settings and adjacent references matched the first send in the patched CLI.

| Multi-image test | Official | Legacy previews | Stable WebP |
| --- | ---: | ---: | ---: |
| Median full replay size | 2.90 MiB | 1.23 MiB | 0.73 MiB |
| P90 full replay size | 16.13 MiB | 1.26 MiB | 3.53 MiB |
| Image slots changed on replay | 0 / 96 | 60 / 96 | 0 / 96 |
| Sessions above 10 MiB | 2 / 12 | 0 / 12 | 0 / 12 |
| Six-digit fields read correctly by OCR on replay | 478 / 480 | 435 / 480 | 478 / 480 |
| Color dots classified correctly on replay | 768 / 768 | 734 / 768 | 768 / 768 |

Stable WebP had the smallest median and retained display dimensions across all 96 images. The legacy policy resized previews under a 1.5 MiB history budget, which gave it a lower P90 on large textured inputs.

We used the larger decoded JSON size of the two transports per session and took the 11th of the 12 sorted sizes for P90. The 10 MiB threshold is specific to this test. The fixtures cover terminals, forms, dashboards, diagrams, editors and synthetic textures. The patched CLI used lossless WebP for 60 images, lossy WebP for 36 and the original encoding for 0. OCR and color checks measure only these visual tasks.

**Encoding takes time.** Median processing time for eight images was 758 ms on a cold start and 3 ms with in-process reuse. These times cover only the native image module.

| Separate fixture | Official bytes | Stable WebP bytes | Reduction |
| --- | ---: | ---: | ---: |
| Image data in 12 synthetic terminal screenshots | 3,484,580 | 447,072 | 87.17% |
| First send of a 1280 × 960 noise image | 4,918,238 | 1,226,907 | 75.05% |
| Full WebSocket message after reconnecting | 4,959,988 | 1,268,992 | 74.42% |
| Request body after falling back to HTTP | 4,959,910 | 1,268,914 | 74.42% |

The screenshot test runs the production Rust module. Reconnect and fallback measurements are medians of 10 paired CLI runs each on a loopback server. Image sizes count inline data URLs. Message sizes count decoded JSON at the receiver. A separate test deleted the test image and alternated transports for 10 restarts. Returning to the official CLI recovered the original bytes.

The tests used npm-installed Codex CLI 0.179.0 on an Apple Silicon Mac with no remote inference. Actual network traffic, reconnect rates, model accuracy, server cache hits and end-to-end latency require separate measurement.

[Multi-image data](docs/holdout.json) · [Evaluation](tests/holdout.py) · [Reconnect data](docs/benchmark.json) · [Benchmark](tests/benchmark.py) · [Repeated resumes](tests/stability.py)

## Manual installation

You need Xcode Command Line Tools, Git, CMake, Node.js, npm, Python 3.14 and [uv](https://docs.astral.sh/uv/). The instructions below assume a global npm installation of `@openai/codex`. Desktop-only users can use the private npm prefix above. The builder targets Apple Silicon Macs. Desktop testing covers the local app-server protocol. Editor extensions and remote daemons are unverified.

The first build downloads source code, the Rust toolchain, libwebp and other dependencies, then compiles and tests locally. Allow at least 9 GiB of free space and tens of minutes. The disk requirement also applies to rebuilds after updates.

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
| Use the legacy policy with a 3 MiB budget for one run | `CODEX_IMAGE_MODE=legacy CODEX_HISTORY_IMAGE_KIB=3072 ~/.local/share/pixel-boomerang/boomerang run` |
| Use the official CLI and skip automatic rebuilds once | `CODEX_HISTORY_IMAGE_KIB=0 ~/.local/share/pixel-boomerang/boomerang run` |
| Check the version, checksums and last build | `~/.local/share/pixel-boomerang/boomerang status` |

The default is `CODEX_IMAGE_MODE=webp`. Positive budgets only affect `legacy` mode. Use `CODEX_HISTORY_IMAGE_KIB=0` to select the official CLI in either mode.

## After a Codex update

Manual installation leaves automatic rebuilds off. The installation prompt opts into rebuilds after npm updates. Updating the desktop app alone does not trigger a rebuild. Run the following commands from the Pixel Boomerang checkout.

```sh
./boomerang auto on
```

A successful built-in npm update from the patched CLI requests a background rebuild. After an external update, the next `./boomerang run` checks the installed version. The patch never upgrades Codex on its own, changes your shell profile or installs a scheduled task.

While a matching build is unavailable, the launcher uses the current npm CLI. Once the new build passes verification, it takes effect on the next launch. Running processes keep their current binary.

- **Disable automatic rebuilds** with `./boomerang auto off`. To skip a single rebuild, use `CODEX_MEDIA_AUTO_PATCH=0 ./boomerang run`.
- **Build failure.** Check `.state/build.log`. Only one build can run at a time. Automatic retries for a failed version pause for six hours. Use `./boomerang build` to retry manually.
- **Source changes.** A `Patch context changed or ambiguous` error calls for a review of the upstream changes. Support for later stable versions depends on their package layout and interfaces.
- **Upgrading an older patch.** If `./boomerang status` reports `The local runtime predates the current image encoder`, move the entire matching `runtime/<version>` directory to an unused backup location outside the checkout, then run `./boomerang build`. Pulling source changes alone leaves the compiled binary in place.
- **Failed runtime verification.** Inspect `runtime/<version>` and move the affected directory aside before rebuilding. The launcher refuses to overwrite it.

## Implementation and testing

The [Python launcher](src/runner.py) selects the runtime for the installed global npm version. [Source checks](src/upstream.py) cross-check npm provenance, package integrity, release workflow, Git tag and commit. They do not independently verify the Sigstore signature chain. The [baseline manifest](src/release.json) pins the [Codex 0.178.0 source](https://github.com/openai/codex/tree/1009efd55b938f3e7c7e04d2ca19e4e54b2d389d). The tests above used the [Codex 0.179.0 source](https://github.com/openai/codex/tree/def35dcf1e9d26e96d542cbe87d9db15d088cb6b).

The [patcher](src/apply.py) requires an exact, unique match for each hunk. The [build script](bin/build.sh) uses locked dependencies. [Runtime checks](src/runtime.py) compare the official helpers and resources for the same version. Only a tested candidate moves into `runtime/<version>`. The [update hook](src/main.patch) checks the opt-in after a successful built-in npm update.

The [client](src/client.patch) decides which items to send before the [WebP encoder](src/stable_webp.rs) runs. It processes inline PNG, JPEG and WebP images from user messages and tool results. Animations, decoding failures, images over 10.24 megapixels and data URLs over 32 MiB stay unchanged. Encoded results live in memory only, up to 128 entries and 64 MiB. A new process encodes again, with up to three images processed at a time. The first pass costs CPU time.

The [codec build](bin/build-webp.sh) checks the SHA-256 of libwebp 1.6.0 and links it statically. The [legacy policy](src/replay_images.rs) leaves the first send unchanged and reduces historical images on replay. Its soft budget defaults to 1536 KiB and accepts 128 to 32768 KiB. Previews can change as the history grows.

Building runs upstream and dependency code. A temporary home and a reduced environment isolate configuration. They do not provide an OS sandbox. The tests use synthetic images and loopback servers. Provisioning test dependencies requires internet access but no model key. During normal use, images still go to your configured model provider. Remove account information, conversations and images from issue reports.

```sh
./boomerang verify
./boomerang benchmark 10
```

Install Tesseract with English data and run `./boomerang holdout` for the optional 96-image evaluation. It uses the system Menlo font and verifies the generated inputs against a fixed digest.

After editing Rust code or patches, use a fresh checkout for `./boomerang build`. Both `build` and `verify` reuse an existing verified runtime for the installed version.

## License

[Apache License 2.0](LICENSE). Includes modifications to [OpenAI Codex](https://github.com/openai/codex) and preserves the upstream [NOTICE](NOTICE). Pixel Boomerang is an independent third-party source patch unaffiliated with OpenAI.
