from __future__ import annotations

from pathlib import Path

from ..config import Settings, settings


class PathOutsideAllowedRoots(ValueError):
    pass


def allowed_media_roots(config: Settings = settings) -> list[Path]:
    roots = [config.default_library_root, config.agent_work_dir, *config.web_allowed_media_roots]
    resolved: list[Path] = []
    for root in roots:
        candidate = Path(root).expanduser().resolve()
        if candidate not in resolved:
            resolved.append(candidate)
    return resolved


def is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def require_allowed_path(path: str | Path, config: Settings = settings) -> Path:
    candidate = Path(path).expanduser().resolve()
    if not any(is_within(candidate, root) for root in allowed_media_roots(config)):
        raise PathOutsideAllowedRoots(f"path is outside configured media roots: {candidate}")
    return candidate


def resolve_library_root(
    requested: str | Path | None,
    config: Settings = settings,
) -> Path:
    candidate = config.default_library_root if requested is None else Path(requested)
    return require_allowed_path(candidate, config)
