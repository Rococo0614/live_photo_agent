from __future__ import annotations

import json
from pathlib import Path

from ..config import Settings, settings


VLM_REPO_ID = "Qwen/Qwen3-VL-4B-Instruct"
VLM_REVISION = "ebb281ec70b05090aa6165b016eac8ec08e71b17"


def vlm_manifest_matches(root: Path) -> bool:
    manifest = root / "download-manifest.json"
    if not manifest.is_file():
        return False
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    return (
        payload.get("repo_id") == VLM_REPO_ID
        and payload.get("revision") == VLM_REVISION
        and (root / "config.json").is_file()
        and (root / "model.safetensors.index.json").is_file()
        and len(list(root.glob("model-*.safetensors"))) == 2
    )


def configured_vlm_identity(config: Settings = settings) -> dict[str, object]:
    root = Path(config.vlm_model_dir).expanduser().resolve() if config.vlm_model_dir else None
    return {
        "repo_id": VLM_REPO_ID,
        "revision": VLM_REVISION,
        "architecture": "Qwen3VLForConditionalGeneration",
        "parameter_count": 4_437_815_808,
        "desktop_format": "Hugging Face BF16 safetensors",
        "mobile_format": "W4A16 QNN/Genie",
        "local_model_dir": str(root) if root else None,
        "downloaded": bool(root and vlm_manifest_matches(root)),
    }
