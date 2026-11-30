#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from live_photo_agent.config import settings
from live_photo_agent.foundation import LibraryService, OfflinePreprocessIndexer
from live_photo_agent.foundation.local_vlm import release_runtime
from live_photo_agent.web_runtime.readiness import (
    ComponentStatus,
    embedding_readiness,
    vlm_readiness,
)
from live_photo_agent.web_runtime.semantic_asset_index import SemanticAssetIndex


def main() -> None:
    parser = argparse.ArgumentParser(description="Build technical index and enrich Live Photo tags with the pinned VLM")
    parser.add_argument("--library-root", type=Path, default=settings.default_library_root)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--report", type=Path, default=Path("/mnt/ssd/lpa-web-v2-state/logs/livephoto-tagging-report.json"))
    args = parser.parse_args()

    readiness = vlm_readiness(settings)
    if readiness.status != ComponentStatus.READY:
        raise SystemExit(readiness.detail)
    embedding_status = embedding_readiness(settings)
    if embedding_status.status != ComponentStatus.READY:
        raise SystemExit(embedding_status.detail)
    service = LibraryService()
    indexer = OfflinePreprocessIndexer(service)
    semantic_index = SemanticAssetIndex(settings)
    try:
        build = indexer.build(args.library_root, force_rebuild=args.force)
        semantic = indexer.enrich_semantics_pass(
            force=args.force,
            library_root=args.library_root,
        )
        # The visual model is no longer needed once tags are persisted. Release
        # it before the CPU BGE pass so model lifecycles stay explicit.
        release_runtime()
        assets = service.scan_live_photos(args.library_root)
        embedding = semantic_index.build(
            args.library_root,
            assets,
            force=args.force,
        )
        rows = [
            {
                "asset_id": asset.asset_id,
                "content_summary": asset.preprocess_summary.content_summary if asset.preprocess_summary else "",
                "semantic_signals": asset.preprocess_summary.semantic_signals if asset.preprocess_summary else {},
                "coarse_semantics": asset.preprocess_summary.coarse_semantics if asset.preprocess_summary else {},
                "provenance": asset.preprocess_summary.provenance if asset.preprocess_summary else {},
            }
            for asset in assets
        ]
        report = {
            "build": build.to_dict(),
            "semantic": semantic,
            "embedding": embedding.to_dict(),
            "assets": rows,
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if semantic.get("failed", 0) or embedding.failed:
            raise SystemExit(1)
    finally:
        release_runtime()
        semantic_index.release()


if __name__ == "__main__":
    main()
