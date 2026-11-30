from pathlib import Path
import json
import re

import pytest

from live_photo_agent.web_runtime.mobile_tool_stubs import (
    MOBILE_SDK_TOOL_STUBS_BY_ID,
    MobileSdkNullExecutor,
    model_tool_schema,
    stub_audit_event,
)
from live_photo_agent.web_runtime.model_identity import (
    PLANNER_REPO_ID,
    PLANNER_REVISION,
    planner_manifest_matches,
    shared_planner_identity,
)
from live_photo_agent.web_runtime.sessions import InvalidSessionState, WebSessionStore


def test_shared_model_identity_matches_phone_production_baseline() -> None:
    identity = shared_planner_identity()
    assert PLANNER_REPO_ID == "Qwen/Qwen3-4B-Instruct-2507"
    assert PLANNER_REVISION == "cdbee75f17c01a7cc42f958dc650907174af0554"
    assert identity.thinking_mode == "non-thinking"
    assert identity.mobile_format == "W4A16 QNN/Genie"
    lock = json.loads(
        (Path(__file__).parents[1] / "docs/planner_model_lock.json").read_text(encoding="utf-8")
    )
    assert lock["repo_id"] == PLANNER_REPO_ID
    assert lock["revision"] == PLANNER_REVISION
    assert lock["mobile"]["format"] == "qnn_genie_w4a16"


def test_download_manifest_prevents_thinking_model_substitution(tmp_path: Path) -> None:
    for name in (
        "config.json",
        "model.safetensors.index.json",
        "model-00001-of-00003.safetensors",
        "model-00002-of-00003.safetensors",
        "model-00003-of-00003.safetensors",
    ):
        (tmp_path / name).write_text("stub")
    (tmp_path / "download-manifest.json").write_text(
        '{"repo_id":"Qwen/Qwen3-4B-Thinking-2507",'
        '"revision":"cdbee75f17c01a7cc42f958dc650907174af0554"}'
    )
    assert planner_manifest_matches(tmp_path) is False

    (tmp_path / "download-manifest.json").write_text(
        '{"repo_id":"Qwen/Qwen3-4B-Instruct-2507",'
        '"revision":"cdbee75f17c01a7cc42f958dc650907174af0554"}'
    )
    assert planner_manifest_matches(tmp_path) is True


def test_phone_sdk_catalog_uses_android_tool_ids() -> None:
    expected = {
        "video_mirror", "video_blur", "video_timeline_effect", "video_motion_effect",
        "video_transition", "video_fit_band", "video_crop_band", "video_vertical_stack",
        "video_dynamic_sticker", "video_border_watermark", "video_filter", "video_speed",
        "video_reverse", "brighten", "sharpen", "denoise", "color_tone",
        "portrait_beauty", "live_photo_filter_effect", "live_photo_motion_effect",
        "set_display_frame", "live_xdr_process",
    }
    assert set(MOBILE_SDK_TOOL_STUBS_BY_ID) == expected
    assert all(spec.execution_mode == "null_stub" for spec in MOBILE_SDK_TOOL_STUBS_BY_ID.values())
    android_registry = (
        Path(__file__).parents[1]
        / "android/app/src/main/java/com/vivo/lpa/MobileToolRegistry.kt"
    ).read_text(encoding="utf-8")
    android_ids = set(re.findall(r'MobileToolSpec\(\s*"([^"]+)"', android_registry))
    assert expected <= android_ids
    video_filter_schema = model_tool_schema(MOBILE_SDK_TOOL_STUBS_BY_ID["video_filter"])
    assert video_filter_schema["function"]["name"] == "video_filter"
    assert video_filter_schema["function"]["parameters"]["properties"]["effect"]["type"] == "string"


def test_stub_binds_host_assets_and_returns_no_artifact(tmp_path: Path) -> None:
    store = WebSessionStore(tmp_path / "sessions.json")
    session = store.create(tmp_path / "library")
    session = store.replace_assets(session.session_id, ["a", "b"], known_asset_ids={"a", "b"})
    session = store.set_selection(session.session_id, ["b"])

    result = MobileSdkNullExecutor().invoke(
        "video_filter",
        session,
        {"effect": "黑白", "asset_ids": ["invented"]},
    )

    assert result.reached is True
    assert result.implemented is False
    assert result.artifact is None
    assert result.publish_eligible is False
    assert result.bound_asset_ids == ["b"]
    assert result.resolved_arguments["asset_ids"] == ["b"]
    event = stub_audit_event(result)
    assert event["kind"] == "mobile_sdk_stub_reached"
    assert event["artifact"] is None


def test_multi_input_stub_checks_session_scope(tmp_path: Path) -> None:
    store = WebSessionStore(tmp_path / "sessions.json")
    session = store.create(tmp_path / "library")
    session = store.replace_assets(session.session_id, ["a"], known_asset_ids={"a"})

    with pytest.raises(InvalidSessionState):
        MobileSdkNullExecutor().invoke("video_transition", session, {"effect": "fade"})
