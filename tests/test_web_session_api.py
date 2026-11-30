from pathlib import Path

from starlette.testclient import TestClient

from live_photo_agent.api import app
from live_photo_agent.config import settings


def configure_library(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "DCIM"
    root.mkdir()
    (root / "cat.jpg").write_bytes(b"\xff\xd8cat\xff\xd9")
    (root / "cat.mp4").write_bytes(b"\x00\x00\x00\x18ftypisom")
    monkeypatch.setattr(settings, "default_library_root", root)
    monkeypatch.setattr(settings, "web_session_store_file", tmp_path / "sessions.json")
    monkeypatch.setattr(settings, "album_catalog_file", tmp_path / "catalog.json")
    monkeypatch.setattr(settings, "album_operation_log_file", tmp_path / "operations.jsonl")
    monkeypatch.setattr(settings, "album_preprocess_index_file", tmp_path / "index.jsonl")
    monkeypatch.setattr(settings, "local_model_dir", None)
    monkeypatch.setattr(settings, "vlm_model_dir", None)
    monkeypatch.setattr(settings, "embedding_model_dir", None)
    return root


def test_readiness_and_server_owned_session_state(tmp_path: Path, monkeypatch) -> None:
    root = configure_library(tmp_path, monkeypatch)
    client = TestClient(app)

    ready = client.get("/api/readiness")
    assert ready.status_code == 200
    assert ready.json()["runtime_mode"] == "deterministic"
    assert ready.json()["components"]["library"]["status"] == "ready"

    bootstrap = client.get("/api/ui/bootstrap").json()
    asset_id = bootstrap["assets"][0]["asset_id"]
    created = client.post("/api/v2/sessions", json={"library_root": str(root)})
    assert created.status_code == 200
    session = created.json()

    cast = client.put(
        f"/api/v2/sessions/{session['session_id']}/assets",
        json={"asset_ids": [asset_id], "expected_revision": 0},
    )
    assert cast.status_code == 200
    assert cast.json()["source_asset_ids"] == [asset_id]

    selection = client.put(
        f"/api/v2/sessions/{session['session_id']}/selection",
        json={"selected_asset_ids": [asset_id], "expected_revision": 1},
    )
    assert selection.status_code == 200

    layout = client.put(
        f"/api/v2/sessions/{session['session_id']}/layout",
        json={
            "layout_context": {"items": [{"asset_id": asset_id}]},
            "expected_revision": 2,
        },
    )
    assert layout.status_code == 200
    assert layout.json()["revision"] == 3

    conflict = client.put(
        f"/api/v2/sessions/{session['session_id']}/selection",
        json={"selected_asset_ids": [], "expected_revision": 1},
    )
    assert conflict.status_code == 409

    invented = client.put(
        f"/api/v2/sessions/{session['session_id']}/selection",
        json={"selected_asset_ids": ["invented"], "expected_revision": 3},
    )
    assert invented.status_code == 400

    model = client.get("/api/v2/chat/model")
    assert model.status_code == 200
    assert model.json()["repo_id"] == "Qwen/Qwen3-4B-Instruct-2507"
    assert model.json()["revision"] == "cdbee75f17c01a7cc42f958dc650907174af0554"

    catalog = client.get("/api/v2/chat/mobile-tool-stubs")
    assert catalog.status_code == 200
    assert catalog.json()["execution_mode"] == "null_stub"
    assert catalog.json()["planner_dispatch_connected"] is False
    assert len(catalog.json()["tools"]) == 22

    invoked = client.post(
        "/api/v2/chat/mobile-tool-stubs/video_filter/invoke",
        json={
            "session_id": session["session_id"],
            "arguments": {"effect": "黑白", "asset_ids": ["invented"]},
            "expected_revision": 3,
        },
    )
    assert invoked.status_code == 200
    result = invoked.json()["result"]
    assert result["dispatch_status"] == "reached_stub"
    assert result["implemented"] is False
    assert result["artifact"] is None
    assert result["bound_asset_ids"] == [asset_id]
    assert result["resolved_arguments"]["asset_ids"] == [asset_id]

    persisted = client.get(f"/api/v2/sessions/{session['session_id']}").json()
    assert persisted["revision"] == 4
    assert persisted["tool_events"][-1]["tool_id"] == "video_filter"
    assert persisted["tool_events"][-1]["artifact"] is None
