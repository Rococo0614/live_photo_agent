from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from html import escape
import json
import os
from pathlib import Path
from threading import RLock
from uuid import uuid4

from pydantic import BaseModel, Field

from ..capability.live_photo_cli import is_live_photo_container, unpack_motion_photo
from ..config import Settings, settings
from ..foundation.media_ops import MediaOps, MediaOpsError
from ..models import AgentResponse


class WebArtifactRecord(BaseModel):
    artifact_id: str
    kind: str
    title: str
    container_path: str | None = None
    cover_path: str
    motion_path: str
    source: str = "agent_export"
    validation: dict[str, object] = Field(default_factory=dict)
    created_at: str = Field(default_factory=lambda: _now())

    def public_descriptor(self) -> dict[str, object]:
        base = f"/api/v2/artifacts/{self.artifact_id}"
        return {
            "artifact_id": self.artifact_id,
            "kind": self.kind,
            "title": self.title,
            "source": self.source,
            "created_at": self.created_at,
            "validation": self.validation,
            "viewer_url": f"/artifacts/{self.artifact_id}",
            "cover_url": f"{base}/cover",
            "motion_url": f"{base}/motion",
            "download_url": f"{base}/download",
            "download_format": "live_photo_jpg" if self.container_path else "mp4",
        }


