from pathlib import Path

from starlette.testclient import TestClient

from live_photo_agent.api import app
from live_photo_agent.config import settings
from live_photo_agent.web_runtime import router as web_router
from live_photo_agent.web_runtime.semantic_asset_index import (
    SemanticAssetMatch,
    SemanticAssetRetrieval,
)
from live_photo_agent.web_runtime.text_interaction import (
    ModelToolCall,
    SemanticRouteDecision,
    TextInteractionService,
)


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
    assert catalog.json()["protocol_version"] == 3
    assert catalog.json()["execution_mode"] == "null_stub"
    assert catalog.json()["planner_dispatch_connected"] is True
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


class _RetrievalPlanner:
    def route(self, query, media, history=None):
        return SemanticRouteDecision(
            family="STYLE",
            instruction="黑白滤镜",
            asset_query="猫",
            requested_count=1,
        )

    def bind_tool(self, query, route, media, candidates):
        assert media.media_kind == "LIVE_PHOTO"
        assert media.asset_count == 1
        assert "live_photo_filter_effect" in {item.tool_id for item in candidates}
        return ModelToolCall(
            tool_id="live_photo_filter_effect",
            arguments={"effect": "黑白"},
        )


class _FakeSemanticIndex:
    def search(self, library_root, assets, query, *, k):
        assert query == "猫"
        assert k == 1
        return SemanticAssetRetrieval(
            query=query,
            requested_count=k,
            model="test/bge",
            index_file="/test/index.json",
            matches=[
                SemanticAssetMatch(
                    asset_id=assets[0].asset_id,
                    score=0.91,
                    summary="猫在移动",
                )
            ],
        )


def test_no_asset_edit_retrieves_host_assets_before_stub_dispatch(
    tmp_path: Path, monkeypatch
) -> None:
    root = configure_library(tmp_path, monkeypatch)
    monkeypatch.setattr(
        web_router,
        "_TEXT_SERVICE",
        TextInteractionService(planner=_RetrievalPlanner()),
    )
    monkeypatch.setattr(web_router, "semantic_asset_index", lambda: _FakeSemanticIndex())
    client = TestClient(app)
    created = client.post("/api/v2/sessions", json={"library_root": str(root)}).json()

    response = client.post(
        "/api/v2/chat/turn",
        json={
            "session_id": created["session_id"],
            "text": "给猫素材加黑白滤镜",
            "expected_revision": 0,
        },
    )
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["status"] == "stub_reached"
    assert result["retrieval"]["query"] == "猫"
    assert result["stub_result"]["bound_asset_ids"] == ["cat"]

    persisted = client.get(f"/api/v2/sessions/{created['session_id']}").json()
    assert persisted["source_asset_ids"] == ["cat"]
    assert persisted["selected_asset_ids"] == ["cat"]
    assert len(persisted["messages"]) == 2
    assert persisted["tool_events"][-1]["retrieval"]["matches"][0]["asset_id"] == "cat"


def test_text_turn_commits_client_selection_message_and_audit_once(
    tmp_path: Path, monkeypatch
) -> None:
    root = configure_library(tmp_path, monkeypatch)
    monkeypatch.setattr(
        web_router,
        "_TEXT_SERVICE",
        TextInteractionService(planner=_RetrievalPlanner()),
    )
    client = TestClient(app)
    created = client.post("/api/v2/sessions", json={"library_root": str(root)}).json()

    response = client.post(
        "/api/v2/chat/turn",
        json={
            "session_id": created["session_id"],
            "text": "给这张素材加黑白滤镜",
            "selected_asset_ids": ["cat"],
            "expected_revision": 0,
        },
    )
    assert response.status_code == 200
    assert response.json()["session_revision"] == 1
    persisted = client.get(f"/api/v2/sessions/{created['session_id']}").json()
    assert persisted["revision"] == 1
    assert persisted["source_asset_ids"] == ["cat"]
    assert len(persisted["messages"]) == 2
    assert len(persisted["tool_events"]) == 1
    assert persisted["tool_events"][0]["client_selected_asset_ids"] == ["cat"]
    assert "没有执行手机 SDK" in persisted["messages"][-1]["text"]


class _FailingPlanner:
    def route(self, query, media, history=None):
        raise RuntimeError("planner exploded")


def test_failed_text_turn_is_persisted_and_returns_new_revision(
    tmp_path: Path, monkeypatch
) -> None:
    root = configure_library(tmp_path, monkeypatch)
    monkeypatch.setattr(
        web_router,
        "_TEXT_SERVICE",
        TextInteractionService(planner=_FailingPlanner()),
    )
    client = TestClient(app)
    created = client.post("/api/v2/sessions", json={"library_root": str(root)}).json()

    response = client.post(
        "/api/v2/chat/turn",
        json={
            "session_id": created["session_id"],
            "text": "这轮会失败但必须留痕",
            "selected_asset_ids": [],
            "expected_revision": 0,
        },
    )
    assert response.status_code == 503
    assert response.json()["session_revision"] == 1
    persisted = client.get(f"/api/v2/sessions/{created['session_id']}").json()
    assert persisted["revision"] == 1
    assert persisted["last_query"] == "这轮会失败但必须留痕"
    assert persisted["last_error"] == "planner exploded"
    assert persisted["tool_events"][-1]["status"] == "error"
    assert persisted["tool_events"][-1]["error"]["kind"] == "runtime_unavailable"
    assert [message["role"] for message in persisted["messages"]] == ["user", "assistant"]
