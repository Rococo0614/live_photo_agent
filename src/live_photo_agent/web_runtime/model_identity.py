from __future__ import annotations

from pathlib import Path
import json

from pydantic import BaseModel

from ..config import Settings, settings


PLANNER_REPO_ID = "Qwen/Qwen3-4B-Instruct-2507"
PLANNER_REVISION = "cdbee75f17c01a7cc42f958dc650907174af0554"


class SharedPlannerIdentity(BaseModel):
    repo_id: str = PLANNER_REPO_ID
    revision: str = PLANNER_REVISION
    architecture: str = "Qwen3ForCausalLM"
    parameter_count: int = 4_022_468_096
    thinking_mode: str = "non-thinking"
    desktop_format: str = "Hugging Face BF16 safetensors"
    mobile_format: str = "W4A16 QNN/Genie"
    local_model_dir: str | None = None
    downloaded: bool = False


def shared_planner_identity(config: Settings = settings) -> SharedPlannerIdentity:
    root = Path(config.local_model_dir).expanduser().resolve() if config.local_model_dir else None
    downloaded = bool(root and planner_manifest_matches(root))
    return SharedPlannerIdentity(
        local_model_dir=str(root) if root else None,
        downloaded=downloaded,
    )


def planner_manifest_matches(root: Path) -> bool:
    manifest = root / "download-manifest.json"
    if not manifest.is_file():
        return False
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    return (
        payload.get("repo_id") == PLANNER_REPO_ID
        and payload.get("revision") == PLANNER_REVISION
        and (root / "config.json").is_file()
        and (root / "model.safetensors.index.json").is_file()
        and len(list(root.glob("model-*.safetensors"))) == 3
    )
