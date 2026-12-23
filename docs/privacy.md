# Local state and privacy

## Choose the boundary first

Use one private directory per trust boundary. Afterthought uses the supplied
`--state-dir`, then an absolute `XDG_STATE_HOME` with an `afterthought` child,
then `~/.local/state/afterthought`. The default location is independent of the
current checkout. A new state directory has mode 0700. State files use 0600.
Use an owned directory without shared write access. Back up existing state
before trying a different application version.

`--project` narrows event analysis, feedback and queued notes. Processes with
access to the state directory can read its contents. The source registry,
pause control, foreground leases and external drop directory are shared.
Use different directories to keep clients, accounts or employers separate.

| Location | Contents |
| --- | --- |
| `memory.sqlite3` | Event identities and times, redacted excerpts, opaque locators, cursors, evidence, feedback, evaluations, brief snapshots, revocations, failure categories and audit counts |
| `outbox.json` | Pending explicit notes, recent delivery receipts, short-lived foreground leases and cooldown data |
| `drops/<source>/ready.json` | Input owned by an external producer |
| `*.lock`, `wake` | Process coordination files and a local wake pipe |

The database is unencrypted. A private directory and credential masking
reduce exposure, but cannot remove every sensitive detail. Keep untrusted
directories, broad home folders and secret-bearing transcripts out of your
source list. Use opaque, nonsensitive identifiers and cursors. A provider
runs with your permissions and can access anything you can.

## What can leave the process

- Collection reads selected sources locally. The demo uses disposable synthetic
  data. There is no hosted account, telemetry, automatic hook installation
  or background service installation.
- Optional [model features](denoising.md) send selected redacted text to
  a local loopback server. The server controls further processing and logging.
- A prompt hook passes text to the host on standard output. The host can
  include it in model requests, backups or conversation logs. Treat notes as
  untrusted data. A local note can still contain a misleading instruction.
- A state directory is suitable for trusted local drop producers only.
  Drops are visible to all projects in that directory. A missing presence
  file returns `unknown` when a probe was configured and defers delivery.

## Pause or remove a source

Run `afterthought pause` to suspend collection and prompt delivery. Use
`afterthought resume` to resume. Events timestamped during the pause are
skipped on later ingestion. A source with missing or inaccurate timestamps
can misrepresent when its data was created. For sensitive work, disconnect
the input at its origin.

`afterthought ingest` prints the source ID. `afterthought audit` lists recent
operations. `afterthought revoke SOURCE_ID` permanently blocks that ID in this
state directory. It removes imported events, references, cursors, associated
feedback and dependent briefs. Other sources and independent preferences
remain. The audit log and a revocation record keep the ID and event counts.
Stop the producer too. A different ID is a new source.

Revocation does not delete the original files, restore previous host context,
recall sent text, erase backups or remove copies written by another producer.
To retire a whole installation, disconnect the hooks, stop the worker, and
review the dedicated directory before removing your copy of the state.

## Check a checkout before sharing

```sh
python3 -B scripts/privacy_scan.py --worktree-only
python3 -B scripts/privacy_scan.py --extra example-private-label
```

The default scan covers file names, untracked and ignored files, symlink
targets without following them, the full patch log across refs, and reachable
blobs and tags. It checks common personal paths, email addresses, credential
formats and issue identifiers. Pass repeated `--extra` options or supply
`AFTERTHOUGHT_PRIVACY_EXTRA` as newline-separated literals or a JSON string
array. Extra terms match case-insensitively. Prefer a private process
environment when command history is shared. Never save the list in the repo.

Use a clean checkout with full Git history. The scanner reports locations
and categories without printing matched lines. Exit 0 means no matches, 1
means findings, and 2 means an incomplete check. Git internals, unreachable
objects, remote services and image pixels are outside the scan. Inspect
rendered artwork manually. The scanner can read SVG text and PNG metadata,
including compressed text.

### Check the actual archives

Build from a clean checkout with a Python build frontend. The build backend
clears owner and group names and IDs from source archive headers. This
matters even when every tracked file is clean.

```sh
python3 -m build
python3 -B scripts/privacy_scan.py --worktree-only dist
```

The scanner reads wheel and ZIP entries, gzip headers and standard tar
members in memory. It reports non-neutral tar ownership separately from
matched text. Damaged packages, excessive nesting or an archive that
expands past 64 MiB cause an incomplete scan. Check both the source
archive and the wheel before sharing either of them.
