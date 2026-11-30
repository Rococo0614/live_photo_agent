from __future__ import annotations

from enum import Enum
from importlib.util import find_spec
from pathlib import Path
import os
import shutil

from pydantic import BaseModel, Field

from ..config import Settings, settings


class ComponentStatus(str, Enum):
    READY = "ready"
    NOT_CONFIGURED = "not_configured"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"


class ComponentReadiness(BaseModel):
    status: ComponentStatus
    required: bool = False
    detail: str = ""
    metadata: dict[str, object] = Field(default_factory=dict)

    @property
    def available(self) -> bool:
        return self.status == ComponentStatus.READY


class ReadinessSnapshot(BaseModel):
    status: str
    runtime_mode: str
    components: dict[str, ComponentReadiness]
    capabilities: dict[str, bool]


def _model_snapshot(
    model_dir: Path | None,
    *,
    dependency_modules: tuple[str, ...],
    label: str,
) -> ComponentReadiness:
    if model_dir is None:
        return ComponentReadiness(
            status=ComponentStatus.NOT_CONFIGURED,
            detail=f"{label} model directory is not configured",
        )
    root = Path(model_dir).expanduser().resolve()
    if not root.is_dir():
        return ComponentReadiness(
            status=ComponentStatus.UNAVAILABLE,
            detail=f"configured {label} directory does not exist: {root}",
            metadata={"model_dir": str(root)},
        )
    resolved = _resolve_hf_snapshot(root)
    missing_files = _missing_hf_files(resolved)
    missing_modules = [name for name in dependency_modules if find_spec(name) is None]
    if missing_files or missing_modules:
        reasons: list[str] = []
        if missing_files:
            reasons.append("missing " + ", ".join(missing_files))
        if missing_modules:
            reasons.append("missing Python modules " + ", ".join(missing_modules))
        return ComponentReadiness(
            status=ComponentStatus.UNAVAILABLE,
            detail=f"{label} is configured but unavailable: {'; '.join(reasons)}",
            metadata={"model_dir": str(resolved)},
        )
    return ComponentReadiness(
        status=ComponentStatus.READY,
        detail=f"{label} is configured; model loading remains lazy",
        metadata={"model_dir": str(resolved), "loaded": False},
    )


