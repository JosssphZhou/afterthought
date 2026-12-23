<p align="center">
  <a href="https://github.com/JosssphZhou/afterthought"><img src="assets/logo-dark.png" width="100%" alt="Afterthought 为编码智能体提供本地记忆"></a>
</p>

<h3 align="center">复制这段话，发给你的编码智能体</h3>

```text
从 https://github.com/JosssphZhou/afterthought 安装 Afterthought。
请使用独立的 Python 虚拟环境，运行 afterthought demo，保留我现有的智能体设置。
```

<p align="center"><sub>需要 macOS 或 Linux 和 Python 3.11 或更高版本。离线演示只用虚构数据，无需模型或 API 密钥。</sub></p>

<!-- badges:start -->
<p align="center">
  <a href="https://github.com/JosssphZhou/afterthought/stargazers"><img src="https://img.shields.io/github/stars/JosssphZhou/afterthought" alt="GitHub stars"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-blue" alt="Python 3.11+"></a>
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux-lightgrey" alt="macOS 和 Linux">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT 许可协议"></a>
</p>
<!-- badges:end -->

<p align="center">
  <a href="README.md">English</a> | 简体中文<br>
  <a href="examples/README.md">钩子接入</a> | <a href="docs/plugins.md">插件</a> | <a href="docs/privacy.md">隐私</a>
</p>

<p align="center">
  <strong>如果 Afterthought 帮你少排查了一次老问题，请点击 ★ Star 支持这个项目。</strong>
</p>

## Afterthought 是什么

Afterthought 是一个在本机后台运行的开源工具，能帮编码智能体记住上次工作时的发现。比如，你上周查到应用重启后缓存键会变化。这次同一个问题又出现了，智能体还没开始逐行排查，就能在提问时看到上次的结论。

你来选择它可以读取的 Markdown 笔记、Git 提交和对话记录。Afterthought 趁你空闲时在本机整理简报。下次提到相关话题，钩子最多补充四条线索，总计不超过 600 个字符。这个过程不调用模型，也不弹窗。

<p align="center">
  <a href="assets/demo.svg"><img src="assets/demo.svg" width="100%" alt="离线演示。两次缓存排查和一个值得回访的离线地图方案只提醒一次，重复提问时不再注入。"></a>
</p>

## 为什么用 Afterthought

<p align="center">
  <img src="assets/why-repeat.zh-CN.svg" width="32%" alt="相隔六天，两次独立排查同一个缓存问题">
  <img src="assets/why-revisit.zh-CN.svg" width="32%" alt="签名瓦片包已经可用，可以重新考虑搁置的离线地图方案">
  <img src="assets/why-premise.zh-CN.svg" width="32%" alt="账户只有读取权限，与计划需要的写入权限不符">
</p>

- **接着上次的发现往下查。** 两次独立排查同一问题时，智能体可以先看上次查到了什么。同一件事转述多次只算一次，标记解决后就不再提醒。
- **条件变了，再回头看旧方案。** 离线地图因为缺少签名瓦片包而搁置。后来一条笔记说瓦片包已经可用，Afterthought 就能提醒你重新评估。是否继续由你决定。
- **动手前先核对关键前提。** 计划需要写入权限，最近的记录却显示账户只能读取，智能体就会看到核实建议。忽略一次可让该话题安静两小时，标记解决后则会一直暂停，直到你主动重新开启。

## 怎么用

### 安装 Afterthought，试着提问

1. **用独立的虚拟环境安装。** 把下面这段话发给 Claude Code、Codex 等编码智能体。

   ```text
   从 https://github.com/JosssphZhou/afterthought 安装 Afterthought。
   请使用独立的 Python 虚拟环境，运行 afterthought demo，保留我现有的智能体设置。
   ```

   也可以在新的工作目录里自行执行以下命令。

   ```sh
   git clone https://github.com/JosssphZhou/afterthought.git
   cd afterthought
   python3 -m venv ../afterthought-env
   . ../afterthought-env/bin/activate
   python3 -m pip install .
   afterthought demo
   ```

   已经有源码的话，在仓库根目录运行 `python3 -B -m afterthought demo` 即可，只需 Python 标准库。演示回放横跨十二天的四条记录，退出时会清理临时状态。

2. **记下一条决定。** 保持虚拟环境启用，在仓库根目录继续操作。下面的命令会创建两个临时目录，一个放示例笔记，一个存放 Afterthought 的状态。

   ```sh
   state="$(mktemp -d)"
   notes="$(mktemp -d)"
   printf '%s\n' '[decision] tile cache | Include the region in every key.' > "$notes/map.md"
   afterthought --state-dir "$state" watch --once --markdown "$notes"
   afterthought --state-dir "$state" brief --topic 'tile cache'
   ```

