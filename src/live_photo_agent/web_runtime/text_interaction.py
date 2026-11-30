from __future__ import annotations

from dataclasses import dataclass
from inspect import Parameter, signature
import json
import re
from threading import Lock
from time import perf_counter
from typing import Any

from pydantic import BaseModel, Field

from ..brain import QwenPlanner
from .mobile_tool_stubs import (
    MOBILE_SDK_TOOL_STUBS,
    MobileSdkNullExecutor,
    MobileSdkStubResult,
    MobileSdkToolSpec,
    model_tool_schema,
)
from .sessions import WebChatMessage, WebSessionState
from .semantic_asset_index import SemanticAssetRetrieval


ALLOWED_FAMILIES = {"COMPOSE", "STYLE", "TEMPORAL", "ANALYZE"}


class SemanticRouteDecision(BaseModel):
    family: str | None = None
    instruction: str = ""
    reply: str | None = None
    clarification: str | None = None
    asset_query: str = ""
    requested_count: int = 1
    raw_output: str = ""
    latency_ms: int = 0


class ModelToolCall(BaseModel):
    tool_id: str
    arguments: dict[str, object] = Field(default_factory=dict)
    raw_output: str = ""
    latency_ms: int = 0


class TextInteractionResult(BaseModel):
    query: str
    route: SemanticRouteDecision
    media_kind: str
    asset_count: int
    candidate_tool_ids: list[str] = Field(default_factory=list)
    tool_call: ModelToolCall | None = None
    stub_result: MobileSdkStubResult | None = None
    retrieval: SemanticAssetRetrieval | None = None
    status: str
    message: str = ""


@dataclass(slots=True)
class TextSessionMedia:
    media_kind: str
    asset_count: int


