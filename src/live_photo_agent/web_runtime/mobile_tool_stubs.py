from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from .sessions import InvalidSessionState, WebSessionState


class MobileSdkToolSpec(BaseModel):
    tool_id: str
    family: str
    description: str
    sdk_backend: str
    min_assets: int = 1
    max_assets: int = 1
    parameter_schema: dict[str, str] = Field(default_factory=dict)
    execution_mode: str = "null_stub"


class MobileSdkStubResult(BaseModel):
    tool_id: str
    dispatch_status: str = "reached_stub"
    reached: bool = True
    implemented: bool = False
    sdk_backend: str
    bound_asset_ids: list[str] = Field(default_factory=list)
    resolved_arguments: dict[str, object] = Field(default_factory=dict)
    artifact: None = None
    validated: bool = False
    publish_eligible: bool = False


def _spec(
    tool_id: str,
    family: str,
    description: str,
    sdk_backend: str,
    *,
    min_assets: int = 1,
    max_assets: int = 6,
    parameters: dict[str, str] | None = None,
) -> MobileSdkToolSpec:
    return MobileSdkToolSpec(
        tool_id=tool_id,
        family=family,
        description=description,
        sdk_backend=sdk_backend,
        min_assets=min_assets,
        max_assets=max_assets,
        parameter_schema=parameters or {},
    )


MOBILE_SDK_TOOL_STUBS = (
    _spec("video_mirror", "TEMPORAL", "左右翻转视频", "vivo_videoeditorsdk"),
    _spec("video_blur", "STYLE", "视频背景模糊", "vivo_videoeditorsdk"),
    _spec("video_timeline_effect", "TEMPORAL", "时间线缩放效果", "vivo_videoeditorsdk"),
    _spec("video_motion_effect", "STYLE", "视频动感光效", "vivo_mediaeffectsdk", parameters={"effect": "string"}),
    _spec("video_transition", "COMPOSE", "两段视频转场", "vivo_videoeditorsdk", min_assets=2, max_assets=2, parameters={"effect": "string"}),
    _spec("video_fit_band", "COMPOSE", "适配画布并保留背景", "vivo_videoeditorsdk", max_assets=1),
    _spec("video_crop_band", "COMPOSE", "裁剪适配画布", "vivo_videoeditorsdk", max_assets=1),
    _spec("video_vertical_stack", "COMPOSE", "三段视频上下竖排", "vivo_videoeditorsdk", min_assets=3, max_assets=3),
    _spec("video_dynamic_sticker", "STYLE", "动态贴纸叠加", "vivo_videoeditorsdk", min_assets=2, max_assets=2),
    _spec("video_border_watermark", "STYLE", "边框与 LIVE 水印", "vivo_videoeditorsdk"),
    _spec("video_filter", "STYLE", "视频色彩与影调滤镜", "vivo_videoeditorsdk", parameters={"effect": "string"}),
    _spec("video_speed", "TEMPORAL", "视频变速", "vivo_videoeditorsdk", parameters={"speed": "number"}),
    _spec("video_reverse", "TEMPORAL", "视频倒放", "vivo_videoreverser"),
    _spec("brighten", "STYLE", "图片提亮", "vivo_imageprocesssdk", parameters={"brightness": "number"}),
    _spec("sharpen", "STYLE", "图片锐化", "vivo_imageprocesssdk", parameters={"sharpen": "number"}),
    _spec("denoise", "STYLE", "图片降噪", "vivo_imageprocesssdk", parameters={"denoise": "number"}),
    _spec("color_tone", "STYLE", "图片色彩影调", "vivo_imageprocesssdk", parameters={"effect": "string"}),
    _spec("portrait_beauty", "STYLE", "图片人像美颜", "vivo_imageprocesssdk", parameters={"smooth_skin": "integer"}),
    _spec("live_photo_filter_effect", "STYLE", "Live Photo 滤镜", "vivo_livephotosdk+vivo_videoeditorsdk", parameters={"effect": "string"}),
    _spec("live_photo_motion_effect", "STYLE", "Live Photo 动感特效", "vivo_livephotosdk+vivo_mediaeffectsdk", parameters={"effect": "string"}),
    _spec("set_display_frame", "TEMPORAL", "更换 Live Photo 封面", "vivo_livephotosdk", parameters={"cover_time_ms": "integer"}),
    _spec("live_xdr_process", "ANALYZE", "Live XDR 资源处理", "vivo_mediaeffectsdk", min_assets=0, max_assets=1),
)

MOBILE_SDK_TOOL_STUBS_BY_ID = {spec.tool_id: spec for spec in MOBILE_SDK_TOOL_STUBS}


def model_tool_schema(spec: MobileSdkToolSpec) -> dict[str, object]:
    """OpenAI/HF chat-template compatible function schema using the Android tool ID."""
    properties = {
        name: {"type": "number" if kind == "number" else "integer" if kind == "integer" else "string"}
        for name, kind in spec.parameter_schema.items()
    }
    return {
        "type": "function",
        "function": {
            "name": spec.tool_id,
            "description": (
                f"{spec.description}。网页端当前仅验证路由；实际执行依赖 {spec.sdk_backend}。"
            ),
            "parameters": {
                "type": "object",
                "properties": properties,
                "additionalProperties": False,
            },
        },
    }


class MobileSdkNullExecutor:
    """Routing probe for tools whose implementation exists only in the vivo app."""

    def invoke(
        self,
        tool_id: str,
        session: WebSessionState,
        arguments: dict[str, Any] | None = None,
    ) -> MobileSdkStubResult:
        spec = MOBILE_SDK_TOOL_STUBS_BY_ID.get(tool_id)
        if spec is None:
            raise KeyError(tool_id)
        target_ids = session.selected_asset_ids or session.source_asset_ids
        if len(target_ids) not in range(spec.min_assets, spec.max_assets + 1):
            raise InvalidSessionState(
                f"{tool_id} requires {spec.min_assets}..{spec.max_assets} assets; "
                f"session provides {len(target_ids)}"
            )
        resolved = dict(arguments or {})
        if target_ids:
            # Host state is authoritative; a model cannot invent concrete IDs.
            resolved["asset_ids"] = list(target_ids)
        return MobileSdkStubResult(
            tool_id=tool_id,
            sdk_backend=spec.sdk_backend,
            bound_asset_ids=list(target_ids),
            resolved_arguments=resolved,
        )


def stub_audit_event(result: MobileSdkStubResult) -> dict[str, object]:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "kind": "mobile_sdk_stub_reached",
        "tool_id": result.tool_id,
        "sdk_backend": result.sdk_backend,
        "implemented": False,
        "artifact": None,
        "validated": False,
        "publish_eligible": False,
        "bound_asset_ids": result.bound_asset_ids,
        "resolved_arguments": result.resolved_arguments,
    }