class WebArtifactStore:
    """Persistent, ID-addressed registry for browser-safe generated media."""

    def __init__(
        self,
        config: Settings = settings,
        media_ops: MediaOps | None = None,
    ) -> None:
        self.config = config
        self.path = Path(config.web_artifact_store_file).expanduser().resolve()
        self.output_root = Path(config.agent_work_dir).expanduser().resolve()
        self.media_ops = media_ops or MediaOps()
        self._lock = RLock()

    def register(
        self,
        *,
        container_path: str | Path | None = None,
        cover_path: str | Path | None = None,
        motion_path: str | Path | None = None,
        title: str = "",
        source: str = "agent_export",
        validation: dict[str, object] | None = None,
    ) -> WebArtifactRecord:
        container = self._owned_file(container_path) if container_path else None
        motion = self._owned_file(motion_path) if motion_path else None
        cover = self._owned_file(cover_path) if cover_path else None
        primary = container or motion
        if primary is None:
            raise ValueError("generated artifact has neither Live Photo container nor motion video")
        if container is not None and not is_live_photo_container(container):
            raise ValueError(f"generated container is not a valid embedded Live Photo: {container}")

        artifact_id = _artifact_id(primary)
        preview_dir = self.output_root / "web_artifact_previews" / artifact_id
        if container is not None and (cover is None or motion is None):
            unpacked_cover, unpacked_motion = unpack_motion_photo(container, out_dir=preview_dir)
            cover = cover or unpacked_cover.resolve()
            motion = motion or unpacked_motion.resolve()
        if motion is None:
            raise ValueError("generated artifact has no playable motion track")
        if cover is None:
            preview_dir.mkdir(parents=True, exist_ok=True)
            cover = preview_dir / "cover.jpg"
            probe = self.media_ops.probe_video(motion)
            midpoint = max(int(probe.get("duration_ms", 0)) // 2, 0)
            self.media_ops.extract_cover_jpeg(motion, cover, timestamp_ms=midpoint)
            cover = cover.resolve()

        record = WebArtifactRecord(
            artifact_id=artifact_id,
            kind="live_photo" if container is not None else "video",
            title=title.strip() or primary.stem,
            container_path=str(container) if container is not None else None,
            cover_path=str(cover),
            motion_path=str(motion),
            source=source,
            validation=dict(validation or {}),
        )
        with self._lock:
            records = self._load()
            previous = records.get(artifact_id)
            if previous is not None:
                record.created_at = previous.created_at
                if not record.validation:
                    record.validation = previous.validation
                if record.source.startswith("context."):
                    record.source = previous.source
            records[artifact_id] = record
            self._write(records)
        return record.model_copy(deep=True)

    def get(self, artifact_id: str) -> WebArtifactRecord:
        with self._lock:
            record = self._load().get(artifact_id)
        if record is None:
            raise KeyError(artifact_id)
        # Re-validate ownership and existence on every serve boundary.
        self._owned_file(record.cover_path)
        self._owned_file(record.motion_path)
        if record.container_path:
            self._owned_file(record.container_path)
        return record.model_copy(deep=True)

    def media_path(self, artifact_id: str, media: str) -> Path:
        record = self.get(artifact_id)
        raw = {
            "cover": record.cover_path,
            "motion": record.motion_path,
            "download": record.container_path or record.motion_path,
        }.get(media)
        if not raw:
            raise KeyError(f"{artifact_id}:{media}")
        return self._owned_file(raw)

    def _owned_file(self, raw: str | Path) -> Path:
        candidate = Path(raw).expanduser().resolve()
        try:
            candidate.relative_to(self.output_root)
        except ValueError as exc:
            raise ValueError(f"artifact path is outside the generated-media root: {candidate}") from exc
        if not candidate.is_file():
            raise FileNotFoundError(candidate)
        return candidate

    def _load(self) -> dict[str, WebArtifactRecord]:
        if not self.path.is_file():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            rows = payload.get("artifacts", {}) if isinstance(payload, dict) else {}
            return {
                str(artifact_id): WebArtifactRecord.model_validate(value)
                for artifact_id, value in rows.items()
            }
        except (OSError, ValueError, TypeError) as exc:
            raise ValueError(f"invalid web artifact store: {self.path}") from exc

    def _write(self, records: dict[str, WebArtifactRecord]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "artifacts": {
                key: value.model_dump(mode="json") for key, value in records.items()
            },
        }
        temporary = self.path.with_name(f".{self.path.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)


def collect_agent_artifacts(
    response: AgentResponse,
    store: WebArtifactStore,
) -> list[dict[str, object]]:
    candidates: list[dict[str, object]] = []
    for result in response.tool_results:
        tool_id = getattr(result.tool, "value", str(result.tool))
        payload = result.payload
        live_photo = payload.get("live_photo")
        live_ready = isinstance(live_photo, dict) and live_photo.get("status") == "ok"
        if live_ready:
            candidates.append(
                {
                    "container_path": live_photo.get("output_path"),
                    "cover_path": live_photo.get("cover_path"),
                    "motion_path": live_photo.get("motion_video_path"),
                    "validation": live_photo.get("validation", {}),
                    "source": tool_id,
                }
            )
        if tool_id == "export_mp4" and payload.get("output_path") and not live_ready:
            candidates.append(
                {
                    "motion_path": payload.get("output_path"),
                    "source": tool_id,
                }
            )
        if payload.get("final_video"):
            candidates.append(
                {
                    "motion_path": payload.get("final_video"),
                    "source": tool_id,
                }
            )

    export = response.context.get("export", {})
    if isinstance(export, dict):
        container = export.get("live_photo_output_path")
        motion = export.get("output_path")
        if container or motion:
            candidates.append(
                {
                    "container_path": container,
                    "motion_path": motion if not container else None,
                    "source": "context.export",
                }
            )

    final_video = response.context.get("final_video")
    if final_video:
        candidates.append(
            {
                "motion_path": final_video,
                "source": "context.final_video",
            }
        )

    descriptors: list[dict[str, object]] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            record = store.register(**candidate)
        except (OSError, MediaOpsError, TypeError, ValueError) as exc:
            print(f"  [web-artifact] skipped generated output: {exc}")
            continue
        if record.artifact_id in seen:
            continue
        seen.add(record.artifact_id)
        descriptors.append(record.public_descriptor())
    return descriptors


def artifact_viewer_html(record: WebArtifactRecord) -> str:
    descriptor = record.public_descriptor()
    title = escape(record.title)
    cover_url = escape(str(descriptor["cover_url"]), quote=True)
    motion_url = escape(str(descriptor["motion_url"]), quote=True)
    download_url = escape(str(descriptor["download_url"]), quote=True)
    download_label = "下载 Live Photo 容器" if record.container_path else "下载 MP4"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · Live Photo 预览</title>
<style>
body{{margin:0;background:#07111f;color:#eef6ff;font-family:system-ui,sans-serif}}main{{max-width:980px;margin:auto;padding:28px}}
.grid{{display:grid;grid-template-columns:minmax(260px,1fr) minmax(320px,1.4fr);gap:20px}}.card{{background:#111c30;border:1px solid #2b3a55;border-radius:18px;padding:16px}}
img,video{{display:block;width:100%;max-height:72vh;object-fit:contain;border-radius:12px;background:#000}}h1{{font-size:22px}}p{{color:#9fb0c8}}
a{{display:inline-block;margin-top:18px;padding:11px 16px;border-radius:999px;background:#73c8ef;color:#06111e;text-decoration:none;font-weight:700}}
@media(max-width:760px){{.grid{{grid-template-columns:1fr}}}}
</style></head><body><main><h1>{title}</h1><p>左侧为导出封面；右侧播放器播放从 Live Photo 中解析出的运动轨。</p>
<div class="grid"><section class="card"><h2>封面</h2><img src="{cover_url}" alt="Live Photo 封面"></section>
<section class="card"><h2>运动视频</h2><video controls playsinline preload="metadata" poster="{cover_url}" src="{motion_url}"></video></section></div>
<a href="{download_url}" download>{download_label}</a></main></body></html>"""


def _artifact_id(path: Path) -> str:
    stat = path.stat()
    source = f"{path}:{stat.st_size}:{stat.st_mtime_ns}"
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