class DesktopTextToolPlanner:
    """Two-stage semantic route + bounded native function-call planner."""

    def __init__(self, planner: QwenPlanner | None = None) -> None:
        self.planner = planner or QwenPlanner()
        self._lock = Lock()

    def route(
        self,
        query: str,
        media: TextSessionMedia,
        history: list[WebChatMessage] | None = None,
    ) -> SemanticRouteDecision:
        system = (
            "你是手机与网页共享的媒体语义路由器。只输出一个JSON对象，不要markdown。"
            "你只决定语义族，不决定具体工具、asset ID、文件或SDK。"
            "允许family: COMPOSE(拼贴/转场/画布组合), STYLE(滤镜/调色/模糊/美颜/动感/水印), "
            "TEMPORAL(裁剪/倒放/变速/镜像/换封面), ANALYZE(XDR或分析)。"
            "“转场/transition/淡入淡出转场”必须是COMPOSE，不得归入TEMPORAL；"
            "“上下竖排/拼贴/拼接”也必须是COMPOSE。"
            "素材存在不代表用户要求编辑，禁止从宿主素材臆测动作。"
            "问候、你是谁、能力介绍、普通知识问答必须输出 {\"reply\":\"...\"}，即使当前有素材。"
            "ANALYZE只用于用户明确要求分析、摘要、主色或XDR，不能用于能力问答。"
            "示例：用户说“你是谁？请介绍自己”应输出 {\"reply\":\"我是Live Photo Agent...\"}。"
            "示例：用户说“给两段视频添加淡入淡出转场”应输出 "
            "{\"family\":\"COMPOSE\",\"instruction\":\"淡入淡出转场\"}。"
            "信息不足输出 {\"clarification\":\"...\"}；"
            "媒体操作输出 {\"family\":\"STYLE\",\"instruction\":\"用户要求的效果\"}。"
            "当asset_count=0且用户描述了要找的素材时，还必须输出asset_query和requested_count；"
            "asset_query只保留画面主体、场景、动作或时间语义，禁止包含滤镜、倒放、拼贴等编辑效果。"
            "requested_count必须是1到6的整数；转场通常为2，上下三段通常为3。"
            "如果asset_count=0且用户只说‘这张/它’、没有任何可检索内容，输出clarification，"
            "不要臆造asset_query。"
            "示例：‘给雨中攀爬围栏的恐龙加黑白’且无素材时输出"
            "{\"family\":\"STYLE\",\"instruction\":\"黑白滤镜\","
            "\"asset_query\":\"雨中攀爬围栏的恐龙\",\"requested_count\":1}。"
        )
        user = (
            f"用户原话：{query}\n"
            f"宿主事实：media_kind={media.media_kind}, asset_count={media.asset_count}。"
        )
        messages = [{"role": "system", "content": system}]
        messages.extend(
            {"role": item.role, "content": item.text}
            for item in (history or [])[-6:]
            if item.role in {"user", "assistant"} and item.text.strip()
        )
        messages.append({"role": "user", "content": user})
        raw, latency = self._generate(
            messages,
            tools=None,
            max_new_tokens=96,
        )
        payload = _extract_json_object(raw)
        family = str(payload.get("family", "")).upper() or None
        if family is not None and family not in ALLOWED_FAMILIES:
            raise ValueError(f"unsupported semantic family: {family}")
        try:
            requested_count = int(payload.get("requested_count", 1))
        except (TypeError, ValueError):
            requested_count = 1
        asset_query_raw = payload.get("asset_query", "")
        asset_query = asset_query_raw.strip() if isinstance(asset_query_raw, str) else ""
        return SemanticRouteDecision(
            family=family,
            instruction=str(payload.get("instruction", "")),
            reply=str(payload["reply"]) if payload.get("reply") else None,
            clarification=(
                str(payload["clarification"]) if payload.get("clarification") else None
            ),
            asset_query=asset_query,
            requested_count=max(1, min(requested_count, 6)),
            raw_output=raw,
            latency_ms=latency,
        )

    def bind_tool(
        self,
        query: str,
        route: SemanticRouteDecision,
        media: TextSessionMedia,
        candidates: list[MobileSdkToolSpec],
    ) -> ModelToolCall:
        if not candidates:
            raise ValueError("no compatible mobile SDK stub")
        system = (
            "你是媒体工具绑定器。必须且只能调用提供的一个function，不要输出解释。"
            "工具参数只描述效果，不得生成asset ID、文件路径、URI或SDK参数。"
            "宿主会绑定真实素材。用户明确说Live Photo滤镜/动感/封面时，优先选择live_photo专用工具。"
        )
        user = (
            f"用户原话：{query}\n语义族：{route.family}\n语义要求：{route.instruction}\n"
            f"宿主事实：media_kind={media.media_kind}, asset_count={media.asset_count}。"
        )
        schemas = [model_tool_schema(spec) for spec in candidates]
        raw, latency = self._generate(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            tools=schemas,
            max_new_tokens=128,
        )
        payload = _extract_tool_call(raw)
        tool_id = str(payload.get("name", ""))
        allowed = {spec.tool_id for spec in candidates}
        if tool_id not in allowed:
            raise ValueError(f"model selected tool outside host catalog: {tool_id}")
        arguments = payload.get("arguments", {})
        if isinstance(arguments, str):
            arguments = json.loads(arguments)
        if not isinstance(arguments, dict):
            raise ValueError("tool arguments must be an object")
        # IDs and paths are not part of any schema, but strip them again at the boundary.
        for forbidden in ("asset_id", "asset_ids", "path", "paths", "uri", "output_dir"):
            arguments.pop(forbidden, None)
        return ModelToolCall(
            tool_id=tool_id,
            arguments=arguments,
            raw_output=raw,
            latency_ms=latency,
        )

    def _generate(
        self,
        messages: list[dict[str, str]],
        *,
        tools: list[dict[str, object]] | None,
        max_new_tokens: int,
    ) -> tuple[str, int]:
        with self._lock:
            runtime = self.planner._get_or_create_local_runtime()
            tokenizer = runtime.tokenizer
            model = runtime.model
            template_kwargs: dict[str, object] = {
                "tokenize": False,
                "add_generation_prompt": True,
            }
            if tools is not None:
                template_kwargs["tools"] = tools
            prompt = tokenizer.apply_chat_template(messages, **template_kwargs)
            inputs = tokenizer(prompt, return_tensors="pt")
            device = getattr(model, "device", None)
            if device is not None:
                inputs = {key: value.to(device) for key, value in inputs.items()}
            import torch

            started = perf_counter()
            with torch.no_grad():
                output = model.generate(
                    **inputs,
                    max_new_tokens=max_new_tokens,
                    do_sample=False,
                    use_cache=True,
                )
            generated = output[:, inputs["input_ids"].shape[1] :]
            text = tokenizer.decode(generated[0], skip_special_tokens=True).strip()
            latency = int((perf_counter() - started) * 1000)
            del output, generated, inputs
            return text, latency


