from pathlib import Path

import pytest

from live_photo_agent.config import Settings
from live_photo_agent.web_runtime.paths import (
    PathOutsideAllowedRoots,
    require_allowed_path,
    resolve_library_root,
)
from live_photo_agent.web_runtime.readiness import ComponentStatus, probe_readiness


def settings_for(tmp_path: Path, **updates) -> Settings:
    values = {
        "default_library_root": tmp_path / "DCIM",
        "agent_work_dir": tmp_path / "work",
        "web_session_store_file": tmp_path / "sessions.json",
        "local_model_dir": None,
        "vlm_model_dir": None,
        "embedding_model_dir": None,
    }
    values.update(updates)
    return Settings(**values)


def test_missing_models_select_honest_deterministic_mode(tmp_path: Path) -> None:
    config = settings_for(tmp_path)

    snapshot = probe_readiness(config)

    assert snapshot.runtime_mode == "deterministic"
    assert snapshot.status == "degraded"
    assert snapshot.components["planner"].status == ComponentStatus.NOT_CONFIGURED
    assert snapshot.components["vlm"].status == ComponentStatus.NOT_CONFIGURED
    assert snapshot.components["embedding"].status == ComponentStatus.NOT_CONFIGURED
    assert snapshot.capabilities["agent_chat"] is False
    assert snapshot.capabilities["vlm_template_parse"] is False


def test_configured_but_incomplete_model_is_unavailable(tmp_path: Path) -> None:
    model = tmp_path / "planner"
    model.mkdir()
    (model / "config.json").write_text("{}")
    config = settings_for(tmp_path, local_model_dir=model)

    snapshot = probe_readiness(config)

    planner = snapshot.components["planner"]
    assert planner.status == ComponentStatus.UNAVAILABLE
    assert "model weights" in planner.detail


def test_library_never_falls_back_to_workspace_and_media_is_allowlisted(tmp_path: Path) -> None:
    config = settings_for(tmp_path)
    requested = config.default_library_root

    assert resolve_library_root(None, config) == requested.resolve()
    with pytest.raises(PathOutsideAllowedRoots):
        require_allowed_path(tmp_path.parent / "secret.txt", config)

    requested.mkdir()
    media = requested / "photo.jpg"
    media.write_bytes(b"jpeg")
    assert require_allowed_path(media, config) == media.resolve()
