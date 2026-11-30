# Web Live Photo artifact preview

Generated desktop exports can be shown in the HTML console without claiming
that a browser natively supports vivo or Apple Live Photo containers.

## Flow

```text
agent export_mp4
→ cover JPEG + normalized motion MP4 + validated packed JPG
→ server-owned WebArtifactStore registration
→ AgentResponse.web_artifacts (URLs only; no filesystem paths)
→ result card shows the cover
→ viewer link opens /artifacts/{artifact_id}
→ HTML <video> streams the parsed MP4 with the cover as poster
```

The viewer also exposes a download link for the packed Live Photo JPG. If Live
Photo packing failed but a valid MP4 exists, the registry generates a midpoint
cover and exposes a video-only artifact instead.

## Endpoints

```text
GET /api/v2/artifacts/{artifact_id}
GET /api/v2/artifacts/{artifact_id}/cover
GET /api/v2/artifacts/{artifact_id}/motion
GET /api/v2/artifacts/{artifact_id}/download
GET /artifacts/{artifact_id}
```

Artifact IDs resolve only through the persistent server registry. Every file is
revalidated under `LPA_AGENT_WORK_DIR` before serving; local paths are never
returned to the browser.
