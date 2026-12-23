# From an event to a reminder

An input is a point in time. A note, commit or conversation turn can contain
one or more signals. Afterthought stores the source identity, a local reference
and a bounded, redacted excerpt. It keeps each project's timeline separate.

## Start with plain text

A tag gives a line a precise meaning. Put a topic after the tag and an
optional detail after a vertical bar. Use the same topic across records.

```text
[investigate] tile cache | Region key changed after restart.
[defer] offline maps | Waiting for signed bundles.
[assume] feed access | The beta account can read the feed.
[wait] beta approval | Waiting for a device decision.
```

On a later day, add these lines to a different note or transcript entry.

```text
[investigate] tile cache | First request still misses.
[capability] offline maps | Signed bundles are available.
[block] feed access | The account is read-only on a different feed.
[unblock] beta approval | Approval recorded.
```

Two dated records matter here. Pasting both batches into one new note
gives them the same timestamp. The second investigation needs a separate
incident, and new evidence must be later than the original decision.

The local parser also understands short leads like `Investigating audio`,
`Waiting for approval`, `排查 音频` and `暂缓 离线地图`. Exact topics are
case-insensitive, with normalized whitespace and Unicode. Ordinary prose
stays searchable. A short, explicit dependency such as
`Deferred offline maps until local tiles are available.` can match a later
`Now available: local tiles`. The equivalent Chinese form is
`暂缓 离线预览，等渲染器就绪。` followed by `现已支持 渲染器`.

Optional `ingest --extract` can ask a configured local model
for a single additional work signal on an unrecognized record. It must quote
the original text. It cannot declare a resolution, new capability, decision
or user preference.

## Timeline rules

| Tags | Rule |
| --- | --- |
| `[investigate]`, `[work]`, `[rework]` | Count independently within each kind. Two incidents can prompt a reminder. Mentions less than an hour apart are merged unless they have distinct explicit occurrence IDs. |
| `[resolve]`, `[counterexample]` | Close previous incidents or hold a candidate when the latest evidence contradicts it. |
| `[defer]`, `[capability]` | A capability can suggest reconsideration after a decision. The user still decides whether to act. |
| `[assume]`, `[fact]` | Missing, unverified or conflicting facts invite a check. Supply structured values to compare a specific claim. |
| `[wait]`, `[block]`, `[unblock]` | A newer release of the same blocker invites verification. A subsequent block suppresses it. |
| `[decision]`, `[commitment]`, `[routine]` | Keep the most recent ordinary update on the topic until a resolution. Only routine reports are eligible for model filtering. |
| `[note]` | Keep a searchable excerpt without generating a reminder. |

## Use evidence fields for higher precision

A provider can set `SourceRecord.metadata`. For generic JSONL, add the same
object as the record's `metadata` field. An explicit `kind` and `topic` take
precedence over text parsing. This example ties an old idea to a separate
benchmark topic and a specific measurement.

```json
{"timestamp":1700000000,"role":"user","content":"Park live previews until rendering takes at most 80 ms.","metadata":{"kind":"defer","topic":"live preview","requires":"renderer","metric":"latency","context":"laptop, 1080p","unit":"ms","op":"<=","value":80}}
{"timestamp":1700086400,"role":"user","content":"The same laptop now renders a frame in 72 ms.","metadata":{"kind":"capability","topic":"renderer","metric":"latency","context":"laptop, 1080p","unit":"ms","value":72,"announcement":"run-two"}}
```

Save the two lines as `sample.jsonl` outside your checkout with a final newline.
Use a fresh state directory for this experiment.

```sh
state="$(mktemp -d)"
afterthought --state-dir "$state" ingest jsonl sample.jsonl --source-id measurements
afterthought --state-dir "$state" prepare
afterthought --state-dir "$state" brief
afterthought --state-dir "$state" explain
```

- Give an incident a stable `occurrence` across retellings. Set
  `retelling: true` for a retrospective mention that should never count.
  Give a repeated capability announcement the same `announcement` identifier.
- A `requires` topic connects a decision, wait or assumption to a different
  subject. Without it, the same topic is required. The optional `condition`,
  `context`, `metric` and `unit` must match if specified in the requirement.
  Record hardware and workload together in `context`. Numeric comparisons need
  a metric and unit. Operators are `<`, `<=`, `=`, `==`, `>=` and `>`.
  String values support exact equality. No unit conversions are inferred.
- A deferred idea must originate from a decision. Mark uncertain origins
  with `source_kind: "speculation"`. New evidence must be factual.
  Set `verified: false` or `available: false` to prevent promotion.

## Steer later reminders

`afterthought query "renderer"` finds excerpts and local references.
`afterthought ref REF` returns the opaque pointer. `afterthought explain`
shows the most recent evaluations, including the reason for holding a candidate.
Use the exact topic from the result with `afterthought feedback`.

| Action | Effect |
| --- | --- |
| `accept` | Raise the topic's priority and reset ignore history. |
| `ignore` | Start a two-hour quiet period. Repeated ignores double it up to seven days. |
| `defer` | Hold until reopened or until `--for-seconds N` elapses. |
| `reject`, `resolve` | Hold the topic until an explicit `reopen`. |
| `reopen` | Release the hold, subject to evidence checks. |
| `correct` | With `--ref REF`, suppress candidates that still cite this observation. |

Feedback invalidates the current pack. Refresh with `prepare` after changes
or let `watch` do it. Feedback applies to one project unless you explicitly
select `--project '*'`. Feedback and injected notes never authorize actions.
