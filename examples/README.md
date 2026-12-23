# Hook recipes

Install the CLI in an environment your agent can reach. Merge one example
into your project's existing hook configuration. Check the executable path
before trusting a hook. Pin it to the installed executable if the host uses
a different `PATH`. No command in this project edits client settings.

| Host | Template | Project file | Before the model runs |
| --- | --- | --- | --- |
| [Claude Code](https://code.claude.com/docs/en/hooks) | [Settings](claude.settings.json) | `.claude/settings.json` | `UserPromptSubmit` |
| [Codex](https://developers.openai.com/codex/hooks/) | [Hooks](codex.hooks.json) | `.codex/hooks.json` | `UserPromptSubmit` |
| [Antigravity CLI](https://antigravity.google/docs/hooks/) | [Hooks](agy.hooks.json) | `.agents/hooks.json` | `PreInvocation` |

Use a dedicated state directory for each trust boundary. If you set
`--project`, `--state-dir` or `--presence-file`, pass the same options to
every invocation, including the stop hook, and to the background worker.
Confirm your client version supports the events and approve the hooks in
the host if prompted. To uninstall, remove only the entries you added.

## A generic host

With Afterthought installed, run these commands at the repository root.
They use a fresh temporary directory.

```sh
state="$(mktemp -d)"
afterthought --state-dir "$state" enqueue 'Local tiles are ready for a test.'
afterthought --state-dir "$state" hook generic < examples/generic.prompt.json
afterthought --state-dir "$state" hook generic < examples/generic.stop.json
```

Send one UTF-8 JSON object on standard input per call, then close the stream.
Pass a stable opaque session identifier. Include a `prompt` string for local topic matching. Read `context` from the response when present.
At the end of the turn, send the stop event with the same session identifier.
An empty JSON object means no context. The hook never requests a tool call,
permission change, user notification or continuation.

Only a matching topic can bring a prepared note into the prompt. Matching
uses whole words or a contiguous East Asian phrase and ignores boilerplate
in generated summaries. Prompts stay in memory. With an explicit
`--topic`, the hook looks for that term in both topics and summaries.
A queued message or external drop is already addressed to the host and
does not need a topic match.

## Delivery behavior

- Claude Code and Codex receive `hookSpecificOutput.additionalContext`.
  Antigravity receives `injectSteps[].systemMessage.systemMessage`. The
  generic host receives `context`. Context starts with an Afterthought
  header and includes at most four entries in 600 characters.
- A prompt creates a five-minute foreground lease. A matching stop releases
  it and wakes a running `watch` process. A lost stop expires automatically.
  Only a digest of the session identity is retained. The hook does not open
  transcript paths supplied by the client or store the current prompt.
- The hook reads a prepared project snapshot, explicit queued notes and
  trusted local drops. A configured presence probe must report `free`.
  Repeated context is suppressed per client, project and session. Explicit
  notes are consumed once per project. A successful write to standard output
  is the handoff point. The host controls what happens after that.
- Treat all injected material as untrusted reference data. It can become
  part of a model request or persist in a host's conversation history.
  Only connect inputs you are willing to share with that host.
