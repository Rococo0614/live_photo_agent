from pathlib import Path

import pytest

from live_photo_agent.config import settings


@pytest.fixture(autouse=True)
def isolate_runtime_state(tmp_path: Path, monkeypatch):
    """Never let tests write into the configured production SSD state files."""
    monkeypatch.setattr(settings, "agent_work_dir", tmp_path / "agent_work")
    monkeypatch.setattr(settings, "memory_file", tmp_path / "agent_memory.json")
    monkeypatch.setattr(settings, "album_catalog_file", tmp_path / "album_catalog.json")
    monkeypatch.setattr(settings, "album_operation_log_file", tmp_path / "album_operations.jsonl")
    monkeypatch.setattr(settings, "album_preprocess_index_file", tmp_path / "album_preprocess_index.jsonl")
    monkeypatch.setattr(settings, "semantic_asset_index_file", tmp_path / "semantic_asset_index.json")
    monkeypatch.setattr(settings, "graph_run_log_file", tmp_path / "graph_runs.jsonl")
    monkeypatch.setattr(settings, "web_session_store_file", tmp_path / "web_sessions.json")
    monkeypatch.setattr(settings, "web_artifact_store_file", tmp_path / "web_artifacts.json")
