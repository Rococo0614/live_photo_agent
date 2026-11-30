from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import json
import os
from pathlib import Path
from threading import RLock
from uuid import uuid4

from pydantic import BaseModel, Field


class WebTaskStatus(str, Enum):
    IDLE = "idle"
    ASSETS_SELECTED = "assets_selected"
    READY_FOR_EDIT = "ready_for_edit"
    RUNNING = "running"
    WAITING_REVIEW = "waiting_review"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WebArtifactSummary(BaseModel):
    artifact_id: str
    kind: str
    producer_step_id: str = ""
    validated: bool = False
    publish_eligible: bool = False


class WebChatMessage(BaseModel):
    role: str
    text: str
    created_at: str = Field(default_factory=lambda: _now())


class WebSessionState(BaseModel):
    schema_version: int = 1
    session_id: str
    revision: int = 0
    library_root: str
    source_asset_ids: list[str] = Field(default_factory=list)
    selected_asset_ids: list[str] = Field(default_factory=list)
    layout_context: dict[str, object] | None = None
    artifacts: list[WebArtifactSummary] = Field(default_factory=list)
    tool_events: list[dict[str, object]] = Field(default_factory=list)
    messages: list[WebChatMessage] = Field(default_factory=list)
    active_artifact_id: str | None = None
    task_status: WebTaskStatus = WebTaskStatus.IDLE
    last_query: str = ""
    last_error: str = ""
    created_at: str = Field(default_factory=lambda: _now())
    updated_at: str = Field(default_factory=lambda: _now())


class SessionNotFound(KeyError):
    pass


class SessionRevisionConflict(RuntimeError):
    pass


class InvalidSessionState(ValueError):
    pass


