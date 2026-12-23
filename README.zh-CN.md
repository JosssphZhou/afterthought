<p align="center">
  <a href="https://github.com/JosssphZhou/afterthought"><img src="assets/logo-dark.png" width="100%" alt="Afterthought 让 AI 编程工具记住之前查出的结论"></a>
</p>

<h3 align="center">复制这段话，发给 Claude Code 或 Codex</h3>

```text
新建虚拟环境安装 https://github.com/JosssphZhou/afterthought
并运行 afterthought demo，不要改动我现有的配置。
```

<p align="center"><sub>支持 macOS 和 Linux，需要 Python 3.11 或更高版本。自带示例数据离线运行，不需要 API 密钥。</sub></p>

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
  <a href="examples/README.md">接入配置</a> | <a href="docs/plugins.md">扩展数据源</a> | <a href="docs/privacy.md">隐私说明</a>
</p>

<p align="center">
  <strong>如果 Afterthought 帮你省掉了一次重复排查，点个 ★ Star 支持一下。</strong>
</p>

## Afterthought 是什么

每次新开一个终端会话，Claude Code 或 Codex 都会从零开始。上周你花了一个小时查明应用重启后缓存键会变，今天老问题复发，新会话又得从头翻一遍整个仓库的代码。

Afterthought 在本机用 SQLite 记下你查过的故障和定下的结论。你指定要监听的目录，让它在后台读取 Markdown 笔记、Git 提交记录，或按行保存的 `.jsonl` 会话日志。下次提问聊到以前处理过的话题，提问前自动触发的 Hook 脚本会把最多 4 条、总长不超过 600 字的历史记录直接补进本轮上下文。它只用 Python 标准库，没有第三方依赖，提问时不调大模型，不弹窗，同一会话再次聊到同一话题也不会重复塞内容。

<p align="center">
  <a href="assets/demo.svg"><img src="assets/demo.svg" width="100%" alt="afterthought demo 终端输出：提问前自动补入两条历史记录，同一会话再次提问不再重复注入"></a>
</p>

## 为什么用 Afterthought

<p align="center">
  <img src="assets/why-repeat.zh-CN.svg" width="32%" alt="第 4 天地区标识变化，第 10 天缓存再次未命中">
  <img src="assets/why-revisit.zh-CN.svg" width="32%" alt="第 0 天暂缓离线地图方案，第 11 天签名瓦片包已就绪">
  <img src="assets/why-premise.zh-CN.svg" width="32%" alt="新方案需要写入权限，最近记录标明账号只能读取">
</p>

- **同一个问题不查第二遍。** 第 4 天查过一次缓存未命中，第 10 天又碰上，工具还没开始翻代码就能先看到上次查出的原因。修好之后把话题标为已解决，它就不会再提。
- **条件成熟时，提醒你重启搁置的方案。** 以前因为缺签名地图瓦片包，把离线地图方案放了一边。等后来某条提交或笔记提到瓦片包已经就绪，下次聊到离线地图时它会提醒你可以继续推进。
- **写代码前先拦住错误前提。** 新方案默认接口有写入权限，但最近的记录写明测试账号只有只读权限，动手前就会收到核实提醒。暂时不想看的话题可以静音两小时，也可以直接标为已解决。

## 30 秒跑通体验

1. **跑一遍离线演示。** 把页面顶部的提示词发给 Claude Code 或 Codex，或者直接在终端用 Python 3.11 以上版本运行：

   ```sh
   git clone https://github.com/JosssphZhou/afterthought.git
   cd afterthought
   python3 -B -m afterthought demo
   ```

   如果想把 `afterthought` 命令装进独立的虚拟环境：

   ```sh
   python3 -m venv ../afterthought-env
   . ../afterthought-env/bin/activate
   python3 -m pip install .
   afterthought demo
   ```

   演示会在临时目录里回放横跨 12 天的 4 条示例记录，退出时自动删掉临时文件。

2. **亲手试一次首次补入、二次静默。** 启用上面的虚拟环境并留在仓库根目录，写一条笔记，再把同一个问题连发两次：

   ```sh
   state="$(mktemp -d)"
   notes="$(mktemp -d)"
   printf '%s\n' '[decision] tile cache | Include the region in every key.' > "$notes/map.md"
   afterthought --state-dir "$state" watch --once --markdown "$notes"
   afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
   afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
   afterthought --state-dir "$state" hook generic < examples/generic.stop.json
   ```

   第一次运行 `hook` 会返回 `Include the region in every key.`，提示每个缓存键都要带上地区标识。第二次直接返回 `{}`，因为当前会话已经收到过这条记录了。

