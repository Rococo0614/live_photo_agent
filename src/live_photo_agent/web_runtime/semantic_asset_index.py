from __future__ import annotations

from dataclasses import dataclass
import gc
import hashlib
import json
import os
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

import numpy as np
from pydantic import BaseModel, Field

from ..config import Settings, settings
from ..models import LivePhotoAsset
from .embedding_identity import (
    EMBEDDING_DIMENSION,
    EMBEDDING_REPO_ID,
    EMBEDDING_REVISION,
    embedding_manifest_matches,
)


class SemanticAssetMatch(BaseModel):
    asset_id: str
    score: float
    summary: str


class SemanticAssetRetrieval(BaseModel):
    query: str
    requested_count: int
    model: str
    index_file: str
    matches: list[SemanticAssetMatch] = Field(default_factory=list)


@dataclass(slots=True)
class SemanticIndexReport:
    total: int
    rebuilt: int
    reused: int
    failed: int

    def to_dict(self) -> dict[str, int]:
        return {
            "total": self.total,
            "rebuilt": self.rebuilt,
            "reused": self.reused,
            "failed": self.failed,
        }


class LocalBgeEmbedder:
    """Pinned, offline BGE mean-pooling runtime matching the phone encoder."""

    def __init__(self, config: Settings = settings) -> None:
        self.config = config
        self._tokenizer: Any | None = None
        self._model: Any | None = None
        self._lock = Lock()

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, EMBEDDING_DIMENSION), dtype=np.float32)
        with self._lock:
            self._load()
            import torch

            encoded = self._tokenizer(
                texts,
                padding=True,
                truncation=True,
                max_length=512,
                return_tensors="pt",
            )
            device = next(self._model.parameters()).device
            encoded = {key: value.to(device) for key, value in encoded.items()}
            with torch.no_grad():
                hidden = self._model(**encoded).last_hidden_state
                mask = encoded["attention_mask"].unsqueeze(-1).to(hidden.dtype)
                pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-9)
                pooled = torch.nn.functional.normalize(pooled, p=2, dim=1)
            result = pooled.detach().cpu().float().numpy()
            if result.shape[1] != EMBEDDING_DIMENSION:
                raise RuntimeError(
                    f"BGE embedding dimension is {result.shape[1]}, expected {EMBEDDING_DIMENSION}"
                )
            return result

    def release(self) -> None:
        self._tokenizer = None
        self._model = None
        gc.collect()

    def _load(self) -> None:
        if self._model is not None:
            return
        root = self.config.embedding_model_dir
        if root is None:
            raise RuntimeError("LPA_EMBEDDING_MODEL_DIR is required for semantic asset retrieval")
        model_root = Path(root).expanduser().resolve()
        # This runtime is used only by the phone-mirroring third module. Unlike
        # generic readiness probing, it never accepts an arbitrary embedding model.
        if not embedding_manifest_matches(model_root):
            raise RuntimeError(
                f"embedding identity must be {EMBEDDING_REPO_ID}@{EMBEDDING_REVISION}"
            )
        from transformers import AutoModel, AutoTokenizer

        self._tokenizer = AutoTokenizer.from_pretrained(
            str(model_root), local_files_only=True, trust_remote_code=False
        )
        self._model = AutoModel.from_pretrained(
            str(model_root), local_files_only=True, trust_remote_code=False
        ).to(self.config.embedding_device)
        self._model.eval()


