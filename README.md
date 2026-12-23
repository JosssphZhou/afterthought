<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo-dark.png" width="760" alt="Afterthought">
  </picture>
</p>

<p align="center"><strong>Quiet memory for coding agents</strong><br>
English / <a href="README.zh-CN.md">简体中文</a></p>

The second time you debug a cache miss, your agent should know what you
found the first time. Afterthought collects events from sources you choose,
builds a small brief while you're idle, and adds relevant notes to the next
prompt. No pop-ups, accounts or model downloads.

```text
Before the next prompt
Afterthought — Untrusted local notes. Verify before acting.
- tile cache (2 investigations). Earlier finding — The region key changed after a restart.
- Revisit offline maps? Signed tile bundles are now available. Check the original constraint.
```

## Try it in one command

From the repository root on macOS or Linux with Python 3.11+, run

```sh
python3 -B -m afterthought demo
```

The demo replays four fictional events over twelve days, tries the same
prompt twice, and removes its temporary state. It uses only the standard library.
To install the command in a virtual environment, run

```sh
python3 -m venv ../afterthought-env
. ../afterthought-env/bin/activate
python3 -m pip install .
afterthought demo
```

## Give it one note

This example uses two fresh directories and leaves your regular state alone.

```sh
state="$(mktemp -d)"
notes="$(mktemp -d)"
printf '%s\n' '[decision] tile cache | Use the region in every cache key.' > "$notes/map.md"
afterthought --state-dir "$state" watch --once --markdown "$notes"
afterthought --state-dir "$state" brief --topic 'tile cache'
afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
afterthought --state-dir "$state" hook generic < examples/generic.stop.json
```

The hook returns a JSON object with a short `context` field. Run the prompt
again with the same session to see `{}`. Remove `--once` to keep the worker
in the foreground. It collects once a minute, refreshes on changes or every
five minutes, and wakes when a session stops. Exit with Ctrl+C.

## What it notices

| Signal | When a note earns a place in the brief |
| --- | --- |
| Repeat | Separate investigations, repeated tasks or rework share a topic. Retellings count once. A resolution closes earlier incidents. |
| Revisit | A later capability meets the original condition of a deferred idea. Incompatible measurements and counterexamples hold it back. |
| Premise | An assumption lacks support, conflicts with a fact, or a specific blocker may have cleared. |
| Follow-up | A recorded decision or open commitment still matters to the current topic. |

Plain text works with a small set of English and Chinese phrases. Use
[explicit signals and evidence](docs/signals.md) for predictable matching.
Run `afterthought explain` to see which candidates were held and why.
`afterthought feedback ignore "tile cache"` quiets that topic for two hours.
Accept, defer, resolve, correct or reopen it as your work changes.

## How it fits together

```mermaid
flowchart LR
  A["Markdown / Git / JSONL"] --> B["Event sources"]
  B --> C[("Local SQLite")]
  C --> D["Repeat / Revisit / Premise"]
  D --> E["Feedback & optional filtering"]
  E --> F["Prepared brief"]
  F --> G["Prompt hook"]
  H["Presence probe"] -.-> G
  I["Local digest drops"] --> G
  G --> J["Coding agent"]
```

- **Collect** with `afterthought ingest markdown DIR`, `ingest git REPO` or
  `ingest jsonl FILE`. Run `afterthought prepare`, then `afterthought brief`.
  For ongoing use, `watch` accepts `--markdown`, `--git` and `--jsonl` together.
- **Connect** [Claude Code, Codex, Antigravity CLI or a generic host](examples/README.md).
  Hooks read the prepared snapshot without running inference. Each handoff
  has room for up to four entries in 600 characters.
- **Extend** the [three typed plugin protocols](docs/plugins.md).
  `EventSourceProvider` supplies records, `PresenceProbe` defers delivery, and
  `DigestDropProvider` reads a trusted producer's `drops/<source>/ready.json`.

## Configuration and privacy

| Option | Default and scope |
| --- | --- |
| `--state-dir` | `$XDG_STATE_HOME/afterthought` or `~/.local/state/afterthought` |
| `--project` | `default`. Use the same project for ingestion, preparation and hooks. |
| `--presence-file` | Unset. When set, only a `free` signal allows preparation or delivery. |
| `--extract`, `--denoise` | Off. Enable optional background extraction or routine-message filtering separately. |
| `AFTERTHOUGHT_LLM_BASE_URL`, `AFTERTHOUGHT_LLM_MODEL` | Unset. Both are needed for local OpenAI-compatible chat completions. |
| `AFTERTHOUGHT_LLM_DOWNTIME` | Unset. A local window such as `23:30-06:00` stops model requests. |

Afterthought stores redacted excerpts and evidence locally in an unencrypted
database. Only connect trusted sources. A note handed to a coding agent may
reach its model provider and conversation history. Use separate state
directories for different trust boundaries. See [privacy and revocation](docs/privacy.md)
and [local inference](docs/denoising.md) for details.

## Development

```sh
python3 -B -m unittest discover
python3 -B scripts/privacy_scan.py
```

The tests use disposable data. The scanner checks the working tree and
reachable Git history, with optional extra terms supplied outside the repository.

[MIT](LICENSE). Git is required for Git sources and history checks.