3. **连上你日常用的编程工具。** 选定你要监听的笔记或代码目录，在后台启动 `watch`，再把 [Claude Code、Codex、Antigravity CLI 或自定义命令行配置示例](examples/README.md) 里的几行配置填进对应工具即可：

   ```sh
   afterthought watch --markdown ~/notes/my-app --git ~/code/my-app
   ```

   你正在提问时 `watch` 会暂停后台扫描，等本轮回答结束再刷新索引。如果自定义了 `--project` 或 `--state-dir` 参数，请在 `watch` 和 Hook 命令里保持一致。

<details>
<summary>运行环境、常用命令、配置项与处理流程</summary>

| 项目 | 要求或默认值 |
| --- | --- |
| 运行环境 | macOS 或 Linux，Python 3.11 或更高版本，零第三方依赖。用 `--git` 读取提交历史时需要本机装有 Git。 |
| 数据来源 | 用 `--markdown`、`--git` 或 `--jsonl` 指定目录或文件，用 `--project 名称` 隔离不同项目。 |
| 本地数据库 | 默认存放在 `~/.local/state/afterthought` 或 `$XDG_STATE_HOME/afterthought`，也可通过 `--state-dir` 指定路径。SQLite 文件不加密，公司项目和个人项目建议分目录存放。 |
| 暂停与免打扰 | 运行 `afterthought pause` 暂停采集与注入，`afterthought resume` 恢复。如果本机有其他脚本维护 `free` 或 `busy` 状态文件，可通过 `--presence-file` 传入，忙时不注入。 |
| 可选本地模型 | 默认靠文本标签和本地规则离线工作。如果想接入本机的 Ollama、llama.cpp、vLLM 或 MLX LM 来识别无标签文本或过滤重复状态消息，设置 `AFTERTHOUGHT_LLM_BASE_URL` 和 `AFTERTHOUGHT_LLM_MODEL` 后加上 `--extract` 或 `--denoise` 即可。 |

```mermaid
flowchart LR
  A["Markdown、Git、会话 JSONL"] --> B[("本机 SQLite")]
  B --> C["发现重复排查、条件就绪与前提冲突"]
  C --> D["按静音和已解决状态过滤"]
  D --> E["待用记录，最多 4 条且不超过 600 字"]
  E --> F["提问前 Hook"]
  F --> G["Claude Code、Codex 或其他命令行工具"]
```

- **查看原因或静音某个话题。** 运行 `afterthought explain` 可以看某条提醒来自哪份记录，运行 `afterthought feedback ignore "tile cache"` 能让这个话题安静两小时。标签写法和反馈命令见[记录规则与反馈说明](docs/signals.md)。
- **接入自定义数据源。** 用 Python 实现 `EventSourceProvider` 就能读取其他本机工具的数据，也可以把整理好的 JSON 文件直接写进 `<state_dir>/drops/<source>/ready.json`。接口写法见[插件扩展指南](docs/plugins.md)。
- **更新源码安装版本。** 先停掉 `afterthought watch` 并备份状态目录，运行 `git pull --ff-only` 拉取最新代码，在原虚拟环境执行 `python3 -m pip install .`，再重新启动 `watch`。

</details>

- **本地数据与隐私。** 匹配到的历史记录会通过标准输出传给你的 AI 编程工具，随后进入它的模型请求和对话日志。接入私人目录前，先看一眼[本地存储内容与撤销数据源的方法](docs/privacy.md)。
- **接入本地模型。** Ollama、llama.cpp、vLLM、MLX LM 的接入步骤，以及通过 `AFTERTHOUGHT_LLM_DOWNTIME` 设置夜间停用时段的方法，详见[本地模型配置说明](docs/denoising.md)。

## 社区

- **交流用法。** 欢迎在 [GitHub Issues](https://github.com/JosssphZhou/afterthought/issues) 聊聊你的使用方式和建议。
- **反馈问题。** [提交 Issue](https://github.com/JosssphZhou/afterthought/issues/new) 时请附上 Python 版本和能复现问题的简短示例命令，不要贴私人对话记录或密钥。
- **贡献代码。** 提交 [Pull Request](https://github.com/JosssphZhou/afterthought/pulls) 前，请先在本地跑通 `python3 -B -m unittest discover` 和 `python3 -B scripts/privacy_scan.py`。

<br>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo-light.svg" width="164" alt="Afterthought">
  </picture>
</p>

<p align="center"><sub>Copyright (c) 2026 Afterthought contributors. 基于 <a href="LICENSE">MIT 许可协议</a> 开源。</sub></p>
