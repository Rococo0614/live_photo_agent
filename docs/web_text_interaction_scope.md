# Web pure-text interaction scope

## Frozen modules

The following existing UI modules are out of scope and keep their current
interaction paths:

1. mouse-selected region / layout editing;
2. VLM template parsing.

This phase changes only the third pure-text module.
The Qwen3-VL pre-tagging job runs as a separate offline process; it does not
replace the existing model-generic template-parser UI or its interaction path.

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

## Implemented text flow

```text
revisioned server session (selected IDs may be empty)
→ one turn request carries the client selection snapshot
→ Qwen semantic family + asset_query/requested_count route
→ host BGE retrieval from audited VLM tags when no IDs are selected
→ host media/count filtering (maximum 10 candidates)
→ Qwen native function-call using Android tool IDs
→ host asset-ID binding
→ audited null stub
→ one atomic commit of resolved assets + messages + audit
```

An empty session remains conversational: greetings and capability questions go
directly to the shared Qwen planner. For an edit request, Qwen extracts only the
semantic asset query and requested count; the host runs pinned BGE retrieval,
validates current fingerprints, binds real IDs, then performs media/count tool
filtering. A deictic request with no searchable description, an empty match set,
or incompatible arity ends as `needs_assets`; no stub is called.

User and assistant messages are persisted atomically with the turn audit in the
revisioned server session. The six most recent messages are included in the next
semantic-route prompt. A real-model two-turn no-asset check remembered the name
“小明” across requests.

The browser and backend also negotiate text protocol `v3`. A stale backend is
shown as a restart-required mismatch and the send control stays disabled. Failed
planner/runtime turns are persisted with their query, error kind, assistant
message and resulting revision instead of disappearing from the interaction
record. Successful null-stub turns store a natural-language, non-execution
message rather than feeding `stub:<tool_id>` back into model history. A tab
reload restores the same server session from `sessionStorage`.

The browser never sends media paths to the model, and model tool schemas do not
contain asset-ID, path, URI or output-directory fields.

## Acceptance evidence

- 3 converted 3840×2160 Live Photos from
  `LianeMarilin/4k-video-annotations@d1ddfc98...`;
- model/API matrix: conversation, filter, reverse, cover, motion, transition and
  vertical stack — 7/7 passed;
- browser E2E started with no selected assets, completed a normal conversation,
  extracted `asset_query=雨中攀爬金属结构的恐龙`, retrieved `dinosaur_climb`
  through BGE (score `0.747225`), and rendered
  `live_photo_filter_effect → reached_stub → artifact=null` with no page errors.
- Qwen3-VL-4B-Instruct sampled `0/33/66/100%`, packed the frames into the same
  512×512 temporal grid used by the phone, and persisted
  summary/theme/scene/subject/motion/search tags for 3/3 assets. Filenames were
  not included in the VLM prompt. BGE embeddings were also built for 3/3 assets.
- a separate real-model no-asset API run persisted the retrieved host asset ID
  and complete route/retrieval/stub audit in one revision.
- browser E2E completed two turns at revision `2` (not the previous six), then
  reloaded and restored the same session and natural-language history.

```text
/mnt/ssd/lpa-web-v2-state/logs/text-turn-e2e-matrix-final-v3.json
/mnt/ssd/lpa-web-v2-state/browser-e2e/report.json
/mnt/ssd/lpa-web-v2-state/browser-e2e/text-interaction-pass.png
/mnt/ssd/lpa-web-v2-state/logs/no-asset-needs-description-e2e.json
/mnt/ssd/lpa-web-v2-state/logs/no-asset-multiturn-e2e.json
/mnt/ssd/lpa-web-v2-state/logs/no-asset-bge-stub-e2e.json
/mnt/ssd/lpa-web-v2-state/logs/livephoto-tagging-report.json
```
