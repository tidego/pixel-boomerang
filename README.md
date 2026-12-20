# Pixel Boomerang 像素回旋镖

在 Codex CLI 里，你只发了一句“继续”，却反复看到 `Reconnecting`，消息一直发不出去。

Codex 有时会把之前看过的截图和新消息一起发送。几张大图就能让请求体超过 10 MB。如果服务端或代理因请求过大而断开连接，Codex 重连后再发同一批截图，请求仍会超限。

**Pixel Boomerang 通过压缩重发的旧图来减小请求体。** 旧图合计超过预算时，补丁会尝试改发更小的预览图。新图照常发送。模型需要看清细节时，可以单独取回会话里的原图。

**友情链接**　[LINUX DO 社区](https://linux.do/)

## 让 Agent 一键安装

把下面的提示词复制给能操作本机终端的 Agent。 [English](README.en.md)

```text
请给我的 Codex CLI 安装 Pixel Boomerang，并开启升级后自动重建。
从 https://github.com/tidego/pixel-boomerang.git 克隆到 ~/.local/share/pixel-boomerang。
目录已存在时先核对来源，保留本地改动。按 README 检查系统和磁盘空间。
检查构建脚本，用现有包管理器补齐构建依赖。勿用 sudo，保留原 codex 命令和配置。
进入仓库，等待以下命令完成。
./boomerang build && ./boomerang auto on && ./boomerang status
确认状态包含 Ready for ./boomerang run 和 Automatic builds: on。
用 ./boomerang run --version 核对版本。未就绪时请说明原因。
完成后给我可直接复制的启动、恢复会话和切回官方版的命令。
```

这段提示词会让 Agent 在本机编译补丁，并开启 Codex 升级后的自动重建。已验证的环境是 **Apple Silicon Mac、npm 全局安装的 Codex CLI 0.178.0**。首次构建至少需要 9 GiB 可用空间。手动安装时可以保持自动重建关闭。

## 同一轮任务里也能压缩旧图

你让 Codex 依次查看三张截图。它看完第一张，再调用工具看第二张，接着看第三张。第三张首次发给模型时，如果请求还带着前两张，Pixel Boomerang 就会检查前两张的总大小。**整个过程可以发生在你发出一条指令之后，无需断线或恢复会话。**

| 这次请求里的图片 | 补丁怎么处理 |
| --- | --- |
| 前两张已经看过的截图 | 合计超过默认预算 1.5 MiB 时，尝试换成较小的预览 |
| 刚读到的第三张截图 | 首次发送沿用 Codex 的图片处理流程 |
| 工具只保存到磁盘、没有发给模型的图片 | 保留文件原样，补丁不会扫描工作目录 |

**最近两张历史图享有更高的预算优先级。** 程序按图片顺序分配空间，没有“等两轮再压缩”的限制。刚看过的大图在下一次重发时就能缩小。一张小图即使隔了很多轮，只要本次历史图片总量仍在预算内，就会保持原样。

### 什么情况下会重发

HTTP 请求、WebSocket 全量重发和连接预热后带回的历史都适用。这些请求既会出现在连续调用工具的过程中，也会出现在断线重连或恢复会话时。普通 WebSocket 增量请求直接沿用官方流程。

补丁用最近一次识别到的模型输出划分新旧图片。模型发起工具调用也算一次输出。刚刚并行返回、还没交给模型的多张图片都会保留首次发送的细节。

### 需要看清小字时怎么办

每张预览旁都有一个 `codex-history://` 编号。模型需要细节时，可以调用 `view_image`，按编号单独取回那张图。每次取回都会重新发送这张图。

补丁只改这次发出的请求副本。磁盘文件和本地会话记录保持原样。这里的“原图”指 Codex 首次处理后保存在会话里的版本。编号仅在当前会话的有效历史中可用。上下文整理移除图片后，需要重新读文件或上传附件。

## 本地实测

12 张模拟终端截图一起重发时，图片数据从 **3.48 MB 降到 1.39 MB，减少 60.01%**。只重发其中一张时，图片低于预算，字节完全相同。

| 测试场景 | 处理前（字节） | 处理后（字节） | 减少 |
| --- | ---: | ---: | ---: |
| 单张模拟终端截图 | 284,134 | 284,134 | 0% |
| 12 张模拟终端截图 | 3,484,580 | 1,393,348 | 60.01% |
| 噪声图首次发送 | 4,918,238 | 4,918,238 | 0% |
| 同一张噪声图在重连时重发 | 4,918,238 | 98,655 | 97.99% |
| WebSocket 重连后的整条消息 | 4,959,962 | 140,714 | 97.16% |
| 切换到 HTTP 后的整个请求体 | 4,959,884 | 140,636 | 97.16% |

截图测试直接调用补丁里的 Rust 模块。重连和 HTTP 回退测试让官方版与补丁版连接同一台本地模拟服务器，每种场景各跑 10 组配对测试，表中列出中位数。噪声图首次发送的 SHA-256 一致，重发时从 1280 × 960 的 PNG 缩成了 460 × 345 的 JPEG，细节会有损失。

图片按内嵌数据地址的字节数统计。整条消息按接收端解码后的 JSON 大小统计，包含取图提示。实际网络流量、断线率、模型用量和费用需要单独测量。

我们还删除了测试源文件，交替通过 HTTP 和 WebSocket 恢复同一会话 10 次。每次都得到了相同的预览和编号。最后切回官方版，取回的图片与首次发送时逐字节一致。

[完整测试数据](docs/benchmark.json)　[复测代码](tests/benchmark.py)　[连续恢复测试](tests/stability.py)

## 手动安装

准备好 Xcode 命令行工具、Git、Node.js、npm、Python 3.14、[uv](https://docs.astral.sh/uv/) 和通过 npm 全局安装的 `@openai/codex`。测试机也安装了 CMake。构建器支持 Apple Silicon Mac，桌面应用、编辑器插件和远端守护进程未验证。

首次构建会联网下载源码、Rust 工具链和依赖。测试机运行 Cargo 构建用了 31 分 47 秒，工具链安装和测试时间另计。临时目录清理后，本机程序和资源约占 412 MiB。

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
| 本次把图片预算调到 3 MiB | `CODEX_HISTORY_IMAGE_KIB=3072 ~/.local/share/pixel-boomerang/boomerang run` |
| 本次使用官方版并跳过自动重建 | `CODEX_HISTORY_IMAGE_KIB=0 ~/.local/share/pixel-boomerang/boomerang run` |
| 检查版本、校验值和上次构建结果 | `~/.local/share/pixel-boomerang/boomerang status` |

## Codex 升级后

手动安装默认关闭自动重建。开头的 Agent 提示词会明确开启它。以下命令均在 Pixel Boomerang 仓库目录中执行。

```sh
./boomerang auto on
```

通过补丁版内置的 npm 更新功能升级成功后，程序会请求后台重建。如果通过其他方式升级，下次运行 `./boomerang run` 时会检查新版本。补丁不会自行升级 Codex、修改 shell 配置或添加定时任务。

新版本通过测试前，启动器先使用当前 npm 官方版。验证通过后，下次启动切换到补丁版。已经运行的进程保持原状。

- 要**关闭自动重建**，执行 `./boomerang auto off`。只跳过一次可用 `CODEX_MEDIA_AUTO_PATCH=0 ./boomerang run`。
- **后台构建失败**时，检查 `.state/build.log`。同一时间只运行一次构建。同一版本失败后，六小时内跳过自动重试。手动运行 `./boomerang build` 可立即重试。
- **上游代码变化**后，如果日志出现 `Patch context changed or ambiguous`，需要重新审查上游源码。后续稳定版能否兼容取决于发布结构和程序接口。
- **已有程序校验失败**时，检查对应的 `runtime/<版本>`，确认后将该目录移到别处再构建。启动器不会覆盖已有程序。

## 实现与验证

[Python 启动器](src/runner.py) 根据全局 npm 版本选择本机程序。[源码检查](src/upstream.py) 会交叉核对 npm 发布来源声明、包摘要、工作流、Git 标签和提交。它没有独立验证 Sigstore 签名链。[基线清单](src/release.json) 对应 [Codex 0.178.0 源码](https://github.com/openai/codex/tree/1009efd55b938f3e7c7e04d2ca19e4e54b2d389d)。

[补丁程序](src/apply.py) 要求每段原始上下文恰好匹配一次。[构建脚本](bin/build.sh) 使用锁定的依赖编译，[发布前检查](src/runtime.py) 会核对同版本的官方辅助程序和资源。候选程序通过测试后才进入 `runtime/<版本>`。[更新入口](src/main.patch) 负责在内置 npm 更新成功后检查自动重建开关。

[请求处理](src/client.patch) 先决定这次要发送哪些历史。[图片模块](src/replay_images.rs) 统计用户消息和工具结果里的内嵌 PNG、JPEG、WebP 图片。默认预算为 1536 KiB，可设为 128 至 32768 KiB。最近两张历史图的权重为 4，更早的用户附图为 2，更早的工具图片为 1。

预算是软目标。透明图用 PNG 预览，普通图用 JPEG。动图、尺寸超限、解码失败或缩小收益很低的图片保留原样。预览缓存只在进程内保留，最多 128 项。[按编号取图](src/view_image.patch) 仅查询当前会话，不读取外部文件或访问网络。

构建会执行上游及其依赖的代码。临时主目录和精简的环境变量用于隔离配置，不提供系统沙箱。测试使用合成图片和本机回环地址，安装测试依赖需要联网，无需模型密钥。日常使用时，图片仍会发给你配置的模型服务。提交问题前请去除账号信息、会话内容和图片。

```sh
./boomerang verify
./boomerang benchmark 10
```

修改 Rust 模块或补丁后，请在全新克隆的仓库中运行 `./boomerang build`。同版本已有通过校验的程序时，`build` 会复用它，`verify` 也会测试这份已有程序。

## 许可

[Apache License 2.0](LICENSE)。本项目保留了 [OpenAI Codex](https://github.com/openai/codex) 的 [NOTICE](NOTICE)。Pixel Boomerang 是独立的第三方源码补丁，与 OpenAI 无隶属关系。
