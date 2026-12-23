<p align="center">
  <a href="https://github.com/JosssphZhou/afterthought"><img src="assets/logo-dark.png" width="100%" alt="Afterthought gives coding agents local memory across sessions"></a>
</p>

<h3 align="center">Copy this prompt and send it to your coding agent</h3>

```text
Install https://github.com/JosssphZhou/afterthought in a venv
and run afterthought demo without changing my config.
```

<p align="center"><sub>Requires Python 3.11+ on macOS or Linux. Runs offline with sample data and needs no API key.</sub></p>

<!-- badges:start -->
<p align="center">
  <a href="https://github.com/JosssphZhou/afterthought/stargazers"><img src="https://img.shields.io/github/stars/JosssphZhou/afterthought" alt="GitHub stars"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-blue" alt="Python 3.11+"></a>
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux-lightgrey" alt="macOS and Linux">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
</p>
<!-- badges:end -->

<p align="center">
  English | <a href="README.zh-CN.md">简体中文</a><br>
  <a href="examples/README.md">Hook setup</a> | <a href="docs/plugins.md">Plugins</a> | <a href="docs/privacy.md">Privacy</a>
</p>

<p align="center">
  <strong>If Afterthought saves you from debugging the same bug twice, click ★ Star to support the project.</strong>
</p>

## What Afterthought is

Every new coding agent session forgets your previous sessions. Last week you spent an hour tracing a bug and learned that restarting the app changes a cache key. Today the bug comes back in a fresh chat, and Claude Code or Codex starts grepping the repository from scratch.

Afterthought stores those findings in a local SQLite database on your machine. Point it at the Markdown notes, Git repositories, or `.jsonl` session logs you want it to watch. When you send a prompt about a topic you worked on before, a prompt hook adds up to four matching notes under 600 characters into the prompt context. It runs on the Python standard library with zero third-party packages, makes no model calls when you submit a prompt, and stays quiet if you ask about the same topic again in that session.

<p align="center">
  <a href="assets/demo.svg"><img src="assets/demo.svg" width="100%" alt="Terminal output of afterthought demo showing two past findings injected once before a prompt and skipped on repeat"></a>
</p>

## Why Afterthought

<p align="center">
  <img src="assets/why-repeat.svg" width="32%" alt="Day 4 region key changed, Day 10 cache missed again">
  <img src="assets/why-revisit.svg" width="32%" alt="Day 0 offline maps on hold, Day 11 signed tiles ready">
  <img src="assets/why-premise.svg" width="32%" alt="Plan needs write access, latest fact says read-only">
</p>

- **Stop debugging the same bug twice.** Hit a cache miss on day 4, hit it again on day 10, and your agent sees what caused it last time before opening a single file. Mark the topic resolved when you ship the fix, and Afterthought stops bringing it up.
- **Bring back parked ideas when the blocker clears.** Put offline maps on hold because signed map tiles are missing. When a later commit or note says signed tiles are ready, Afterthought reminds you the next time offline maps come up.
- **Catch broken assumptions before writing code.** If your prompt assumes write access to an API, and a recent note says the account is read-only, your agent gets a heads-up before building the wrong thing. Snooze any noisy topic for two hours, or resolve it until you reopen it.

## Run it in 30 seconds

1. **Run the offline demo.** Paste the prompt at the top of this page into Claude Code or Codex, or run the demo directly in your terminal with Python 3.11+:

   ```sh
   git clone https://github.com/JosssphZhou/afterthought.git
   cd afterthought
   python3 -B -m afterthought demo
   ```

   To install the `afterthought` command into its own virtual environment:

   ```sh
   python3 -m venv ../afterthought-env
   . ../afterthought-env/bin/activate
   python3 -m pip install .
   afterthought demo
   ```

   The demo replays four sample events across twelve days in a temporary folder and deletes its temporary files on exit.

2. **Index a note and watch the hook fire once.** With the virtual environment active in the repository root, write one note and send the same sample prompt twice:

   ```sh
   state="$(mktemp -d)"
   notes="$(mktemp -d)"
   printf '%s\n' '[decision] tile cache | Include the region in every key.' > "$notes/map.md"
   afterthought --state-dir "$state" watch --once --markdown "$notes"
   afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
   afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
   afterthought --state-dir "$state" hook generic < examples/generic.stop.json
   ```

   The first `hook` call returns `Include the region in every key.` inside the `context` field. The second call returns `{}` because this session already received that note.

