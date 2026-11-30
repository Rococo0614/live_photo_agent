from __future__ import annotations

import json
from pathlib import Path


EMBEDDING_REPO_ID = "BAAI/bge-small-zh-v1.5"
EMBEDDING_REVISION = "7999e1d3359715c523056ef9478215996d62a620"
EMBEDDING_DIMENSION = 512


def embedding_manifest_matches(root: Path) -> bool:
    manifest = root / "download-manifest.json"
    if not manifest.is_file():
        return False
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    return (
        payload.get("repo_id") == EMBEDDING_REPO_ID
        and payload.get("revision") == EMBEDDING_REVISION
        and (root / "config.json").is_file()
        and (root / "model.safetensors").is_file()
        and (root / "tokenizer.json").is_file()
        and (root / "vocab.txt").is_file()
    )
