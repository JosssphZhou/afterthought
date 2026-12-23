# Quiet decisions and local inference

The default path works offline. A model can help classify a routine report.
Recognized requests, failures and changes between two messages bypass the
model. When you select `prepare --denoise`, a new routine report is
compared with its predecessor on the same topic. A change gets through.
An unchanged routine update stays quiet. The optional model handles
recognized routine reports without a previous sample.

During a batch, the worker checks for a new foreground session, a busy
presence probe, a pause or a revoked source between requests. An in-flight
request can finish. Interrupted collection leaves the page cursor in place
so the next idle pass can retry it. The downtime check uses the clock at
each request, even when a single batch crosses the start of the window.

## Try the rules

```python
from afterthought.llm import decide, evaluate_diff

assert not decide("Heartbeat OK", previous="Heartbeat OK").deliver
assert decide("Heartbeat needs approval").deliver

sample = {"quota_pct": 16, "failed_jobs": []}
assert not evaluate_diff(sample, dict(sample, quota_pct=17)).deliver
assert evaluate_diff(sample, dict(sample, quota_pct=14)).deliver
assert evaluate_diff(sample, dict(sample, failed_jobs=["index"])).deliver
```

`decide` checks critical terms and requests in English and Chinese first.
With `previous` it compares nonempty messages after trimming their edges.
Without `previous` it sends only recognized routine prefixes such as
`Heartbeat`, `Periodic report` or `例行汇报` to a configured model. Only
the exact JSON object `{"deliver":false}` can silence such a message.
All other nonempty messages pass through. `Decision.reason` is a fixed label.
`model_used` is true only for a validated classification.

`evaluate_diff` compares two mappings locally. It ignores `checked_at` and
quota movement of at most two percentage points above the minimum. It
flags free disk space below 25 GB, remaining quota below 15%, recovery,
invalid measurements and changes to any other field. Set `min_disk_gb`,
`min_quota_pct` and `quota_drift` to tune the thresholds. The recognized metric
keys are `disk_free_gb` and `quota_pct`. Keep a consistent set of keys.

## Connect a local model

Choose an instruction-following model on a server you control. Use the
OpenAI-compatible chat endpoint from [Ollama](https://docs.ollama.com/api/openai-compatibility),
[llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md),
[vLLM](https://docs.vllm.ai/en/latest/serving/online_serving/) or
[MLX LM](https://github.com/ml-explore/mlx-lm/blob/main/mlx_lm/SERVER.md).
Use the model identifier your server advertises. Some local servers can also
route requests to a cloud provider. Check model location, forwarding and
logging on the server before enabling this feature.

```sh
export AFTERTHOUGHT_LLM_BASE_URL="http://127.0.0.1:${PORT}/v1"
export AFTERTHOUGHT_LLM_MODEL="${MODEL_ID}"
export AFTERTHOUGHT_LLM_TIMEOUT=3
export AFTERTHOUGHT_LLM_DOWNTIME="23:30-06:00"
python3 -c 'from afterthought.llm import decide; print(decide("Heartbeat OK"))'
```

Set `PORT` and `MODEL_ID` before running the example. If the server requires
authentication, provide `AFTERTHOUGHT_LLM_API_KEY` through your process
environment. Leaving the model or URL unset disables requests.

- Only numeric loopback addresses and `localhost` are accepted. The latter
  connects to `127.0.0.1`. HTTPS verifies the numeric address. Proxies,
  redirects, URL credentials and query strings are disabled.
- The client posts to `/chat/completions` under the base path. The default
  path is `/v1`. A full chat completions URL also works.
- The client makes one non-streaming attempt with a socket timeout of
  0.05 to 30 seconds, default 3. The two input strings together can take
  up to 8,192 UTF-8 bytes. Output is limited to 512 tokens and the HTTP
  response body to 64 KiB. The client masks common credentials and personal
  paths in both inputs. The model still sees the remaining text.
- For background extraction, `complete_json(system, text, now=...)` returns
  one JSON object or `None`. Use fixed instructions and validate the
  returned fields against the source text. Invalid configuration, downtime,
  timeouts, incomplete replies and malformed output yield `None`.

## Schedule downtime

The optional window uses the machine's local clock. The start minute is
included and the end minute is excluded. A window may cross midnight. Both
ends must be different and fall between `00:00` and `23:59`. The default is
no window. During downtime, the client skips inference and the local rules
still work. Requests can resume on the first call outside the window.

If you manage a dedicated service, your scheduler can also call
`sync_service` with three callbacks. The following example uses an in-memory
stand-in for the service and only previews the next action.

```python
from afterthought.downtime import sync_service

state = {"running": True}
action = sync_service(
    is_running=lambda: state["running"],
    start=lambda: state.update(running=True),
    stop=lambda: state.update(running=False),
)
print(action)
```

With `dry_run=False`, this helper stops the service inside the window and
starts it outside the window if necessary. Supply callbacks that wait for
each transition to finish. The helper checks the resulting state and raises
on failure. An unset window disables all callbacks. An invalid window
raises `ValueError` before any callback. Afterthought installs no scheduler
or system service.
