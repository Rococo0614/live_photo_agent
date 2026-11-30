from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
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
from .semantic_asset_index import SemanticAssetIndex
from .text_interaction import TextInteractionResult, TextInteractionService, TextSessionMedia


router = APIRouter(prefix="/api/v2", tags=["web-runtime-v2"])
TEXT_INTERACTION_PROTOCOL_VERSION = 3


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


class TextTurnRequest(BaseModel):
    session_id: str
    text: str
    # One client snapshot, committed atomically with the turn. ``None`` keeps
    # the current server selection for API compatibility; an empty list means
    # the user explicitly sent the turn with no selected assets.
    selected_asset_ids: list[str] | None = None
    expected_revision: int | None = None


_STORE: tuple[Path, WebSessionStore] | None = None
_TEXT_SERVICE: TextInteractionService | None = None
_SEMANTIC_INDEX: tuple[tuple[Path, Path | None], SemanticAssetIndex] | None = None


def session_store() -> WebSessionStore:
    global _STORE
    path = settings.web_session_store_file.expanduser().resolve()
    if _STORE is None or _STORE[0] != path:
        _STORE = (path, WebSessionStore(path))
    return _STORE[1]


def text_interaction_service() -> TextInteractionService:
    global _TEXT_SERVICE
    if _TEXT_SERVICE is None:
        _TEXT_SERVICE = TextInteractionService()
    return _TEXT_SERVICE


def semantic_asset_index() -> SemanticAssetIndex:
    global _SEMANTIC_INDEX
    index_path = settings.semantic_asset_index_file.expanduser().resolve()
    model_path = (
        settings.embedding_model_dir.expanduser().resolve()
        if settings.embedding_model_dir is not None
        else None
    )
    key = (index_path, model_path)
    if _SEMANTIC_INDEX is None or _SEMANTIC_INDEX[0] != key:
        if _SEMANTIC_INDEX is not None:
            _SEMANTIC_INDEX[1].release()
        _SEMANTIC_INDEX = (key, SemanticAssetIndex(settings))
    return _SEMANTIC_INDEX[1]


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
        "protocol_version": TEXT_INTERACTION_PROTOCOL_VERSION,
        "execution_mode": "null_stub",
        "planner_dispatch_connected": True,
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