class TextInteractionService:
    def __init__(self, planner: DesktopTextToolPlanner | None = None) -> None:
        self.planner = planner or DesktopTextToolPlanner()

    def execute(
        self,
        query: str,
        session: WebSessionState,
        media: TextSessionMedia,
        *,
        route: SemanticRouteDecision | None = None,
        retrieval: SemanticAssetRetrieval | None = None,
    ) -> TextInteractionResult:
        route = route or self.route(query, session, media)
        if route.reply is not None:
            return TextInteractionResult(
                query=query, route=route, media_kind=media.media_kind,
                asset_count=media.asset_count, retrieval=retrieval, status="reply"
            )
        if route.clarification is not None or route.family is None:
            return TextInteractionResult(
                query=query, route=route, media_kind=media.media_kind,
                asset_count=media.asset_count, retrieval=retrieval, status="clarification"
            )
        if media.asset_count == 0:
            return TextInteractionResult(
                query=query,
                route=route,
                media_kind=media.media_kind,
                asset_count=0,
                retrieval=retrieval,
                status="needs_assets",
                message=(
                    "没有检索到匹配素材，请补充要找的主体、场景或动作。"
                    if route.asset_query
                    else "请描述要查找的素材，或先选择至少一个素材。"
                ),
            )
        candidates = compatible_stub_tools(route.family, media)
        if not candidates:
            return TextInteractionResult(
                query=query,
                route=route,
                media_kind=media.media_kind,
                asset_count=media.asset_count,
                retrieval=retrieval,
                status="needs_assets",
                message="检索到的素材类型或数量不满足该编辑操作，请补充条件或手动选择。",
            )
        call = self.planner.bind_tool(query, route, media, candidates)
        stub = MobileSdkNullExecutor().invoke(call.tool_id, session, call.arguments)
        retrieved_count = len(retrieval.matches) if retrieval is not None else 0
        retrieval_note = f"已检索并选择 {retrieved_count} 个匹配素材，" if retrieved_count else ""
        return TextInteractionResult(
            query=query,
            route=route,
            media_kind=media.media_kind,
            asset_count=media.asset_count,
            candidate_tool_ids=[spec.tool_id for spec in candidates],
            tool_call=call,
            stub_result=stub,
            retrieval=retrieval,
            status="stub_reached",
            message=(
                f"{retrieval_note}路由验证完成；已到达手机工具 {call.tool_id}。"
                "网页端没有执行手机 SDK，也没有生成或发布媒体。"
            ),
        )

    def route(
        self,
        query: str,
        session: WebSessionState,
        media: TextSessionMedia,
    ) -> SemanticRouteDecision:
        parameters = list(signature(self.planner.route).parameters.values())
        supports_history = len(parameters) >= 3 or any(
            item.kind == Parameter.VAR_POSITIONAL for item in parameters
        )
        if supports_history:
            return self.planner.route(query, media, session.messages)
        return self.planner.route(query, media)


def compatible_stub_tools(family: str, media: TextSessionMedia) -> list[MobileSdkToolSpec]:
    rows = [
        spec for spec in MOBILE_SDK_TOOL_STUBS
        if spec.family == family
        and media.media_kind in spec.accepted_media
        and spec.min_assets <= media.asset_count <= spec.max_assets
    ]
    if len(rows) > 10:
        raise RuntimeError(f"dynamic tool catalog exceeds mobile limit: {len(rows)}")
    return rows


def _extract_json_object(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL)
    try:
        value = json.loads(cleaned)
        if isinstance(value, dict):
            return value
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    if start < 0:
        raise ValueError(f"model output contains no JSON object: {raw[:200]}")
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(cleaned)):
        char = cleaned[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                value = json.loads(cleaned[start : index + 1])
                if isinstance(value, dict):
                    return value
                break
    raise ValueError(f"cannot parse model JSON object: {raw[:200]}")


def _extract_tool_call(raw: str) -> dict[str, Any]:
    match = re.search(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", raw, flags=re.DOTALL)
    return _extract_json_object(match.group(1) if match else raw)
