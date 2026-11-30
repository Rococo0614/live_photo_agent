import json
from pathlib import Path

import numpy as np

from live_photo_agent.config import settings
from live_photo_agent.models import AssetPreprocessSummary, LivePhotoAsset
from live_photo_agent.web_runtime.embedding_identity import EMBEDDING_DIMENSION
from live_photo_agent.web_runtime.semantic_asset_index import SemanticAssetIndex


class FakeEmbedder:
    def encode(self, texts: list[str]) -> np.ndarray:
        rows = []
        for text in texts:
            vector = np.zeros(EMBEDDING_DIMENSION, dtype=np.float32)
            if "围栏" in text:
                vector[0] = 1.0
            elif "网格" in text or "蛇" in text:
                vector[1] = 1.0
            else:
                vector[2] = 1.0
            rows.append(vector)
        return np.asarray(rows)

    def release(self) -> None:
        pass


def _asset(tmp_path: Path, asset_id: str, summary: str, tags: list[str]) -> LivePhotoAsset:
    image = tmp_path / f"{asset_id}.jpg"
    motion = tmp_path / f"{asset_id}.mp4"
    image.write_bytes(b"image")
    motion.write_bytes(b"video")
    return LivePhotoAsset(
        asset_id=asset_id,
        image_path=image,
        motion_path=motion,
        metadata={"media_type": "live_photo"},
        preprocess_summary=AssetPreprocessSummary(
            media_format="livephoto",
            content_summary=summary,
            technical_signals={"asset_fingerprint": f"fp-{asset_id}"},
            semantic_signals={
                "summary": summary,
                "theme": "动作",
                "scene_tags": tags,
                "subject_tags": ["恐龙" if "围栏" in tags else "蛇"],
                "motion_tags": ["攀爬" if "围栏" in tags else "对峙"],
                "search_keywords": tags,
            },
            provenance={"semantic_producer": "qwen3_vl"},
        ),
    )


def test_pinned_semantic_index_builds_and_retrieves_without_filename_tags(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "semantic_asset_index_file", tmp_path / "semantic.json")
    index = SemanticAssetIndex(settings, embedder=FakeEmbedder())
    assets = [
        _asset(tmp_path, "totally_unrelated_filename", "恐龙攀爬破损围栏", ["围栏", "雨夜"]),
        _asset(tmp_path, "second", "人物与蛇在金属网格上对峙", ["金属网格", "昏暗"]),
    ]

    report = index.build(tmp_path, assets)
    assert report.to_dict() == {"total": 2, "rebuilt": 2, "reused": 0, "failed": 0}
    payload = json.loads(settings.semantic_asset_index_file.read_text())
    first = next(row for row in payload["assets"] if row["asset_id"] == "totally_unrelated_filename")
    assert "totally_unrelated_filename" not in first["search_text"]

    result = index.search(tmp_path, assets, "雨中围栏旁的恐龙", k=1)
    assert [match.asset_id for match in result.matches] == ["totally_unrelated_filename"]
    assert result.matches[0].score == 1.0


def test_semantic_index_rejects_stale_media_fingerprint(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "semantic_asset_index_file", tmp_path / "semantic.json")
    index = SemanticAssetIndex(settings, embedder=FakeEmbedder())
    asset = _asset(tmp_path, "one", "恐龙攀爬破损围栏", ["围栏"])
    index.build(tmp_path, [asset])
    asset.preprocess_summary.technical_signals["asset_fingerprint"] = "changed"
    assert index.search(tmp_path, [asset], "围栏", k=1).matches == []