3. **Connect your coding agent.** Start the background watcher on a folder or repository you trust, then add the hook snippet for [Claude Code, Codex, Antigravity CLI, or a custom CLI](examples/README.md):

   ```sh
   afterthought watch --markdown ~/notes/my-app --git ~/code/my-app
   ```

   While a prompt is running, `watch` pauses background indexing, then refreshes right after the turn ends. If you pass `--project` or `--state-dir`, use the same flags in `watch` and in your hook command.

<details>
<summary>Requirements, daily commands, configuration, and how it works</summary>

| | Requirement or default |
| --- | --- |
| Runtime | Python 3.11+ on macOS or Linux, standard library only. Git is required when indexing Git history with `--git`. |
| Inputs | Pass folders or files with `--markdown`, `--git`, or `--jsonl`. Add `--project NAME` to keep projects separate. |
| Local database | Stored in `~/.local/state/afterthought` or `$XDG_STATE_HOME/afterthought` by default, or any folder passed to `--state-dir`. The SQLite file is unencrypted, so use separate state directories to isolate work and personal data. |
| Pause and quiet mode | Run `afterthought pause` and `afterthought resume` to stop or restart collection and prompt injection. Pass `--presence-file PATH` if another local tool writes a `free` or `busy` status file. |
| Optional local model | Works offline with text tags and rules by default. To classify untagged text or filter routine status messages through Ollama, llama.cpp, vLLM, or MLX LM on localhost, set `AFTERTHOUGHT_LLM_BASE_URL` and `AFTERTHOUGHT_LLM_MODEL`, then pass `--extract` or `--denoise`. |

```mermaid
flowchart LR
  A["Markdown, Git, session JSONL"] --> B[("Local SQLite")]
  B --> C["Spot repeats, unblocked ideas, conflicts"]
  C --> D["Apply snooze and resolved state"]
  D --> E["Ready notes, up to 4 items in 600 chars"]
  E --> F["Prompt hook"]
  F --> G["Claude Code, Codex, or custom CLI"]
```

- **Inspect or silence a topic.** Run `afterthought explain` to see which note triggered a reminder, or run `afterthought feedback ignore "tile cache"` to snooze that topic for two hours. See [how tags and feedback work](docs/signals.md).
- **Add custom inputs.** Implement `EventSourceProvider` in Python to pull records from another local tool, or write a JSON file to `<state_dir>/drops/<source>/ready.json`. See the [plugin guide](docs/plugins.md).
- **Update from source.** Stop `afterthought watch`, back up your state directory, run `git pull --ff-only`, reinstall with `python3 -m pip install .` inside your virtual environment, and start `watch` again.

</details>

- **Local data and privacy.** Matched notes are sent to your coding agent on standard output and become part of its model requests and chat logs. Read [what stays on disk and how to revoke a source](docs/privacy.md) before indexing private folders.
- **Optional localhost models.** Setup steps and quiet hours via `AFTERTHOUGHT_LLM_DOWNTIME` for Ollama, llama.cpp, vLLM, and MLX LM are in [local model setup](docs/denoising.md).

## Community

- **Questions and ideas.** Share how you use Afterthought in [GitHub Issues](https://github.com/JosssphZhou/afterthought/issues).
- **Bug reports.** [Open an issue](https://github.com/JosssphZhou/afterthought/issues/new) with your Python version and a small sample command that reproduces the bug. Leave personal transcripts and API keys out of the report.
- **Contribute code.** Run `python3 -B -m unittest discover` and `python3 -B scripts/privacy_scan.py` before opening a [pull request](https://github.com/JosssphZhou/afterthought/pulls).

<br>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo-light.svg" width="164" alt="Afterthought">
  </picture>
</p>

<p align="center"><sub>Copyright (c) 2026 Afterthought contributors. Open source under the <a href="LICENSE">MIT License</a>.</sub></p>