class WebSessionStore:
    """Small atomic JSON store for host-owned web interaction facts."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self._lock = RLock()

    def create(self, library_root: str | Path) -> WebSessionState:
        state = WebSessionState(
            session_id=f"web-{uuid4().hex}",
            library_root=str(Path(library_root).expanduser().resolve()),
        )
        with self._lock:
            sessions = self._load()
            sessions[state.session_id] = state
            self._write(sessions)
        return state.model_copy(deep=True)

    def list(self) -> list[WebSessionState]:
        with self._lock:
            values = list(self._load().values())
        return sorted(values, key=lambda item: item.updated_at, reverse=True)

    def get(self, session_id: str) -> WebSessionState:
        with self._lock:
            state = self._load().get(session_id)
        if state is None:
            raise SessionNotFound(session_id)
        return state.model_copy(deep=True)

    def replace_assets(
        self,
        session_id: str,
        asset_ids: list[str],
        *,
        known_asset_ids: set[str],
        expected_revision: int | None = None,
    ) -> WebSessionState:
        ordered = _unique(asset_ids)
        unknown = [asset_id for asset_id in ordered if asset_id not in known_asset_ids]
        if unknown:
            raise InvalidSessionState(f"unknown asset ids: {', '.join(unknown)}")

        def mutate(state: WebSessionState) -> None:
            state.source_asset_ids = ordered
            state.selected_asset_ids = [
                asset_id for asset_id in state.selected_asset_ids if asset_id in ordered
            ]
            state.layout_context = None
            state.artifacts = []
            state.active_artifact_id = None
            state.task_status = (
                WebTaskStatus.ASSETS_SELECTED if ordered else WebTaskStatus.IDLE
            )
            state.last_error = ""

        return self._update(session_id, mutate, expected_revision)

    def set_selection(
        self,
        session_id: str,
        selected_asset_ids: list[str],
        *,
        expected_revision: int | None = None,
    ) -> WebSessionState:
        selected = _unique(selected_asset_ids)

        def mutate(state: WebSessionState) -> None:
            unknown = [item for item in selected if item not in state.source_asset_ids]
            if unknown:
                raise InvalidSessionState(
                    f"selection is outside the session cast: {', '.join(unknown)}"
                )
            state.selected_asset_ids = selected
            state.task_status = (
                WebTaskStatus.READY_FOR_EDIT
                if state.source_asset_ids
                else WebTaskStatus.IDLE
            )

        return self._update(session_id, mutate, expected_revision)

    def set_layout(
        self,
        session_id: str,
        layout_context: dict[str, object] | None,
        *,
        expected_revision: int | None = None,
    ) -> WebSessionState:
        layout = json.loads(json.dumps(layout_context)) if layout_context is not None else None

        def mutate(state: WebSessionState) -> None:
            if layout is not None:
                items = layout.get("items", [])
                if not isinstance(items, list):
                    raise InvalidSessionState("layout_context.items must be a list")
                referenced = [
                    str(item.get("asset_id", ""))
                    for item in items
                    if isinstance(item, dict) and item.get("asset_id")
                ]
                unknown = [item for item in referenced if item not in state.source_asset_ids]
                if unknown:
                    raise InvalidSessionState(
                        f"layout references assets outside the session cast: {', '.join(unknown)}"
                    )
            state.layout_context = layout
            state.task_status = (
                WebTaskStatus.READY_FOR_EDIT
                if state.source_asset_ids
                else WebTaskStatus.IDLE
            )

        return self._update(session_id, mutate, expected_revision)

    def record_tool_event(
        self,
        session_id: str,
        event: dict[str, object],
        *,
        expected_revision: int | None = None,
    ) -> WebSessionState:
        copied = json.loads(json.dumps(event))

        def mutate(state: WebSessionState) -> None:
            state.tool_events = [*state.tool_events[-99:], copied]

        return self._update(session_id, mutate, expected_revision)

    def record_text_turn(
        self,
        session_id: str,
        *,
        user_text: str,
        assistant_text: str,
        event: dict[str, object],
        resolved_asset_ids: list[str] | None = None,
        error_message: str = "",
        expected_revision: int | None = None,
    ) -> WebSessionState:
        copied = json.loads(json.dumps(event))
        resolved = _unique(resolved_asset_ids or []) if resolved_asset_ids is not None else None

        def mutate(state: WebSessionState) -> None:
            if resolved is not None:
                cast_changed = resolved != state.source_asset_ids
                state.source_asset_ids = resolved
                state.selected_asset_ids = resolved
                if cast_changed:
                    state.layout_context = None
                    state.artifacts = []
                    state.active_artifact_id = None
                state.task_status = (
                    WebTaskStatus.READY_FOR_EDIT if resolved else WebTaskStatus.IDLE
                )
            state.tool_events = [*state.tool_events[-99:], copied]
            state.messages = [
                *state.messages[-38:],
                WebChatMessage(role="user", text=user_text),
                WebChatMessage(role="assistant", text=assistant_text),
            ]
            state.last_query = user_text
            state.last_error = error_message

        return self._update(session_id, mutate, expected_revision)

    def _update(self, session_id: str, mutate, expected_revision: int | None) -> WebSessionState:
        with self._lock:
            sessions = self._load()
            state = sessions.get(session_id)
            if state is None:
                raise SessionNotFound(session_id)
            if expected_revision is not None and state.revision != expected_revision:
                raise SessionRevisionConflict(
                    f"session revision is {state.revision}, expected {expected_revision}"
                )
            mutate(state)
            state.revision += 1
            state.updated_at = _now()
            sessions[session_id] = state
            self._write(sessions)
            return state.model_copy(deep=True)

    def _load(self) -> dict[str, WebSessionState]:
        if not self.path.exists():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            rows = payload.get("sessions", {}) if isinstance(payload, dict) else {}
            return {
                str(session_id): WebSessionState.model_validate(value)
                for session_id, value in rows.items()
            }
        except (OSError, ValueError, TypeError) as exc:
            raise InvalidSessionState(f"invalid web session store: {self.path}") from exc

    def _write(self, sessions: dict[str, WebSessionState]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "sessions": {
                key: value.model_dump(mode="json") for key, value in sessions.items()
            },
        }
        temporary = self.path.with_name(f".{self.path.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
