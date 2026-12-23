<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo-dark.png" width="760" alt="Afterthought">
  </picture>
</p>

<p align="center"><strong>给编程助手的安静记忆</strong><br>
<a href="README.md">English</a> / 简体中文</p>

第二次排查同一个缓存问题时，助手可以先看看上次查到了什么。Afterthought 从你选定的来源收集记录，趁空闲整理简报，在下一次提问前补上相关线索。没有弹窗，无需注册或下载模型。

```text
下一轮提问前
Afterthought — 以下是本地笔记，采取行动前请核实。
- 瓦片缓存已排查两次。上次发现重启后地区标识发生了变化。
- 要不要重新考虑离线地图？现在能拿到签名瓦片包了，可以再核对当初搁置的条件。
```

## 一条命令试用

在 macOS 或 Linux 上，使用 Python 3.11 或更高版本，从仓库根目录运行

```sh
python3 -B -m afterthought demo
```

演示只用 Python 标准库。它回放横跨十二天的四条虚构记录，连续提交两次相同的问题，退出时清理临时目录。上面是演示输出的中文译文，终端实际输出为英文。

要在独立的虚拟环境里安装命令行工具，运行

```sh
python3 -m venv ../afterthought-env
. ../afterthought-env/bin/activate
python3 -m pip install .
afterthought demo
```

## 用一条笔记试试

下例创建两个临时目录，不会写入日常使用的状态目录。

```sh
state="$(mktemp -d)"
notes="$(mktemp -d)"
printf '%s\n' '[decision] tile cache | Use the region in every cache key.' > "$notes/map.md"
afterthought --state-dir "$state" watch --once --markdown "$notes"
afterthought --state-dir "$state" brief --topic 'tile cache'
afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
afterthought --state-dir "$state" hook generic < examples/generic.stop.json
```

第一次调用会在返回的 JSON 中看到简短的 `context` 字段。同一会话再次提交相同问题会收到 `{}`。去掉 `--once` 后，进程会留在当前终端，每分钟采集一次。数据有变化时立即更新简报，平时每五分钟刷新一次，会话停止时也会唤醒。按 Ctrl+C 退出。

## 它会留意什么

| 线索 | 何时写进简报 |
| --- | --- |
| 重复排查与返工 | 同一话题出现多次独立工作。同一次事件的转述只算一次，解决记录会结束此前的排查。 |
| 旧点子回访 | 新能力符合当初搁置的条件。测量环境或单位不一致，或存在反例时，暂缓提醒。 |
| 前提与阻塞 | 假设缺少依据、与已知事实冲突，或某项具体阻塞有了解除的迹象。 |
| 后续事项 | 先前的决定或尚未完成的承诺与当前话题有关。 |

程序能识别一小组中英文常用表达。要精确匹配，可以使用[标记和证据字段](docs/signals.md)。运行 `afterthought explain` 查看哪些提醒被暂缓及原因。执行 `afterthought feedback ignore "tile cache"` 会让该话题安静两小时。也可以接受、推迟、标记解决、纠正或重新开启。

## 工作流程

```mermaid
flowchart LR
  A["Markdown / Git / JSONL"] --> B["事件采集"]
  B --> C[("本机 SQLite")]
  C --> D["重复排查、回访、前提检查"]
  D --> E["用户反馈与可选降噪"]
  E --> F["预先生成的简报"]
  F --> G["提问前钩子"]
  H["忙闲探针"] -.-> G
  I["本地外部简报"] --> G
  G --> J["编程助手"]
```

- **采集**可运行 `afterthought ingest markdown DIR`、`ingest git REPO` 或 `ingest jsonl FILE`，再运行 `afterthought prepare` 和 `afterthought brief`。常驻使用时，`watch` 可同时指定 `--markdown`、`--git` 和 `--jsonl`。
- **接入**请看 [Claude Code、Codex、Antigravity CLI 与通用命令行模板](examples/README.md)。钩子只读已生成的简报，不调用模型。每次最多补充四条，总计不超过 600 个字符。
- **扩展**请看[三个插件接口](docs/plugins.md)。`EventSourceProvider` 提供事件，`PresenceProbe` 判断是否适合打扰，`DigestDropProvider` 读取受信任程序写入的 `drops/<source>/ready.json`。

## 配置与隐私

| 选项 | 默认值与用途 |
| --- | --- |
| `--state-dir` | 默认使用 `$XDG_STATE_HOME/afterthought`，没有设置时使用 `~/.local/state/afterthought`。 |
| `--project` | 默认为 `default`。采集、准备简报和钩子需使用相同的项目名。 |
| `--presence-file` | 默认不设置。设置后，仅当状态为 `free` 才准备或交付简报。 |
| `--extract`、`--denoise` | 默认关闭。可分别启用后台文本提炼和例行消息降噪。 |
| `AFTERTHOUGHT_LLM_BASE_URL`、`AFTERTHOUGHT_LLM_MODEL` | 默认留空。调用本机兼容 OpenAI 的聊天接口时，两项都要填写。 |
| `AFTERTHOUGHT_LLM_DOWNTIME` | 默认留空。可设为本地时间段，例如 `23:30-06:00`，期间暂停请求模型。 |

程序把经过脱敏的摘录和证据保存在本机，数据库未加密。只接入可信来源。交给编程助手的内容可能进入它的模型服务和会话历史。不同保密范围请使用独立的状态目录。详见[隐私与撤销来源](docs/privacy.md)和[本地推理](docs/denoising.md)。

## 开发与检查

```sh
python3 -B -m unittest discover
python3 -B scripts/privacy_scan.py
```

测试只使用临时数据。扫描工具检查工作目录和所有可达的 Git 历史，可从仓库外传入额外屏蔽词。

[MIT 许可协议](LICENSE)。运行时只依赖 Python 标准库。采集 Git 记录和检查历史需要 Git。