3. **把同一个问题问两次。** 下面的命令使用通用钩子和示例会话，最后一行通知后台程序本轮对话已结束。

   ```sh
   afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
   afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
   afterthought --state-dir "$state" hook generic < examples/generic.stop.json
   ```

   第一次返回的内容包含 “Include the region in every key.”，意思是每个缓存键都要包含地区标识。第二次返回 `{}`，因为这条决定已经交给了当前会话。

要接入自己的智能体，请查看 [Claude Code、Codex、Antigravity CLI 或通用命令行接入示例](examples/README.md)。先选一个可信的文件夹。在单独的终端运行 `watch`，去掉 `--once` 即可持续采集。钩子与后台程序要使用相同的状态目录和项目名。

<details>
<summary>环境要求、配置、更新方法与工作原理</summary>

| 项目 | 要求或默认设置 |
| --- | --- |
| 运行环境 | macOS 或 Linux，Python 3.11 或更高版本。运行时只用标准库。克隆仓库、读取 Git 活动和扫描提交历史需要 Git。 |
| 数据源 | 用 `--markdown`、`--git` 或 `--jsonl` 指定目录或文件，用 `--project` 区分项目。 |
| 本机状态 | 优先使用 `--state-dir` 指定的目录，默认使用 `$XDG_STATE_HOME/afterthought` 或 `~/.local/state/afterthought`。SQLite 存储脱敏摘录，数据库未加密。不同保密范围请分开存放。 |
| 提醒时机 | 设置 `--presence-file` 后，探针返回 `free` 才会交付简报。用 `afterthought pause` 暂停采集和交付，用 `afterthought resume` 恢复。 |
| 可选模型 | 用 `AFTERTHOUGHT_LLM_BASE_URL` 和 `AFTERTHOUGHT_LLM_MODEL` 指定本机兼容 OpenAI 的接口和模型。用 `--extract` 或 `--denoise` 启用。可将 `AFTERTHOUGHT_LLM_DOWNTIME` 设为本地时间段，如 `23:30-06:00`，期间暂停模型请求。 |

```mermaid
flowchart LR
  A["笔记、Git、对话记录"] --> B[("本机 SQLite")]
  B --> C["重复排查、回访、前提检查"]
  C --> D["反馈与降噪"]
  D --> E["预先生成的简报"]
  E --> F["提问前钩子"]
  G["忙闲探针"] -.-> F
  H["外部简报"] --> F
  F --> I["编码智能体"]
```

- **编写插件。** 实现 `EventSourceProvider` 接入数据源，`PresenceProbe` 判断时机，`DigestDropProvider` 读取其他程序生成的简报。详见[插件指南](docs/plugins.md)。
- **了解提醒原因。** 使用日常状态目录时，运行 `afterthought explain` 查看依据，用 `afterthought feedback ignore "tile cache"` 暂时忽略该话题。详见[线索和反馈](docs/signals.md)。
- **更新源码安装的版本。** 停止后台程序并备份状态，运行 `git pull --ff-only` 拉取更新。在原虚拟环境中运行 `python3 -m pip install .`，再启动后台程序。

</details>

- **本地隐私。** 交给智能体的笔记可能进入模型请求和会话历史。接入真实数据前，请先了解[本地存储和撤销来源](docs/privacy.md)。
- **本机推理。** Ollama、llama.cpp、vLLM 和 MLX LM 的接入方法见[配置模型与停机时段](docs/denoising.md)。

## 社区

- **提问与交流。** 欢迎在 [GitHub Issues](https://github.com/JosssphZhou/afterthought/issues) 分享使用场景。
- **反馈问题。** [提交问题](https://github.com/JosssphZhou/afterthought/issues/new)时，附上 Python 版本和可复现的简短虚构示例。请勿上传私人对话和凭据。
- **参与贡献。** 提交[拉取请求](https://github.com/JosssphZhou/afterthought/pulls)前，请运行 `python3 -B -m unittest discover` 和 `python3 -B scripts/privacy_scan.py`。

<br>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo-light.svg" width="164" alt="Afterthought">
  </picture>
</p>

<p align="center"><sub>Copyright (c) 2026 Afterthought contributors. 基于 <a href="LICENSE">MIT 许可协议</a> 开源。</sub></p>
