# Pixel Boomerang 像素回旋镖

**Pixel Boomerang 从第一次发送就压缩 Codex CLI 的截图，重发时保持图片内容一致。** 它能减小多图对话的请求体，也能避免补丁因为新图加入而反复改写旧图。模型需要看清细节时，可以单独取回原图。

你只发了一句“继续”，Codex 却反复显示 `Reconnecting`。一种原因是之前的截图又跟着消息一起上传，几张大图就能让请求超过 10 MB。代理或服务端若因请求超限断开连接，原样重试还会遇到同一限制。即使能发出去，上传大请求也要花时间。

这是独立的第三方源码补丁。图片在本机编码，无需单独上传到文件服务。正常使用时，图片仍随请求发送到你配置的模型服务。

**友情链接**　[LINUX DO 社区](https://linux.do/)

## 给 ChatGPT 桌面客户端和 Codex CLI 的安装提示词

把下面这段话复制给能操作 Mac 终端的 Agent。 [English](README.en.md)

- **ChatGPT 桌面客户端里的 Codex 本机项目**可以试用[单次启动](#在-chatgpt-桌面客户端里试用)。补丁只处理经过本地 Codex 服务的内嵌图片。
- **终端里的 Codex CLI** 直接使用补丁启动器。用 ChatGPT 账号登录也适用。

[新版 ChatGPT 桌面客户端](https://help.openai.com/en/articles/20001276-moving-to-the-new-chatgpt-desktop-app)里有 Chat、Work 和 Codex。普通 Chat、Work 和云端任务的附件上传路径尚未验证。只看到应用名，无法判断图片是否经过补丁。

```text
请在我的 Mac 上安装 Pixel Boomerang，减少 Codex 发送的图片数据。
先确认目标是 ChatGPT 桌面客户端里的 Codex 本机项目，还是终端里的 Codex CLI。
入口已明确就直接继续。如果我只说了 ChatGPT，先问我用的是 Chat、Work 还是 Codex。
普通 Chat、Work 和云端任务尚未验证。若我用的是这些入口，请说明限制，跳过安装。

能操作我的 Mac 终端就直接执行。否则分步给我命令，等我提供脱敏输出。不要在云端代装或索要凭据。
确认是 Apple Silicon Mac，全新构建至少需要 9 GiB 可用空间。
从 https://github.com/tidego/pixel-boomerang.git 克隆到 ~/.local/share/pixel-boomerang。
目录已存在时先核对来源，保留本地改动。仅在 main 分支干净时用 git pull --ff-only 更新。
进入仓库，按 README 检查构建脚本并补齐依赖。勿用 sudo，保留原 codex 命令、账号和配置。
复用已有的 npm 版 @openai/codex。只用桌面端且没有全局安装时，按 README 的独立目录方案准备运行时。
若 ./boomerang status 明确提示旧编码器，按 README 先备份并移走对应的旧程序目录。
执行以下命令，开启 npm 版 Codex 升级后自动重建，等待完成。
./boomerang build && ./boomerang auto on && ./boomerang status
确认状态包含 Ready for ./boomerang run、Image mode: stable WebP 和 Automatic builds: on。
用 ./boomerang run --version 核对版本。任何一步失败就说明原因，别声称已启用。

如果我用终端，给我启动、恢复会话和切回官方版的命令。
如果我用桌面端的 Codex 本机项目，继续执行 ./boomerang desktop check && ./boomerang desktop verify。
报告内置版和补丁版的版本及测试结果。保留原应用包，不改全局环境，不强退客户端。
告诉我先保存工作并完全退出 ChatGPT，再从仓库运行 ./boomerang desktop run。
退出后从原图标打开即可恢复原启动方式。请分开报告本地服务测试和实际聊天窗口的验证情况。
```

## 在 ChatGPT 桌面客户端里试用

**实验功能，限 Apple Silicon Mac。** 客户端应位于 `/Applications/ChatGPT.app`。已有 npm 版 Codex 时，先完成上面的安装或下方的[手动安装](#手动安装)。

**只装了 ChatGPT 的用户**可以把构建所需的 Codex 安装到独立目录。准备好[构建依赖](#手动安装)并克隆仓库后，在仓库目录执行以下命令。`--prefix` 将 npm 安装限制在项目内，保留系统原有的命令。若这个目录已经存在，核对来源和版本后跳过第一条命令。

```sh
npm install --global --prefix "$PWD/.state/desktop-npm" --ignore-scripts --no-audit --no-fund @openai/codex@0.179.0
export BOOMERANG_NPM_ROOT="$PWD/.state/desktop-npm/lib/node_modules"
./boomerang build && ./boomerang status
```

`export` 只在当前终端生效。以后打开新终端，`desktop` 命令会自动查找这个目录。独立安装的 npm 包需要自行更新，更新后重新执行上面的后两条命令。

**检查本地服务。** 在仓库目录执行下面两条命令，ChatGPT 可以保持打开。

```sh
./boomerang desktop check
./boomerang desktop verify
```

`check` 检查应用签名、补丁文件和两个本地服务的启动配置。`verify` 用临时目录、合成图片和本机模拟服务测试发图。安装测试依赖需要联网。两条命令都不会打开聊天窗口或发送你的聊天内容。

确认检查通过后，保存工作，按 ⌘Q 完全退出 ChatGPT。在终端执行下面的命令，再进入 **Codex** 打开本机项目。

```sh
~/.local/share/pixel-boomerang/boomerang desktop run
```

[启动器](src/desktop.py) 仅为这次启动设置 `CODEX_CLI_PATH` 和图片压缩参数。它保留原应用包、签名和全局环境，发现 ChatGPT 已在运行时不会强退。看到 `patched Codex child` 表示客户端启动了补丁进程。单条消息是否经过它，还取决于所选任务和附件的发送方式。文件 ID 和外部链接会原样通过。

**恢复原版**时，按 ⌘Q 退出，再从原图标打开。应用或 npm 版 Codex 更新后请重新检查。这个启动参数尚无稳定兼容承诺，已有用户报告[自定义版本影响浏览器和电脑操作](https://github.com/openai/codex/issues/34583)。

**本地服务实测**使用 ChatGPT 26.1212.21740 自带的 Codex 0.178.0-alpha.5 和补丁版 0.179.0。[复测脚本](tests/desktop_probe.py) 通过[本地服务接口](https://developers.openai.com/codex/app-server/)连续发送一张本地 PNG、一张内嵌 PNG 和一条纯文字。WebSocket 三次请求分别带了 1、1、0 张图。第一张图片数据从 4,918,238 字节降到 1,226,907 字节，减少 75.05%。HTTP 全量重发时，两张图都和各自首发的内容相同。真实桌面窗口的端到端上传效果尚未验证。

## 同一轮任务里连续看图

你让 Codex 依次看三张截图。第一张图第一次发出时，补丁就为它选好编码。读到第二张、第三张时，前面的图保持原来的编码和尺寸。每张图独立处理，先后顺序和历史图片总量都不会改变选择。

| 发送场景 | 默认处理 |
| --- | --- |
| 用户附图或工具刚返回的图片 | 先尝试无损 WebP。选出的图片数据仍大于 128 KiB 且完全不透明时，再比较质量 85 的有损 WebP |
| WebSocket 正常增量 | 只处理 Codex 本来就要发送的新内容，不补发旧图 |
| HTTP 全量请求、WebSocket 重连或恢复会话 | 对同一会话里的原始图片应用相同规则，沿用相同的图片内容和取图编号 |
| 工具只写到磁盘、未交给模型的图片 | 保持原样。补丁不扫描工作目录 |

补丁按内嵌图片地址的字节数比较大小。每次换编码都要节省超过 384 字节。补丁保留显示尺寸，透明图只尝试无损编码。**128 KiB 是尝试有损编码的门槛。** 这个策略没有给请求设置硬性上限，图片多时仍会超出代理的限制。

### 和 KV 缓存有什么关系

旧版根据历史图片总量调整预览，后面多一张图，前面的图也会跟着变。新版默认从首次发送就固定每张图的处理方式，避免这类变化。根据 [OpenAI 的提示缓存说明](https://developers.openai.com/api/docs/guides/prompt-caching)，模型需要匹配相同的上下文前缀才能复用缓存。工具定义、指令和其他输入也会影响匹配。

从官方版或旧版切换过来时，历史图片会按新规则重新处理一次。OpenAI API 在 WebSocket 和 HTTP 之间切换时，工具图片的上下文压缩设置 `image.context_compression` 也会影响缓存复用。补丁不改这个设置。下面的本地测试比较图片字段、细节设置和取图提示，无法测出服务端的 KV 缓存命中率。

### 需要看清小字时怎么办

有损 WebP 会损失细节。补丁在它旁边加上 `codex-history://` 编号，模型可以把完整编号作为 `view_image` 的路径，取回当前会话里的原图。取回的图片会增加这次请求和后续全量重发的大小。无损转换无需附加取图提示。

补丁只修改外发副本。这里的“原图”指 Codex 自身处理后保存在会话里的版本。取图只查当前会话的有效历史，无需读取源文件或访问文件服务。上下文整理移除图片后，需要重新读文件或上传附件。

## 本地实测

**96 张合成图片，分 12 个会话。完整重发的请求体 P90 从 16.13 MiB 降到 3.53 MiB，减少 78.13%。** 每个会话先发一张用户附图，再通过 7 次 WebSocket 增量请求发送工具图片。删除测试源文件后，分别用 WebSocket 和 HTTP 恢复会话。补丁版全部 96 张图的图片字段、细节设置和取图提示都与首发一致。

| 多图测试 | 官方版 | 旧版动态预览 | 固定 WebP |
| --- | ---: | ---: | ---: |
| 完整重发的请求体中位数 | 2.90 MiB | 1.23 MiB | 0.73 MiB |
| 完整重发的请求体 P90 | 16.13 MiB | 1.26 MiB | 3.53 MiB |
| 重发时图片字段有变化 | 0 / 96 | 60 / 96 | 0 / 96 |
| 请求体超过 10 MiB 的会话 | 2 / 12 | 0 / 12 | 0 / 12 |
| 重发后 OCR 完整读对的六位数 | 478 / 480 | 435 / 480 | 478 / 480 |
| 重发后正确分类的颜色点 | 768 / 768 | 734 / 768 | 768 / 768 |

固定 WebP 的请求体中位数最小，96 张图都保留了显示尺寸。遇到纹理复杂的大图，旧版按 1.5 MiB 的历史图片预算缩小预览，P90 更低。

每个会话取两种传输方式中较大的 JSON 字节数，排序后用第 11 个值计算 P90。10 MiB 是本次测试的观察线。样本覆盖终端、表单、仪表盘、流程图、编辑器和合成纹理图。补丁版有 60 张使用无损 WebP，36 张使用有损 WebP，0 张保留原编码。OCR 和颜色比对只能反映这些测试任务中的细节保留情况。

**首次编码要花时间。** 原生模块一次处理 8 张图的中位耗时为 758 毫秒。同一进程复用编码结果时为 3 毫秒。这里仅统计本地图片模块。

| 单独复测的场景 | 官方版（字节） | 固定 WebP（字节） | 减少 |
| --- | ---: | ---: | ---: |
| 12 张模拟终端截图的图片数据 | 3,484,580 | 447,072 | 87.17% |
| 1280 × 960 噪声图首次发送的图片数据 | 4,918,238 | 1,226,907 | 75.05% |
| WebSocket 重连后的整条消息 | 4,959,988 | 1,268,992 | 74.42% |
| 回退到 HTTP 后的请求体 | 4,959,910 | 1,268,914 | 74.42% |

截图测试调用原生模块。重连和回退测试用本机模拟服务对照官方版和补丁版，各跑 10 组，表中列出中位数。图片按内嵌数据地址计，整条消息按接收端解码后的 JSON 计。另一次连续恢复测试在删除源文件后交替恢复 10 次，切回官方版仍能逐字节取回原图。

实测环境为 Apple Silicon Mac、npm 全局安装的 Codex CLI 0.179.0。测试没有调用线上模型。实际网络流量、重连率、模型读图准确率、缓存命中率和端到端延迟仍需单独测量。

[多图数据](docs/holdout.json)　[多图复测](tests/holdout.py)　[重连数据](docs/benchmark.json)　[重连复测](tests/benchmark.py)　[连续恢复测试](tests/stability.py)

## 手动安装

准备好 Xcode 命令行工具、Git、CMake、Node.js、npm、Python 3.14 和 [uv](https://docs.astral.sh/uv/)。下方命令默认已通过 npm 全局安装 `@openai/codex`。只用桌面端时，可以选择上面的独立目录方案。构建器支持 Apple Silicon Mac。桌面端已经测试本地服务接口。编辑器插件和远端守护进程未验证。

首次构建需要联网下载源码、Rust 工具链、libwebp 和其他依赖，并在本机编译和测试。请预留至少 9 GiB 空间和数十分钟。升级 Codex 后重建也要满足空间要求。

在普通用户的终端中执行以下命令。已有该仓库时，直接进入已确认来源的仓库目录，运行最后两条命令。

```sh
mkdir -p "$HOME/.local/share" &&
git clone https://github.com/tidego/pixel-boomerang.git "$HOME/.local/share/pixel-boomerang" &&
cd "$HOME/.local/share/pixel-boomerang" &&
./boomerang build &&
./boomerang status
```

看到 `Ready for ./boomerang run (checksums match)` 后，进入你自己的项目目录，运行下面这条命令。

```sh
~/.local/share/pixel-boomerang/boomerang run
```

启动器会加上 `--no-daemon`，使用现有的 Codex 账号和配置。原来的 `codex` 命令保持不变。

| 用途 | 在工作目录里执行 |
| --- | --- |
| 恢复上次会话 | `~/.local/share/pixel-boomerang/boomerang run resume --last` |
| 本次切回旧版并把历史图片预算调到 3 MiB | `CODEX_IMAGE_MODE=legacy CODEX_HISTORY_IMAGE_KIB=3072 ~/.local/share/pixel-boomerang/boomerang run` |
| 本次使用官方版并跳过自动重建 | `CODEX_HISTORY_IMAGE_KIB=0 ~/.local/share/pixel-boomerang/boomerang run` |
| 检查版本、校验值和上次构建结果 | `~/.local/share/pixel-boomerang/boomerang status` |

默认使用 `CODEX_IMAGE_MODE=webp`。正数预算只调节 `legacy` 模式。两种模式都可以用 `CODEX_HISTORY_IMAGE_KIB=0` 临时切回官方版。

## Codex 升级后

手动安装默认关闭自动重建。开头的安装提示词会开启 npm 版 Codex 的自动重建。桌面应用自身的更新不会触发重建。以下命令均在 Pixel Boomerang 仓库目录中执行。

```sh
./boomerang auto on
```

通过补丁版内置的 npm 更新功能升级成功后，程序会请求后台重建。如果通过其他方式升级，下次运行 `./boomerang run` 时会检查新版本。补丁不会自行升级 Codex、修改 shell 配置或添加定时任务。

新版本通过测试前，启动器先使用当前 npm 官方版。验证通过后，下次启动切换到补丁版。已经运行的进程保持原状。

- 要**关闭自动重建**，执行 `./boomerang auto off`。只跳过一次可用 `CODEX_MEDIA_AUTO_PATCH=0 ./boomerang run`。
- **后台构建失败**时，检查 `.state/build.log`。同一时间只运行一次构建。同一版本失败后，六小时内跳过自动重试。手动运行 `./boomerang build` 可立即重试。
- **上游代码变化**后，如果日志出现 `Patch context changed or ambiguous`，需要重新审查上游源码。后续稳定版能否兼容取决于发布结构和程序接口。
- **从旧版补丁升级**时，如果 `./boomerang status` 显示 `The local runtime predates the current image encoder`，把对应的 `runtime/<版本>` 整个移到仓库外未占用的备份位置，再运行 `./boomerang build`。只更新仓库文件不会替换已编译的程序。
- **已有程序校验失败**时，检查对应的 `runtime/<版本>`，确认后将该目录移到别处再构建。启动器不会覆盖已有程序。

## 实现与验证

[Python 启动器](src/runner.py) 根据全局 npm 版本选择本机程序。[源码检查](src/upstream.py) 会交叉核对 npm 发布来源声明、包摘要、工作流、Git 标签和提交。它没有独立验证 Sigstore 签名链。[基线清单](src/release.json) 对应 [Codex 0.178.0 源码](https://github.com/openai/codex/tree/1009efd55b938f3e7c7e04d2ca19e4e54b2d389d)。本次实测使用 [Codex 0.179.0 源码](https://github.com/openai/codex/tree/def35dcf1e9d26e96d542cbe87d9db15d088cb6b)。

[补丁程序](src/apply.py) 要求每段原始上下文恰好匹配一次。[构建脚本](bin/build.sh) 使用锁定的依赖编译，[发布前检查](src/runtime.py) 会核对同版本的官方辅助程序和资源。候选程序通过测试后才进入 `runtime/<版本>`。[更新入口](src/main.patch) 负责在内置 npm 更新成功后检查自动重建开关。

[请求处理](src/client.patch) 在 Codex 决定发送增量还是完整历史后运行。[固定 WebP 编码](src/stable_webp.rs) 只处理用户消息和工具结果中的内嵌 PNG、JPEG 和 WebP。动图、无法解码的图片、超过 1024 万像素或内嵌地址超过 32 MiB 的图片保持原样。编码结果只缓存在进程内，最多 128 项、64 MiB。新进程需要重新编码，每批最多同时处理 3 张。首次编码有 CPU 开销。

[编码库构建脚本](bin/build-webp.sh) 校验 libwebp 1.6.0 的 SHA-256，再静态链接到本地程序。[旧版模式](src/replay_images.rs) 保留首次发送，重发时才按预算尝试缩小历史图片。默认预算为 1536 KiB，可设为 128 至 32768 KiB。它会随历史变化调整预览，适合优先限制重发体积的场景。

构建会执行上游及其依赖的代码。临时主目录和精简的环境变量用于隔离配置，不提供系统沙箱。测试使用合成图片和本机回环地址，安装测试依赖需要联网，无需模型密钥。日常使用时，图片仍会发给你配置的模型服务。提交问题前请去除账号信息、会话内容和图片。

```sh
./boomerang verify
./boomerang benchmark 10
```

另外安装 Tesseract 和英文识别数据后，可以用 `./boomerang holdout` 复测 96 张图。测试使用系统 Menlo 字体并核对样本摘要。

修改 Rust 模块或补丁后，请在全新克隆的仓库中运行 `./boomerang build`。同版本已有通过校验的程序时，`build` 会复用它，`verify` 也会测试这份已有程序。

## 许可

[Apache License 2.0](LICENSE)。本项目保留了 [OpenAI Codex](https://github.com/openai/codex) 的 [NOTICE](NOTICE)。Pixel Boomerang 是独立的第三方源码补丁，与 OpenAI 无隶属关系。
