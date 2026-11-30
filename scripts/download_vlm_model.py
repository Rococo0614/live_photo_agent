#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from huggingface_hub import snapshot_download

from live_photo_agent.web_runtime.vlm_identity import VLM_REPO_ID, VLM_REVISION


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download the VLM paired with the phone W4A16 pack"
    )
    parser.add_argument("--output-root", type=Path, default=Path("/mnt/ssd/lpa-models"))
    parser.add_argument("--max-workers", type=int, default=4)
    args = parser.parse_args()
    target = args.output_root / "Qwen3-VL-4B-Instruct" / VLM_REVISION
    resolved = Path(
        snapshot_download(
            repo_id=VLM_REPO_ID,
            revision=VLM_REVISION,
            local_dir=target,
            max_workers=args.max_workers,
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
        "repo_id": VLM_REPO_ID,
        "revision": VLM_REVISION,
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
