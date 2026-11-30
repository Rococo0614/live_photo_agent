#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from huggingface_hub import snapshot_download

from live_photo_agent.web_runtime.embedding_identity import (
    EMBEDDING_REPO_ID,
    EMBEDDING_REVISION,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download the pinned phone-compatible BGE encoder"
    )
    parser.add_argument("--output-root", type=Path, default=Path("/mnt/ssd/lpa-models"))
    args = parser.parse_args()
    target = args.output_root / "bge-small-zh-v1.5" / EMBEDDING_REVISION
    resolved = Path(
        snapshot_download(
            repo_id=EMBEDDING_REPO_ID,
            revision=EMBEDDING_REVISION,
            local_dir=target,
            allow_patterns=[
                "config.json",
                "model.safetensors",
                "tokenizer.json",
                "tokenizer_config.json",
                "special_tokens_map.json",
                "vocab.txt",
            ],
        )
    )
    files = []
    for path in sorted(
        item
        for item in resolved.rglob("*")
        if item.is_file()
        and ".cache" not in item.parts
        and item.name != "download-manifest.json"
    ):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                digest.update(chunk)
        files.append(
            {
                "path": str(path.relative_to(resolved)),
                "bytes": path.stat().st_size,
                "sha256": digest.hexdigest(),
            }
        )
    manifest = {
        "repo_id": EMBEDDING_REPO_ID,
        "revision": EMBEDDING_REVISION,
        "local_dir": str(resolved),
        "total_bytes": sum(item["bytes"] for item in files),
        "files": files,
    }
    (resolved / "download-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {key: value for key, value in manifest.items() if key != "files"},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
