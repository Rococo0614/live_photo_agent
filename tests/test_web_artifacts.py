from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

import live_photo_agent.api as api_module
from live_photo_agent.api import app, web_artifact_store
from live_photo_agent.config import settings
from live_photo_agent.models import AgentResponse, ExecutionPlan, ToolName, ToolResult
from live_photo_agent.web_runtime.artifacts import (
    WebArtifactStore,
    collect_agent_artifacts,
)


JPEG = b"\xff\xd8cover-bytes\xff\xd9"
MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"


def _write_live_artifact(root: Path) -> tuple[Path, Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    cover = root / "demo_cover.jpg"
    motion = root / "demo_motion.mp4"
    container = root / "demo.jpg"
    cover.write_bytes(JPEG)
    motion.write_bytes(MP4)
    container.write_bytes(JPEG + MP4)
    return container, cover, motion


def test_artifact_store_unpacks_container_and_never_exposes_paths(tmp_path: Path) -> None:
    settings.agent_work_dir.mkdir(parents=True, exist_ok=True)
    container, _, _ = _write_live_artifact(settings.agent_work_dir / "live_photo")
    store = WebArtifactStore(settings)

    record = store.register(container_path=container, title="测试 Live Photo")
    descriptor = record.public_descriptor()

    assert record.kind == "live_photo"
    assert Path(record.cover_path).read_bytes() == JPEG
    assert Path(record.motion_path).read_bytes() == MP4
    assert descriptor["viewer_url"] == f"/artifacts/{record.artifact_id}"
    assert not any("path" in key for key in descriptor)

    outside = tmp_path / "outside.mp4"
    outside.write_bytes(MP4)
    with pytest.raises(ValueError, match="outside"):
        store.register(motion_path=outside)


def test_artifact_http_viewer_serves_cover_motion_and_download() -> None:
    settings.agent_work_dir.mkdir(parents=True, exist_ok=True)
    container, cover, motion = _write_live_artifact(settings.agent_work_dir / "exports")
    record = web_artifact_store().register(
        container_path=container,
        cover_path=cover,
        motion_path=motion,
        title="网页预览",
    )
    client = TestClient(app)

    metadata = client.get(f"/api/v2/artifacts/{record.artifact_id}")
    assert metadata.status_code == 200
    assert metadata.json()["title"] == "网页预览"
    assert client.get(metadata.json()["cover_url"]).content == JPEG
    motion_response = client.get(metadata.json()["motion_url"])
    assert motion_response.status_code == 200
    assert motion_response.headers["content-type"].startswith("video/mp4")
    assert motion_response.content == MP4
    assert client.get(metadata.json()["download_url"]).content == JPEG + MP4

    viewer = client.get(metadata.json()["viewer_url"])
    assert viewer.status_code == 200
    assert "网页预览" in viewer.text
    assert "<video controls" in viewer.text
    assert "Live Photo 封面" in viewer.text


def test_agent_output_collector_registers_live_photo_once() -> None:
    settings.agent_work_dir.mkdir(parents=True, exist_ok=True)
    container, cover, motion = _write_live_artifact(settings.agent_work_dir / "run")
    live_payload = {
        "status": "ok",
        "output_path": str(container),
        "cover_path": str(cover),
        "motion_video_path": str(motion),
        "validation": {"valid": True},
    }
    response = SimpleNamespace(
        tool_results=[
            SimpleNamespace(
                tool=SimpleNamespace(value="export_mp4"),
                payload={"output_path": str(motion), "live_photo": live_payload},
            )
        ],
        context={
            "export": {
                "output_path": str(motion),
                "live_photo_output_path": str(container),
            }
        },
    )

    descriptors = collect_agent_artifacts(response, WebArtifactStore(settings))
    assert len(descriptors) == 1
    assert descriptors[0]["kind"] == "live_photo"
    assert descriptors[0]["validation"] == {"valid": True}


class _FakeMediaOps:
    def probe_video(self, path):
        return {"duration_ms": 2400}

    def extract_cover_jpeg(self, video_path, output_path, timestamp_ms):
        assert timestamp_ms == 1200
        Path(output_path).write_bytes(JPEG)


def test_direct_layout_final_video_gets_cover_and_viewer_descriptor() -> None:
    settings.agent_work_dir.mkdir(parents=True, exist_ok=True)
    motion = settings.agent_work_dir / "layout" / "final.mp4"
    motion.parent.mkdir(parents=True, exist_ok=True)
    motion.write_bytes(MP4)
    response = SimpleNamespace(
        tool_results=[],
        context={"final_video": str(motion)},
    )

    descriptors = collect_agent_artifacts(
        response,
        WebArtifactStore(settings, media_ops=_FakeMediaOps()),
    )
    assert len(descriptors) == 1
    assert descriptors[0]["kind"] == "video"
    record = WebArtifactStore(settings).get(str(descriptors[0]["artifact_id"]))
    assert Path(record.cover_path).read_bytes() == JPEG


def test_agent_execute_response_includes_browser_artifact_links(monkeypatch) -> None:
    settings.agent_work_dir.mkdir(parents=True, exist_ok=True)
    container, cover, motion = _write_live_artifact(settings.agent_work_dir / "api-run")
    response = AgentResponse(
        plan=ExecutionPlan(user_goal="导出", intent="triptych_export"),
        context={},
        tool_results=[
            ToolResult(
                tool=ToolName.EXPORT_MP4,
                success=True,
                payload={
                    "output_path": str(motion),
                    "live_photo": {
                        "status": "ok",
                        "output_path": str(container),
                        "cover_path": str(cover),
                        "motion_video_path": str(motion),
                        "validation": {"valid": True},
                    },
                },
            )
        ],
        final_response="完成",
        memory_updates=[],
        review="",
    )

    class FakeAgent:
        def _dialog_state_for(self, request):
            return SimpleNamespace(turn_count=0, last_asset_ids=[])

        def execute(self, request):
            return response.model_copy(deep=True)

    monkeypatch.setattr(api_module, "agent", FakeAgent())
    client = TestClient(app)
    result = client.post(
        "/agent/execute",
        json={
            "user_id": "artifact-test",
            "text": "导出",
            "library_root": str(settings.agent_work_dir),
        },
    )
    assert result.status_code == 200
    artifacts = result.json()["web_artifacts"]
    assert len(artifacts) == 1
    assert artifacts[0]["viewer_url"].startswith("/artifacts/")
    assert "path" not in artifacts[0]