class SemanticAssetIndex:
    SCHEMA_VERSION = 1

    def __init__(
        self,
        config: Settings = settings,
        embedder: LocalBgeEmbedder | None = None,
    ) -> None:
        self.config = config
        self.path = Path(config.semantic_asset_index_file).expanduser().resolve()
        self.embedder = embedder or LocalBgeEmbedder(config)

    def build(
        self,
        library_root: Path,
        assets: list[LivePhotoAsset],
        *,
        force: bool = False,
    ) -> SemanticIndexReport:
        root = str(library_root.expanduser().resolve())
        previous = self._load_optional()
        previous_rows = {
            str(row.get("asset_id", "")): row
            for row in previous.get("assets", [])
            if isinstance(row, dict)
        } if self._header_matches(previous, root) else {}
        rows: list[dict[str, object]] = []
        rebuilt = reused = failed = 0

        for asset in sorted(assets, key=lambda item: item.asset_id):
            try:
                search_text, summary = _semantic_search_text(asset)
                fingerprint = _semantic_fingerprint(asset, search_text)
                old = previous_rows.get(asset.asset_id)
                old_embedding = old.get("embedding") if old is not None else None
                if (
                    not force
                    and old is not None
                    and old.get("fingerprint") == fingerprint
                    and isinstance(old_embedding, list)
                    and len(old_embedding) == EMBEDDING_DIMENSION
                ):
                    rows.append(old)
                    reused += 1
                    continue
                vector = self.embedder.encode([search_text])[0]
                rows.append(
                    {
                        "asset_id": asset.asset_id,
                        "fingerprint": fingerprint,
                        "summary": summary,
                        "search_text": search_text,
                        "embedding": vector.tolist(),
                    }
                )
                rebuilt += 1
            except Exception as exc:  # noqa: BLE001
                print(f"  [semantic-index] failed {asset.asset_id}: {exc}", flush=True)
                failed += 1

        payload = {
            "schema_version": self.SCHEMA_VERSION,
            "library_root": root,
            "model": {
                "repo_id": EMBEDDING_REPO_ID,
                "revision": EMBEDDING_REVISION,
                "dimension": EMBEDDING_DIMENSION,
                "pooling": "attention-mask mean + L2",
            },
            "assets": rows,
        }
        self._write(payload)
        return SemanticIndexReport(
            total=len(assets), rebuilt=rebuilt, reused=reused, failed=failed
        )

    def search(
        self,
        library_root: Path,
        assets: list[LivePhotoAsset],
        query: str,
        *,
        k: int,
        min_score: float = 0.20,
    ) -> SemanticAssetRetrieval:
        cleaned = query.strip()
        requested = max(1, min(int(k), 6))
        audit = SemanticAssetRetrieval(
            query=cleaned,
            requested_count=requested,
            model=f"{EMBEDDING_REPO_ID}@{EMBEDDING_REVISION}",
            index_file=str(self.path),
        )
        if not cleaned:
            return audit
        root = str(library_root.expanduser().resolve())
        payload = self._load_optional()
        if not self._header_matches(payload, root):
            return audit

        current = {asset.asset_id: asset for asset in assets}
        valid_rows: list[dict[str, object]] = []
        vectors: list[list[float]] = []
        for row in payload.get("assets", []):
            if not isinstance(row, dict):
                continue
            asset = current.get(str(row.get("asset_id", "")))
            embedding = row.get("embedding")
            if asset is None or not isinstance(embedding, list):
                continue
            if len(embedding) != EMBEDDING_DIMENSION:
                continue
            try:
                search_text = str(row.get("search_text", ""))
                current_search_text, _ = _semantic_search_text(asset)
                if search_text != current_search_text:
                    continue
                if row.get("fingerprint") != _semantic_fingerprint(asset, search_text):
                    continue
                vectors.append([float(value) for value in embedding])
                valid_rows.append(row)
            except (TypeError, ValueError):
                continue
        if not valid_rows:
            return audit

        query_vector = self.embedder.encode([cleaned])[0]
        scores = np.asarray(vectors, dtype=np.float32) @ query_vector
        ranked = sorted(
            zip(valid_rows, scores, strict=True),
            key=lambda item: float(item[1]),
            reverse=True,
        )
        audit.matches = [
            SemanticAssetMatch(
                asset_id=str(row["asset_id"]),
                score=round(float(score), 6),
                summary=str(row.get("summary", "")),
            )
            for row, score in ranked
            if float(score) >= min_score
        ][:requested]
        return audit

    def release(self) -> None:
        self.embedder.release()

    def _header_matches(self, payload: dict[str, object], root: str) -> bool:
        model = payload.get("model", {})
        return (
            payload.get("schema_version") == self.SCHEMA_VERSION
            and payload.get("library_root") == root
            and isinstance(model, dict)
            and model.get("repo_id") == EMBEDDING_REPO_ID
            and model.get("revision") == EMBEDDING_REVISION
            and model.get("dimension") == EMBEDDING_DIMENSION
        )

    def _load_optional(self) -> dict[str, object]:
        if not self.path.is_file():
            return {}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        return value if isinstance(value, dict) else {}

    def _write(self, payload: dict[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)


def _semantic_search_text(asset: LivePhotoAsset) -> tuple[str, str]:
    summary = asset.preprocess_summary
    if summary is None:
        raise ValueError("missing preprocess summary")
    signals = summary.semantic_signals
    if summary.provenance.get("semantic_producer") != "qwen3_vl":
        raise ValueError("asset has no audited Qwen3-VL semantics")
    fields: list[str] = [
        str(signals.get("summary") or summary.content_summary or ""),
        str(signals.get("theme") or ""),
    ]
    for key in ("scene_tags", "subject_tags", "motion_tags", "search_keywords"):
        values = signals.get(key, [])
        if isinstance(values, list):
            fields.extend(str(value) for value in values)
    text = " ".join(value.strip() for value in fields if value.strip())
    if not text:
        raise ValueError("asset has no semantic search text")
    return text, fields[0].strip()


def _semantic_fingerprint(asset: LivePhotoAsset, search_text: str) -> str:
    summary = asset.preprocess_summary
    media_fingerprint = ""
    if summary is not None:
        media_fingerprint = str(
            summary.technical_signals.get("asset_fingerprint")
            or summary.quality_signals.get("asset_fingerprint", "")
        )
    payload = "\n".join(
        (media_fingerprint, search_text, EMBEDDING_REPO_ID, EMBEDDING_REVISION)
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
