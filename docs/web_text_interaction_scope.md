# Web pure-text interaction scope

## Frozen modules

The following existing UI modules are out of scope and keep their current
interaction paths:

1. mouse-selected region / layout editing;
2. VLM template parsing.

This phase changes only the third pure-text module.

## Shared planner identity

| Target | Model source | Runtime format |
|---|---|---|
| Desktop web | `Qwen/Qwen3-4B-Instruct-2507` at `cdbee75f...` | HF BF16 safetensors |
| vivo phone | same base revision | W4A16 QNN/Genie |

`Qwen3-4B-Thinking-2507` is a separate thinking-only model and is not the phone
production baseline.

## Mobile SDK null-stub contract

Phone-only tool names are exposed to the text planner with the same IDs used by
Android. The web dispatcher binds host-owned session asset IDs, records an audit
event, and returns:

```json
{
  "dispatch_status": "reached_stub",
  "reached": true,
  "implemented": false,
  "artifact": null,
  "validated": false,
  "publish_eligible": false
}
```

This validates semantic routing and deterministic binding only. It does not
claim SDK execution or produce a placeholder media file.
