from pathlib import Path

import pytest

from live_photo_agent.web_runtime.sessions import (
    InvalidSessionState,
    SessionRevisionConflict,
    WebSessionStore,
    WebTaskStatus,
)


def test_session_facts_persist_and_revision_conflicts_fail(tmp_path: Path) -> None:
    path = tmp_path / "sessions.json"
    store = WebSessionStore(path)
    session = store.create(tmp_path / "library")

    session = store.replace_assets(
        session.session_id,
        ["a", "b", "a"],
        known_asset_ids={"a", "b", "c"},
        expected_revision=0,
    )
    assert session.source_asset_ids == ["a", "b"]
    assert session.revision == 1
    assert session.task_status == WebTaskStatus.ASSETS_SELECTED

    session = store.set_selection(
        session.session_id,
        ["b"],
        expected_revision=1,
    )
    session = store.set_layout(
        session.session_id,
        {"items": [{"asset_id": "a"}, {"asset_id": "b"}]},
        expected_revision=2,
    )
    assert session.revision == 3
    assert session.task_status == WebTaskStatus.READY_FOR_EDIT

    restored = WebSessionStore(path).get(session.session_id)
    assert restored.selected_asset_ids == ["b"]
    assert restored.layout_context == {"items": [{"asset_id": "a"}, {"asset_id": "b"}]}

    with pytest.raises(SessionRevisionConflict):
        store.set_selection(session.session_id, ["a"], expected_revision=1)


def test_selection_and_layout_cannot_invent_asset_ids(tmp_path: Path) -> None:
    store = WebSessionStore(tmp_path / "sessions.json")
    session = store.create(tmp_path / "library")
    session = store.replace_assets(
        session.session_id,
        ["a"],
        known_asset_ids={"a"},
    )

    with pytest.raises(InvalidSessionState):
        store.set_selection(session.session_id, ["invented"])
    with pytest.raises(InvalidSessionState):
        store.set_layout(
            session.session_id,
            {"items": [{"asset_id": "invented"}]},
        )


def test_replacing_cast_clears_stale_layout_and_artifacts(tmp_path: Path) -> None:
    store = WebSessionStore(tmp_path / "sessions.json")
    session = store.create(tmp_path / "library")
    session = store.replace_assets(session.session_id, ["a", "b"], known_asset_ids={"a", "b"})
    session = store.set_selection(session.session_id, ["b"])
    session = store.set_layout(session.session_id, {"items": [{"asset_id": "b"}]})

    session = store.replace_assets(
        session.session_id,
        ["a"],
        known_asset_ids={"a", "b"},
    )

    assert session.selected_asset_ids == []
    assert session.layout_context is None
    assert session.active_artifact_id is None


def test_text_turn_messages_and_audit_persist_together(tmp_path: Path) -> None:
    store = WebSessionStore(tmp_path / "sessions.json")
    session = store.create(tmp_path / "library")
    session = store.record_text_turn(
        session.session_id,
        user_text="你好",
        assistant_text="你好，我是 Live Photo Agent。",
        event={"kind": "text_interaction_turn", "status": "reply"},
        expected_revision=0,
    )
    restored = WebSessionStore(tmp_path / "sessions.json").get(session.session_id)
    assert [(item.role, item.text) for item in restored.messages] == [
        ("user", "你好"),
        ("assistant", "你好，我是 Live Photo Agent。"),
    ]
    assert restored.tool_events[-1]["status"] == "reply"
    assert restored.last_query == "你好"


def test_text_turn_with_unchanged_cast_keeps_layout_context(tmp_path: Path) -> None:
    store = WebSessionStore(tmp_path / "sessions.json")
    session = store.create(tmp_path / "library")
    session = store.replace_assets(
        session.session_id,
        ["a"],
        known_asset_ids={"a"},
        expected_revision=0,
    )
    session = store.set_layout(
        session.session_id,
        {"items": [{"asset_id": "a"}]},
        expected_revision=1,
    )
    session = store.record_text_turn(
        session.session_id,
        user_text="继续",
        assistant_text="继续处理。",
        event={"kind": "text_interaction_turn", "status": "reply"},
        resolved_asset_ids=["a"],
        expected_revision=2,
    )
    assert session.revision == 3
    assert session.layout_context == {"items": [{"asset_id": "a"}]}