def _resolve_hf_snapshot(root: Path) -> Path:
    if (root / "config.json").is_file():
        return root
    snapshots = root / "snapshots"
    if snapshots.is_dir():
        candidates = sorted(
            (path for path in snapshots.iterdir() if (path / "config.json").is_file()),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if candidates:
            return candidates[0]
    return root


def _missing_hf_files(root: Path) -> list[str]:
    missing: list[str] = []
    if not (root / "config.json").is_file():
        missing.append("config.json")
    if not any((root / name).is_file() for name in ("tokenizer.json", "tokenizer_config.json")):
        missing.append("tokenizer metadata")
    # The current adapters use Hugging Face AutoModel classes. A GGUF file is
    # not sufficient and must not make this probe claim the backend is ready.
    weight_patterns = ("*.safetensors", "pytorch_model*.bin")
    if not any(any(root.glob(pattern)) for pattern in weight_patterns):
        missing.append("model weights")
    return missing


def planner_readiness(config: Settings = settings) -> ComponentReadiness:
    snapshot = _model_snapshot(
        config.local_model_dir,
        dependency_modules=("torch", "transformers"),
        label="planner",
    )
    if snapshot.status == ComponentStatus.READY and config.enforce_shared_planner_identity:
        from .model_identity import PLANNER_REPO_ID, PLANNER_REVISION, planner_manifest_matches

        root = Path(str(snapshot.metadata["model_dir"]))
        if not planner_manifest_matches(root):
            return ComponentReadiness(
                status=ComponentStatus.UNAVAILABLE,
                detail=(
                    "planner weights do not carry the required shared identity manifest: "
                    f"{PLANNER_REPO_ID}@{PLANNER_REVISION}"
                ),
                metadata={"model_dir": str(root)},
            )
    return snapshot


def vlm_readiness(config: Settings = settings) -> ComponentReadiness:
    snapshot = _model_snapshot(
        config.vlm_model_dir,
        dependency_modules=("torch", "torchvision", "transformers", "PIL"),
        label="VLM",
    )
    if snapshot.status == ComponentStatus.READY and config.enforce_shared_vlm_identity:
        from .vlm_identity import VLM_REPO_ID, VLM_REVISION, vlm_manifest_matches

        root = Path(str(snapshot.metadata["model_dir"]))
        if not vlm_manifest_matches(root):
            return ComponentReadiness(
                status=ComponentStatus.UNAVAILABLE,
                detail=f"VLM identity must be {VLM_REPO_ID}@{VLM_REVISION}",
                metadata={"model_dir": str(root)},
            )
    return snapshot


def embedding_readiness(config: Settings = settings) -> ComponentReadiness:
    snapshot = _model_snapshot(
        config.embedding_model_dir,
        dependency_modules=("numpy", "torch", "transformers"),
        label="embedding",
    )
    if snapshot.status == ComponentStatus.READY and config.enforce_shared_embedding_identity:
        from .embedding_identity import (
            EMBEDDING_REPO_ID,
            EMBEDDING_REVISION,
            embedding_manifest_matches,
        )

        root = Path(str(snapshot.metadata["model_dir"]))
        if not embedding_manifest_matches(root):
            return ComponentReadiness(
                status=ComponentStatus.UNAVAILABLE,
                detail=(
                    "embedding identity must be "
                    f"{EMBEDDING_REPO_ID}@{EMBEDDING_REVISION}"
                ),
                metadata={"model_dir": str(root)},
            )
    return snapshot


def probe_readiness(
    config: Settings = settings,
    *,
    library_root: Path | None = None,
) -> ReadinessSnapshot:
    root = Path(library_root or config.default_library_root).expanduser().resolve()
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    components = {
        "api": ComponentReadiness(
            status=ComponentStatus.READY,
            required=True,
            detail="FastAPI process is alive",
        ),
        "ffmpeg": ComponentReadiness(
            status=ComponentStatus.READY if ffmpeg and ffprobe else ComponentStatus.UNAVAILABLE,
            required=True,
            detail="ffmpeg and ffprobe found" if ffmpeg and ffprobe else "ffmpeg/ffprobe not found",
            metadata={"ffmpeg": ffmpeg, "ffprobe": ffprobe},
        ),
        "library": ComponentReadiness(
            status=ComponentStatus.READY if root.is_dir() else ComponentStatus.NOT_CONFIGURED,
            detail=f"library root: {root}" if root.is_dir() else f"library root is missing: {root}",
            metadata={"root": str(root)},
        ),
        "session_store": _session_store_readiness(config.web_session_store_file),
        "planner": planner_readiness(config),
        "vlm": vlm_readiness(config),
        "embedding": embedding_readiness(config),
    }
    planner_ready = components["planner"].available
    ffmpeg_ready = components["ffmpeg"].available
    library_ready = components["library"].available
    core_ready = components["api"].available and components["session_store"].available
    status = "ready" if core_ready and ffmpeg_ready and library_ready else "degraded"
    return ReadinessSnapshot(
        status=status,
        runtime_mode="agent" if planner_ready else "deterministic",
        components=components,
        capabilities={
            "session_state": components["session_store"].available,
            "manual_layout": ffmpeg_ready,
            "metadata_search": library_ready,
            "agent_chat": planner_ready,
            "semantic_search": components["embedding"].available,
            "vlm_indexing": components["vlm"].available,
            "vlm_template_parse": components["vlm"].available,
        },
    )


def _session_store_readiness(path: Path) -> ComponentReadiness:
    target = Path(path).expanduser().resolve()
    parent = target.parent
    writable_parent = parent
    if not parent.exists():
        existing = next((ancestor for ancestor in parent.parents if ancestor.exists()), None)
        if existing is None or not existing.is_dir():
            return ComponentReadiness(
                status=ComponentStatus.UNAVAILABLE,
                required=True,
                detail=f"session store parent is unavailable: {parent}",
            )
        writable_parent = existing
    if parent.exists() and not parent.is_dir():
        return ComponentReadiness(
            status=ComponentStatus.UNAVAILABLE,
            required=True,
            detail=f"session store parent is not a directory: {parent}",
        )
    if not os.access(writable_parent, os.W_OK):
        return ComponentReadiness(
            status=ComponentStatus.UNAVAILABLE,
            required=True,
            detail=f"session store parent is not writable: {writable_parent}",
        )
    return ComponentReadiness(
        status=ComponentStatus.READY,
        required=True,
        detail=f"session state file: {target}",
        metadata={"path": str(target)},
    )
