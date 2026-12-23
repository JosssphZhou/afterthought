<p align="center">
  <a href="https://github.com/JosssphZhou/afterthought"><img src="assets/logo-dark.png" width="100%" alt="Afterthought gives AI coding agents local memory"></a>
</p>

<h3 align="center">Copy this prompt and send it to your coding agent</h3>

```text
Install Afterthought from https://github.com/JosssphZhou/afterthought
Use a fresh virtual environment and run afterthought demo. Leave my agent settings alone.
```

<p align="center"><sub>Requires Python 3.11+ on macOS or Linux. The offline demo uses fictional data and needs no model or API key.</sub></p>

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
  <strong>If Afterthought saves you a second investigation, click ★ Star to support the project.</strong>
</p>

## What Afterthought is

Afterthought is an open-source background service that helps coding agents remember what you learned in earlier sessions. Last week you found that restarting the app changed a cache key. When the same bug returns, Afterthought can put that finding in your agent's next prompt before it starts tracing the same code again.

You choose which Markdown notes, Git commits and chat transcripts it reads. While you're idle, it prepares a brief on your machine. A prompt hook can add up to four relevant notes in 600 characters, without calling a model or opening a notification.

<p align="center">
  <a href="assets/demo.svg"><img src="assets/demo.svg" width="100%" alt="Offline demo. Two cache investigations and a new reason to revisit offline maps appear once. Repeating the prompt adds nothing."></a>
</p>

## Why Afterthought

<p align="center">
  <img src="assets/why-repeat.svg" width="32%" alt="Two independent cache investigations six days apart">
  <img src="assets/why-revisit.svg" width="32%" alt="Signed tile bundles make a deferred offline map worth revisiting">
  <img src="assets/why-premise.svg" width="32%" alt="A read-only account contradicts an assumption about write access">
</p>

- **Pick up where you left off.** Two separate investigations can bring back the earlier finding. Retelling one incident counts once, and marking it resolved closes that thread.
- **Revisit an idea when its blocker changes.** Park offline maps until signed tiles are available. A later note about those tiles can bring the idea back. You decide whether to resume.
- **Catch a bad assumption before you build on it.** If a plan requires write access and the latest evidence says read-only, your agent gets a reason to check. Ignore a topic to quiet it for two hours, or resolve it until you reopen it.

## How to use

### Install Afterthought and try a prompt

1. **Install in a fresh environment.** Send this to a coding agent such as Claude Code or Codex.

   ```text
   Install Afterthought from https://github.com/JosssphZhou/afterthought
   Use a fresh virtual environment and run afterthought demo. Leave my agent settings alone.
   ```

   Or run these commands yourself in a new working directory.

   ```sh
   git clone https://github.com/JosssphZhou/afterthought.git
   cd afterthought
   python3 -m venv ../afterthought-env
   . ../afterthought-env/bin/activate
   python3 -m pip install .
   afterthought demo
   ```

   Already have the source? Run `python3 -B -m afterthought demo` from the repository root with just the Python standard library. The demo replays four events over twelve days and removes its temporary state on exit.

2. **Give it one decision.** Stay in the repository with the virtual environment active. These commands create two temporary directories, one for a sample note and one for Afterthought's state.

   ```sh
   state="$(mktemp -d)"
   notes="$(mktemp -d)"
   printf '%s\n' '[decision] tile cache | Include the region in every key.' > "$notes/map.md"
   afterthought --state-dir "$state" watch --once --markdown "$notes"
   afterthought --state-dir "$state" brief --topic 'tile cache'
   ```

3. **Send the same prompt twice.** These commands use the generic hook and a sample session. The final command tells the worker the turn has ended.

   ```sh
   afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
   afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
   afterthought --state-dir "$state" hook generic < examples/generic.stop.json
   ```

   The first response includes “Include the region in every key.” The second is `{}`. The hook has already delivered that decision to this session.

To connect your agent, follow the [Claude Code, Codex, Antigravity CLI or generic hook recipes](examples/README.md). Start with a trusted folder. Run `watch` without `--once` in a separate terminal and use the same state directory and project for your hooks.

<details>
<summary>Requirements, configuration, updates and how it works</summary>

| | Requirement or default |
| --- | --- |
| Runtime | Python 3.11+ on macOS or Linux. No third-party runtime packages. Git is needed to clone, read Git activity or scan history. |
| Sources | Select folders or files with `--markdown`, `--git` or `--jsonl`. Use `--project` to group related work. |
| Local state | `--state-dir` overrides `$XDG_STATE_HOME/afterthought` or `~/.local/state/afterthought`. SQLite stores redacted excerpts without encryption. Use separate directories for separate trust boundaries. |
| Timing | `--presence-file` can hold delivery until the signal is `free`. Use `afterthought pause` to suspend collection and delivery, then `afterthought resume`. |
| Optional model | Set `AFTERTHOUGHT_LLM_BASE_URL` and `AFTERTHOUGHT_LLM_MODEL` for a local OpenAI-compatible endpoint. Opt in with `--extract` or `--denoise`. Set `AFTERTHOUGHT_LLM_DOWNTIME` to a local window such as `23:30-06:00` to skip requests. |

```mermaid
flowchart LR
  A["Notes, Git, transcripts"] --> B[("Local SQLite")]
  B --> C["Repeat, revisit, premise checks"]
  C --> D["Feedback and filtering"]
  D --> E["Prepared brief"]
  E --> F["Prompt hook"]
  G["Presence probe"] -.-> F
  H["External digest"] --> F
  F --> I["Coding agent"]
```

- **Extend it.** Implement `EventSourceProvider` for new inputs, `PresenceProbe` for timing or `DigestDropProvider` for a brief prepared elsewhere. See the [plugin guide](docs/plugins.md).
- **See why a note appeared.** With your usual state directory, run `afterthought explain` to inspect evidence and `afterthought feedback ignore "tile cache"` to quiet that topic. See [signals and feedback](docs/signals.md).
- **Update a source install.** Stop the worker, back up your state, pull the latest changes with `git pull --ff-only`, then run `python3 -m pip install .` in the same virtual environment and restart the worker.

</details>

- **Privacy.** A note passed to your agent can enter its model requests and chat history. Review [what stays local and how to revoke a source](docs/privacy.md) before connecting real data.
- **Local inference.** See [model setup and downtime](docs/denoising.md) for Ollama, llama.cpp, vLLM and MLX LM.

## Community

- **Questions and ideas.** Share a workflow in [GitHub Issues](https://github.com/JosssphZhou/afterthought/issues).
- **Bug reports.** [Open an issue](https://github.com/JosssphZhou/afterthought/issues/new) with your Python version and a small fictional example. Keep private transcripts and credentials out of reports.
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
