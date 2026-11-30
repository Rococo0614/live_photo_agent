import json
from pathlib import Path

from live_photo_agent.config import settings
from live_photo_agent.foundation import LibraryService, OfflinePreprocessIndexer


def test_semantic_pass_only_touches_requested_library_root(tmp_path: Path, monkeypatch) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    for root, name in ((first, "a"), (second, "b")):
        (root / f"{name}.jpg").write_bytes(b"\xff\xd8x\xff\xd9")
        (root / f"{name}.mp4").write_bytes(b"\x00\x00\x00\x18ftypisom")
    monkeypatch.setattr(settings, "vlm_model_dir", tmp_path / "vlm")
    service = LibraryService()
    indexer = OfflinePreprocessIndexer(service)
    indexer.build(first)
    indexer.build(second)

    def fake_enrich(asset, base_summary):
        return {
            "content_tags": [asset.asset_id],
            "content_summary": f"summary-{asset.asset_id}",
            "semantic_signals": {"producer": "fake", "scene_tags": [asset.asset_id]},
            "coarse_semantics": {"scene": [asset.asset_id]},
            "provenance": {"semantic_producer": "fake"},
        }

    monkeypatch.setattr(indexer.vlm_analyzer, "enrich_summary", fake_enrich)
    report = indexer.enrich_semantics_pass(force=True, library_root=first)
    rows = [
        json.loads(line)
        for line in settings.album_preprocess_index_file.read_text().splitlines()
    ]
    by_root = {row["library_root"]: row["summary"] for row in rows}
    assert report == {"total": 1, "enriched": 1, "skipped": 0, "failed": 0}
    assert by_root[str(first.resolve())]["semantic_signals"]["producer"] == "fake"
    assert by_root[str(second.resolve())]["semantic_signals"] == {}


def test_semantic_pass_counts_vlm_failure_instead_of_persisting_filename_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "library"
    root.mkdir()
    (root / "filename_is_not_a_label.jpg").write_bytes(b"\xff\xd8x\xff\xd9")
    (root / "filename_is_not_a_label.mp4").write_bytes(b"\x00\x00\x00\x18ftypisom")
    monkeypatch.setattr(settings, "vlm_model_dir", tmp_path / "vlm")
    service = LibraryService()
    indexer = OfflinePreprocessIndexer(service)
    indexer.build(root)
    monkeypatch.setattr(
        indexer.vlm_analyzer,
        "enrich_summary",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("VLM failed")),
    )

    report = indexer.enrich_semantics_pass(force=True, library_root=root)
    row = json.loads(settings.album_preprocess_index_file.read_text().strip())
    assert report == {"total": 1, "enriched": 0, "skipped": 0, "failed": 1}
    assert row["summary"]["semantic_signals"] == {}