@router.post("/chat/turn", response_model=None)
def execute_text_turn(request: TextTurnRequest) -> dict[str, object] | JSONResponse:
    store = session_store()
    query = request.text.strip()
    resolved_asset_ids: list[str] | None = None
    try:
        session = store.get(request.session_id)
        if request.expected_revision is not None and session.revision != request.expected_revision:
            raise SessionRevisionConflict(
                f"session revision is {session.revision}, expected {request.expected_revision}"
            )
        if not query:
            raise InvalidSessionState("text turn cannot be empty")

        dispatch_session = session
        library_root: Path | None = None
        library_assets: list | None = None
        if request.selected_asset_ids is not None:
            client_asset_ids = _unique_ids(request.selected_asset_ids)
            selected = []
            if client_asset_ids:
                library_root = require_allowed_path(session.library_root, settings)
                library_assets = LibraryService().scan_live_photos(library_root)
                records = {asset.asset_id: asset for asset in library_assets}
                unknown = [asset_id for asset_id in client_asset_ids if asset_id not in records]
                if unknown:
                    raise InvalidSessionState(
                        f"unknown asset ids: {', '.join(unknown)}"
                    )
                selected = [records[asset_id] for asset_id in client_asset_ids]
            resolved_asset_ids = client_asset_ids
            dispatch_session = session.model_copy(
                update={
                    "source_asset_ids": resolved_asset_ids,
                    "selected_asset_ids": resolved_asset_ids,
                },
                deep=True,
            )
            media = (
                _assets_media(selected)
                if selected
                else TextSessionMedia(media_kind="NONE", asset_count=0)
            )
        else:
            media = _session_media(session)

        service = text_interaction_service()
        route = service.route(query, dispatch_session, media)
        retrieval = None
        if (
            media.asset_count == 0
            and route.family is not None
            and route.reply is None
            and route.clarification is None
            and route.asset_query
        ):
            if library_root is None:
                library_root = require_allowed_path(session.library_root, settings)
            if library_assets is None:
                library_assets = LibraryService().scan_live_photos(library_root)
            retrieval = semantic_asset_index().search(
                library_root,
                library_assets,
                route.asset_query,
                k=route.requested_count,
            )
            retrieved_ids = [match.asset_id for match in retrieval.matches]
            if retrieved_ids:
                resolved_asset_ids = retrieved_ids
                records = {asset.asset_id: asset for asset in library_assets}
                selected = [records[asset_id] for asset_id in resolved_asset_ids]
                dispatch_session = session.model_copy(
                    update={
                        "source_asset_ids": resolved_asset_ids,
                        "selected_asset_ids": resolved_asset_ids,
                    },
                    deep=True,
                )
                media = _assets_media(selected)
        result = service.execute(
            query,
            dispatch_session,
            media,
            route=route,
            retrieval=retrieval,
        )
        event = {
            "kind": "text_interaction_turn",
            "query": query,
            "status": result.status,
            "client_selected_asset_ids": request.selected_asset_ids,
            "resolved_asset_ids": resolved_asset_ids,
            "route": result.route.model_dump(mode="json"),
            "retrieval": (
                result.retrieval.model_dump(mode="json") if result.retrieval else None
            ),
            "candidate_tool_ids": result.candidate_tool_ids,
            "tool_call": result.tool_call.model_dump(mode="json") if result.tool_call else None,
            "stub_result": (
                result.stub_result.model_dump(mode="json") if result.stub_result else None
            ),
        }
        assistant_text = _assistant_text(result)
        updated = store.record_text_turn(
            request.session_id,
            user_text=query,
            assistant_text=assistant_text,
            event=event,
            resolved_asset_ids=resolved_asset_ids,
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
        return _failed_turn_response(
            store, request, query, "invalid_request", str(exc), 400, resolved_asset_ids
        )
    except PathOutsideAllowedRoots as exc:
        return _failed_turn_response(
            store, request, query, "path_rejected", str(exc), 403, resolved_asset_ids
        )
    except ValueError as exc:
        return _failed_turn_response(
            store, request, query, "route_error", str(exc), 422, resolved_asset_ids
        )
    except RuntimeError as exc:
        return _failed_turn_response(
            store, request, query, "runtime_unavailable", str(exc), 503, resolved_asset_ids
        )
    except Exception as exc:  # model/runtime availability boundary
        return _failed_turn_response(
            store,
            request,
            query,
            "planner_unavailable",
            f"text planner unavailable: {exc}",
            503,
            resolved_asset_ids,
        )


def _assistant_text(result: TextInteractionResult) -> str:
    return (
        result.route.reply
        or result.route.clarification
        or result.message
        or "本轮没有产生可展示结果。"
    )


def _failed_turn_response(
    store: WebSessionStore,
    request: TextTurnRequest,
    query: str,
    error_kind: str,
    message: str,
    status_code: int,
    resolved_asset_ids: list[str] | None,
) -> JSONResponse:
    revision: int | None = None
    if query:
        event = {
            "kind": "text_interaction_turn",
            "query": query,
            "status": "error",
            "client_selected_asset_ids": request.selected_asset_ids,
            "resolved_asset_ids": resolved_asset_ids,
            "route": None,
            "retrieval": None,
            "candidate_tool_ids": [],
            "tool_call": None,
            "stub_result": None,
            "error": {"kind": error_kind, "message": message},
        }
        try:
            updated = store.record_text_turn(
                request.session_id,
                user_text=query,
                assistant_text=f"本轮请求失败：{message}",
                event=event,
                resolved_asset_ids=resolved_asset_ids,
                error_message=message,
                expected_revision=request.expected_revision,
            )
            revision = updated.revision
        except Exception:  # best-effort audit must not hide the original failure
            pass
    return JSONResponse(
        status_code=status_code,
        content={
            "detail": message,
            "status": error_kind,
            "session_revision": revision,
        },
    )


def _session_media(session: WebSessionState) -> TextSessionMedia:
    target_ids = session.selected_asset_ids or session.source_asset_ids
    if not target_ids:
        return TextSessionMedia(media_kind="NONE", asset_count=0)
    root = require_allowed_path(session.library_root, settings)
    records = {asset.asset_id: asset for asset in LibraryService().scan_live_photos(root)}
    selected = [records[asset_id] for asset_id in target_ids if asset_id in records]
    if len(selected) != len(target_ids):
        raise InvalidSessionState("session assets are stale or missing from the library")
    return _assets_media(selected)


def _assets_media(selected: list) -> TextSessionMedia:
    kinds = {str(asset.metadata.get("media_type", "image")).upper() for asset in selected}
    normalized = {"LIVE_PHOTO" if value == "LIVE_PHOTO" else "IMAGE" for value in kinds}
    media_kind = next(iter(normalized)) if len(normalized) == 1 else "MIXED"
    return TextSessionMedia(media_kind=media_kind, asset_count=len(selected))


def _unique_ids(values: list[str]) -> list[str]:
    return list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))
