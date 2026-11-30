from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..config import settings
from ..foundation.library import LibraryService
from .model_identity import shared_planner_identity
from .mobile_tool_stubs import (
    MOBILE_SDK_TOOL_STUBS,
    MOBILE_SDK_TOOL_STUBS_BY_ID,
    MobileSdkNullExecutor,
    model_tool_schema,
    stub_audit_event,
)
from .paths import PathOutsideAllowedRoots, require_allowed_path, resolve_library_root
from .sessions import (
    InvalidSessionState,
    SessionNotFound,
    SessionRevisionConflict,
    WebSessionState,
    WebSessionStore,
)


router = APIRouter(prefix="/api/v2", tags=["web-runtime-v2"])


class WebSessionCreateRequest(BaseModel):
    library_root: str | None = None


class WebSessionAssetsUpdate(BaseModel):
    asset_ids: list[str] = Field(default_factory=list)
    expected_revision: int | None = None


class WebSessionSelectionUpdate(BaseModel):
    selected_asset_ids: list[str] = Field(default_factory=list)
    expected_revision: int | None = None


class WebSessionLayoutUpdate(BaseModel):
    layout_context: dict[str, object] | None = None
    expected_revision: int | None = None


class MobileSdkStubInvokeRequest(BaseModel):
    session_id: str
    arguments: dict[str, object] = Field(default_factory=dict)
    expected_revision: int | None = None


_STORE: tuple[Path, WebSessionStore] | None = None


def session_store() -> WebSessionStore:
    global _STORE
    path = settings.web_session_store_file.expanduser().resolve()
    if _STORE is None or _STORE[0] != path:
        _STORE = (path, WebSessionStore(path))
    return _STORE[1]


@router.post("/sessions", response_model=WebSessionState)
def create_session(request: WebSessionCreateRequest) -> WebSessionState:
    try:
        root = resolve_library_root(request.library_root, settings)
    except PathOutsideAllowedRoots as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return session_store().create(root)


@router.get("/sessions")
def list_sessions() -> dict[str, object]:
    return {
        "sessions": [state.model_dump(mode="json") for state in session_store().list()]
    }


@router.get("/sessions/{session_id}", response_model=WebSessionState)
def get_session(session_id: str) -> WebSessionState:
    try:
        return session_store().get(session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc


@router.put("/sessions/{session_id}/assets", response_model=WebSessionState)
def replace_session_assets(
    session_id: str,
    update: WebSessionAssetsUpdate,
) -> WebSessionState:
    store = session_store()
    try:
        state = store.get(session_id)
        root = require_allowed_path(state.library_root, settings)
        known = {
            asset.asset_id for asset in LibraryService().scan_live_photos(root)
        } if root.is_dir() else set()
        return store.replace_assets(
            session_id,
            update.asset_ids,
            known_asset_ids=known,
            expected_revision=update.expected_revision,
        )
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    except SessionRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PathOutsideAllowedRoots as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except InvalidSessionState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/sessions/{session_id}/selection", response_model=WebSessionState)
def update_session_selection(
    session_id: str,
    update: WebSessionSelectionUpdate,
) -> WebSessionState:
    try:
        return session_store().set_selection(
            session_id,
            update.selected_asset_ids,
            expected_revision=update.expected_revision,
        )
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    except SessionRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidSessionState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/sessions/{session_id}/layout", response_model=WebSessionState)
def update_session_layout(
    session_id: str,
    update: WebSessionLayoutUpdate,
) -> WebSessionState:
    try:
        return session_store().set_layout(
            session_id,
            update.layout_context,
            expected_revision=update.expected_revision,
        )
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    except SessionRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidSessionState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/chat/model")
def get_shared_chat_model() -> dict[str, object]:
    return shared_planner_identity(settings).model_dump(mode="json")


@router.get("/chat/mobile-tool-stubs")
def list_mobile_sdk_tool_stubs() -> dict[str, object]:
    return {
        "execution_mode": "null_stub",
        "planner_dispatch_connected": False,
        "artifact_contract": None,
        "tools": [spec.model_dump(mode="json") for spec in MOBILE_SDK_TOOL_STUBS],
        "model_tools": [model_tool_schema(spec) for spec in MOBILE_SDK_TOOL_STUBS],
    }


@router.post("/chat/mobile-tool-stubs/{tool_id}/invoke")
def invoke_mobile_sdk_tool_stub(
    tool_id: str,
    request: MobileSdkStubInvokeRequest,
) -> dict[str, object]:
    if tool_id not in MOBILE_SDK_TOOL_STUBS_BY_ID:
        raise HTTPException(status_code=404, detail="mobile SDK stub not found")
    store = session_store()
    try:
        session = store.get(request.session_id)
        result = MobileSdkNullExecutor().invoke(tool_id, session, request.arguments)
        updated = store.record_tool_event(
            request.session_id,
            stub_audit_event(result),
            expected_revision=request.expected_revision,
        )
        return {
            "result": result.model_dump(mode="json"),
            "session_revision": updated.revision,
        }
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    except SessionRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidSessionState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
