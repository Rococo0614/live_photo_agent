# Web Runtime v2 renovation plan

## Goal

Bring the web interaction contract in line with the Android app without copying
Android implementation details. Qwen owns semantic intent; the host owns asset
IDs, selection, layout, artifacts, validation, publication and component
readiness.

The mouse/region editor and template parser are frozen for this renovation.
Only the third pure-text interaction module adopts the new runtime.

## Non-negotiable rules

1. Missing models disable only their dependent capability; they never produce a
   fake successful plan.
2. Browser state is not authoritative. Every editing session has a server-owned,
   revisioned state snapshot.
3. Selection and layout may reference only assets in the current session cast.
4. Deterministic layout execution never round-trips geometry through an LLM.
5. Tool output must become a typed artifact before another tool can consume it.
6. A build or component test is not end-to-end media acceptance.

## Phases

### Phase 0 — honest model-optional shell (current)

- `/health` is liveness; `/api/readiness` reports API, FFmpeg, library, session
  store, Planner, VLM and embedding independently.
- Album scan can run without semantic enrichment.

### Phase 1 — server-owned interaction state (current)

- Session state persists cast asset IDs, selected IDs, layout, artifacts, task
  status and revision.
- Asset IDs are checked against the scanned library.
- Selection/layout references outside the cast are rejected.
- Revision conflicts return HTTP 409 instead of silently overwriting a newer UI
  state.

### Phase 2 — shared text planner and null-stub vertical slice

- Load the exact desktop HF variant of the phone's Instruct-2507 planner.
- Feed the model Android-compatible function names.
- Bind session asset IDs on the host and dispatch phone-only tools to audited
  null stubs.
- Assert that null stubs never create artifacts or become publishable.

### Phase 3 — mobile-style conversational editing

- Persist chat turns in the same server session.
- Add host-owned replace, swap, filter and recompose contracts.
- Expose only tools compatible with current media/count/selection/artifact.

### Phase 4 — optional model gateway

- Add local HF and OpenAI-compatible adapters behind one interface.
- Planner emits semantic operations only; host binds concrete IDs and arguments.
- BGE uses an explicitly configured local directory and high-recall expansion;
  no request-time downloads.

### Phase 5 — VLM and advanced review

- Incremental semantic indexing with explicit provenance/version.
- Private preview, accept/cancel/undo, and publication authorization.
- Generated artifacts remain non-publishable until their own acceptance gates
  are complete.
