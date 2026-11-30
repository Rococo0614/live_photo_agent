from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .capability.contracts import TOOL_CONTRACTS
from .config import settings
from .models import AgentRequest, ExecutionPlan, ToolName


@dataclass(slots=True)
class QwenMessage:
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: ToolName
    level: str
    purpose: str
    when_to_use: str
    arguments: dict[str, str]
    output_schema: dict[str, str]


@dataclass(slots=True)
class LocalHFPlannerRuntime:
    tokenizer: Any
    model: Any


def _resolve_hf_model_dir(raw_model_dir: Path) -> Path:
    """Resolve Hugging Face cache roots to a concrete snapshot directory."""
    if (raw_model_dir / "config.json").exists():
        return raw_model_dir

    snapshots_dir = raw_model_dir / "snapshots"
    if not snapshots_dir.exists() or not snapshots_dir.is_dir():
        raise RuntimeError(
            f"LPA_LOCAL_MODEL_DIR does not look like a model directory: {raw_model_dir}"
        )

    ref_main = raw_model_dir / "refs" / "main"
    if ref_main.exists():
        ref_value = ref_main.read_text(encoding="utf-8").strip()
        if ref_value:
            candidate = snapshots_dir / ref_value
            if candidate.exists() and candidate.is_dir() and (candidate / "config.json").exists():
                return candidate

    candidates = sorted(path for path in snapshots_dir.iterdir() if path.is_dir())
    for candidate in candidates:
        if (candidate / "config.json").exists():
            return candidate

    raise RuntimeError(
        f"No usable snapshot found under {snapshots_dir}. Expected config.json in at least one snapshot directory."
    )


def _ensure_torch_autocast_compat(torch_module: Any) -> None:
    """Patch torch.is_autocast_enabled for transformers versions expecting a device_type arg."""
    original = getattr(torch_module, "is_autocast_enabled", None)
    if original is None:
        return
    if getattr(original, "_lpa_device_type_compat", False):
        return

    def _compat_is_autocast_enabled(device_type: str | None = None) -> bool:
        try:
            if device_type is None:
                return bool(original())
            return bool(original(device_type))
        except TypeError:
            return bool(original())

    setattr(_compat_is_autocast_enabled, "_lpa_device_type_compat", True)
    torch_module.is_autocast_enabled = _compat_is_autocast_enabled


TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name=ToolName.SCAN_LIBRARY,
        level="L0",
        purpose="Scan the library and build the current live photo inventory.",
        when_to_use="Use first when the request depends on the current asset set or global library context.",
        arguments={"library_root": "Optional path override for the library root."},
        output_schema={"asset_count": "int", "asset_ids": "string[]"},
    ),
    ToolSpec(
        name=ToolName.FILTER_SELECTED,
        level="L0",
        purpose="Prioritize and isolate assets explicitly selected by the user.",
        when_to_use="Use when selected_asset_ids are present in the request.",
        arguments={"selected_asset_ids": "List of selected asset IDs from the user request."},
        output_schema={"selected_count": "int", "selected_ids": "string[]"},
    ),
    ToolSpec(
        name=ToolName.SEARCH_BY_TEXT,
        level="L1",
        purpose="Narrow candidate assets using the user's request semantics.",
        when_to_use="Use when the request needs semantic retrieval or candidate narrowing.",
        arguments={"query": "Natural-language search query derived from the user goal."},
        output_schema={"match_count": "int", "matched_ids": "string[]"},
    ),
    ToolSpec(
        name=ToolName.SUMMARIZE_RESULTS,
        level="L1",
        purpose="Generate the final user-facing summary from the execution context.",
        when_to_use="Use as the final step after retrieval or planning tools have prepared the focus assets.",
        arguments={"response_style": "Desired response style such as concise or detailed."},
        output_schema={"response_style": "string", "focus_asset_ids": "string[]", "focus_asset_count": "int"},
    ),
    ToolSpec(
        name=ToolName.EXTRACT_KEY_FRAMES,
        level="L0",
        purpose="Extract representative frames from live photo motion clips.",
        when_to_use="Use before visual scoring tasks that require frame-level candidates.",
        arguments={
            "asset_ids": "Optional list of target asset IDs.",
            "frame_interval_ms": "Frame extraction interval in milliseconds.",
            "max_frames": "Maximum frames per asset.",
            "sampling_strategy": "Sampling mode: uniform or auto_adaptive based on clip dynamics.",
        },
        output_schema={
            "frame_count": "int",
            "frames_by_asset": "object<string,string[]>",
            "frame_interval_ms": "int",
            "sampling_strategy": "string",
            "effective_settings": "object<string,object>",
        },
    ),
    ToolSpec(
        name=ToolName.ESTIMATE_MOTION_SCORE,
        level="L0",
        purpose="Estimate motion quality scores for candidate live photos.",
        when_to_use="Use when ranking candidates by dynamic quality.",
        arguments={"asset_ids": "Optional list of target asset IDs."},
        output_schema={"motion_scores": "object<string,float>"},
    ),
    ToolSpec(
        name=ToolName.SUBJECT_SEGMENTATION,
        level="L0",
        purpose="Generate subject segmentation masks for assets.",
        when_to_use="Use when composition requires foreground/background understanding.",
        arguments={
            "asset_ids": "Optional list of target asset IDs.",
            "mode": "Segmentation strategy, e.g. person_first.",
        },
        output_schema={
            "mask_count": "int",
            "segmented_asset_ids": "string[]",
            "mask_paths": "object<string,string>",
            "foreground_ratios": "object<string,float>",
        },
    ),
    ToolSpec(
        name=ToolName.SELECT_COVER_FRAME,
        level="L0",
        purpose="Select cover frames for selected assets.",
        when_to_use="Use when final output requires cover recommendation.",
        arguments={
            "asset_ids": "Optional list of target asset IDs.",
            "strategy": "Cover frame policy: auto_adaptive, sharpest, vibrant, first, middle, or last.",
        },
        output_schema={"cover_frames": "object<string,string>", "strategy": "string"},
    ),
    ToolSpec(
        name=ToolName.CLIP_TRIM,
        level="L0",
        purpose="Trim motion clip segments.",
        when_to_use="Use to normalize segment duration before concatenation.",
        arguments={
            "asset_ids": "Optional list of target asset IDs.",
            "start_ms": "Trim start offset in milliseconds.",
            "end_ms": "Trim end offset in milliseconds.",
        },
        output_schema={"trimmed_segments": "object<string,object>"},
    ),
    ToolSpec(
        name=ToolName.CLIP_SPEED,
        level="L0",
        purpose="Apply speed changes to clip segments.",
        when_to_use="Use when pacing needs adjustment before export.",
        arguments={
            "asset_ids": "Optional list of target asset IDs.",
            "speed": "Playback speed ratio.",
        },
        output_schema={"speed_adjusted_segments": "object<string,object>"},
    ),
    ToolSpec(
        name=ToolName.COLOR_ENHANCE,
        level="L0",
        purpose="Apply baseline color enhancement profile.",
        when_to_use="Use when clips need consistent visual tone.",
        arguments={
            "asset_ids": "Optional list of target asset IDs.",
            "profile": "Enhancement preset profile.",
        },
        output_schema={"enhanced_assets": "object<string,string>", "profile": "string"},
    ),
    ToolSpec(
        name=ToolName.STABILIZE_CLIP,
        level="L0",
        purpose="Stabilize shaky motion clips.",
        when_to_use="Use when motion instability harms output quality.",
        arguments={"asset_ids": "Optional list of target asset IDs."},
        output_schema={"stabilized_assets": "object<string,string>"},
    ),
    ToolSpec(
        name=ToolName.CONCAT_CLIPS,
        level="L0",
        purpose="Concatenate ordered clip segments into one timeline.",
        when_to_use="Use after clip-level transforms and before final overlays/export.",
        arguments={
            "asset_ids": "Optional list of target asset IDs.",
            "order": "Optional explicit concatenation order.",
            "layout": "Composition mode: timeline, horizontal, vertical, triptych_portrait, or triptych_landscape.",
            "canvas": "Canvas size for spatial composition, e.g. 1080x1920.",
        },
        output_schema={"timeline_id": "string", "segment_count": "int"},
    ),
    ToolSpec(
        name=ToolName.ADD_TEXT_OVERLAY,
        level="L0",
        purpose="Add text overlay to current timeline.",
        when_to_use="Use for social caption/title rendering into video.",
        arguments={
            "text": "Overlay text content.",
            "style": "Overlay style preset.",
        },
        output_schema={"overlay_applied": "bool"},
    ),
    ToolSpec(
        name=ToolName.MIX_AUDIO_BGM,
        level="L0",
        purpose="Mix background music with timeline audio.",
        when_to_use="Use when output needs music enrichment.",
        arguments={
            "track_id": "BGM track identifier.",
            "gain_db": "Track gain in decibel.",
        },
        output_schema={"audio_mix_applied": "bool"},
    ),
    ToolSpec(
        name=ToolName.EXPORT_MP4,
        level="L0",
        purpose="Export final timeline to mp4.",
        when_to_use="Use as final media render step.",
        arguments={
            "output_name": "Output file base name.",
            "resolution": "Target resolution, e.g. 1080x1920.",
        },
        output_schema={"output_path": "string(path)", "duration_ms": "int"},
    ),
    ToolSpec(
        name=ToolName.EXTRACT_SUBJECT_MATTE,
        level="L0",
        purpose=(
            "Cut out the moving subject across an entire motion clip (per-frame alpha matte), "
            "preserving its motion trajectory rather than a single static frame."
        ),
        when_to_use=(
            "Use when the request wants a subject/person cut out of one live photo so it can be "
            "pasted onto another composition (e.g. 'expression', 'cutout', 'paste the moving person')."
        ),
        arguments={
            "asset_ids": "Optional list of target asset IDs (typically the single source live photo).",
            "mode": "Background-subtraction backend: mog2 or knn.",
        },
        output_schema={
            "matte_count": "int",
            "matted_asset_ids": "string[]",
            "average_foreground_ratios": "object<string,float>",
        },
    ),
    ToolSpec(
        name=ToolName.OVERLAY_SUBJECT_CLIP,
        level="L0",
        purpose="Composite a previously extracted subject matte onto the current timeline/canvas.",
        when_to_use=(
            "Use after concat_clips has built the background composition and extract_subject_matte has "
            "produced the cutout, to paste the moving subject onto that composition."
        ),
        arguments={
            "foreground_asset_id": "Asset ID whose subject matte (from extract_subject_matte) to paste.",
            "anchor": "Position preset: top_left, top_right, bottom_left, bottom_right, or center.",
            "scale": "Foreground scale factor relative to its own frame size, e.g. 0.45.",
            "x_offset": "Extra horizontal pixel offset from the anchor position.",
            "y_offset": "Extra vertical pixel offset from the anchor position.",
            "fit_mode": "Duration alignment: loop (repeat foreground to fill background) or trim.",
        },
        output_schema={"overlay_applied": "bool", "output_path": "string(path)"},
    ),
    ToolSpec(
        name=ToolName.SMART_COLLAGE,
        level="L2",
        purpose="Search assets by query, match template, VLM score, compose final video. Complete pipeline in one tool.",
        when_to_use="Use when user wants '三拼XXX' or collage from search. Pass query and k. Do NOT also call search_by_text.",
        arguments={
            "query": "Search query derived from user text, e.g. '小猫', '海边', '夜景'.",
            "k": "Number of assets to search (default 3).",
            "library_root": "Library root path.",
        },
        output_schema={"final_video": "string(path)", "recommendations": "object[]", "selected_template": "object"},
    ),
    ToolSpec(
        name=ToolName.TEMPLATE_COLLAGE,
        level="L2",
        purpose="Direct stacking collage: resize+crop videos per layout, no segmentation.",
        when_to_use="Use when user wants specific layout (左右拼, 上下拼) with selected assets.",
        arguments={
            "asset_paths": "List of video file paths to collage.",
            "layout_type": "Layout: vertical, horizontal, or grid.",
        },
        output_schema={"final_video": "string(path)", "layout_plan": "object"},
    ),
    ToolSpec(
        name=ToolName.LIVE_PHOTO_COLLAGE,
        level="L2",
        purpose="Full live photo collage: segment subjects, plan layout, compose final video.",
        when_to_use="Use when user wants subject-aware collage with segmentation (overlay pipeline).",
        arguments={
            "asset_paths": "List of video file paths.",
            "output_dir": "Output directory for intermediate files.",
        },
        output_schema={"final_video": "string(path)", "manifest": "object", "layout_plan": "object"},
    ),
    ToolSpec(
        name=ToolName.ASSET_SUMMARIZE,
        level="L2",
        purpose="VLM-based asset content summarization. Builds search index from video frames.",
        when_to_use="Use when search index is empty or needs rebuild. Loads VLM on-demand.",
        arguments={
            "library_root": "Library root path.",
            "force_rebuild": "Force rebuild all summaries (default false).",
        },
        output_schema={"summarized_count": "int", "updated_index": "string(path)"},
    ),
)


class QwenPlanner:
    def __init__(self) -> None:
        self._local_runtime: LocalHFPlannerRuntime | None = None

    def reset_runtime(self) -> None:
        self._local_runtime = None

    def create_plan(self, request: AgentRequest, library_summary: dict[str, object]) -> ExecutionPlan:
        if str(request.mode).strip().lower() == "chat":
            plan = self._call_local_chat_planner(request, library_summary)
        else:
            plan = self._call_local_hf_planner(request, library_summary)
        self._trim_inference_memory()
        return plan

    def chat(self, user_text: str, library_summary: dict[str, object] | None = None) -> str:
        """Generate a natural-language reply for conversation intents.

        Reuses the local HF runtime; no JSON parsing — just text generation.
        """
        runtime = self._get_or_create_local_runtime()
        try:
            import torch
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("Local HF backend requires torch.") from exc

        system_prompt = (
            "你是 Live Photo Agent 的对话助手。用户用自然语言和你交流，"
            "你用简洁友好的中文回复。如果用户想做拼贴、剪辑或搜索素材，"
            "建议他们在输入框里描述需求（例如「三拼小猫」），系统会自动规划工具。"
        )
        lib_count = (library_summary or {}).get("asset_count", "未知")
        user_prompt = (
            f"（背景：当前素材库有 {lib_count} 个素材）\n"
            f"用户说：{user_text}\n"
            "请用一两句话友好地回复。"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        prompt = runtime.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = runtime.tokenizer(prompt, return_tensors="pt")
        if hasattr(runtime.model, "device") and runtime.model.device is not None:
            inputs = {k: v.to(runtime.model.device) for k, v in inputs.items()}

        with torch.no_grad():
            out = runtime.model.generate(
                **inputs,
                max_new_tokens=128,
                do_sample=False,
                use_cache=True,
            )

        generated_tokens = out[:, inputs["input_ids"].shape[1]:]
        reply = runtime.tokenizer.decode(generated_tokens[0], skip_special_tokens=True).strip()

        del out, generated_tokens, inputs
        self._trim_inference_memory()
        return reply

    def _trim_inference_memory(self) -> None:
        """Free KV cache / intermediate tensors, keep model weights resident."""
        try:
            import gc
            import torch
        except Exception:
            return
        gc.collect()
        torch.cuda.synchronize()
        torch.cuda.empty_cache()
        if hasattr(torch.cuda, 'ipc_collect'):
            torch.cuda.ipc_collect()

    def runtime_info(self) -> dict[str, object]:
        from .web_runtime.readiness import ComponentStatus, planner_readiness

        readiness = planner_readiness(settings)
        if readiness.status != ComponentStatus.READY:
            raise RuntimeError(readiness.detail)
        info: dict[str, object] = {
            "planner_backend": "local_hf",
            "planner_model_dir": str(settings.local_model_dir) if settings.local_model_dir else None,
            "local_device": settings.local_device,
            "local_dtype": settings.local_dtype,
            "local_quantization": settings.local_quantization,
            "status": readiness.status.value,
            "detail": readiness.detail,
        }
        return info

    def _call_local_hf_planner(self, request: AgentRequest, library_summary: dict[str, object]) -> ExecutionPlan:
        runtime = self._get_or_create_local_runtime()
        local_messages = self._build_local_messages(request, library_summary)

        try:
            import torch
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("Local HF backend requires torch. Install torch in the active environment.") from exc

        prompt = runtime.tokenizer.apply_chat_template(local_messages, tokenize=False, add_generation_prompt=True)
        inputs = runtime.tokenizer(prompt, return_tensors="pt")
        if hasattr(runtime.model, "device") and runtime.model.device is not None:
            inputs = {k: v.to(runtime.model.device) for k, v in inputs.items()}

        with torch.no_grad():
            out = runtime.model.generate(
                **inputs,
                max_new_tokens=settings.local_max_new_tokens,
                do_sample=False,
                use_cache=True,
            )

        generated_tokens = out[:, inputs["input_ids"].shape[1] :]
        generated_text = runtime.tokenizer.decode(generated_tokens[0], skip_special_tokens=True).strip()

        del out, generated_tokens, inputs
        import gc
        gc.collect()
        if runtime.model.device is not None and str(runtime.model.device) != "cpu":
            torch.cuda.empty_cache()

        plan_dict = self._parse_json_text(generated_text)
        return ExecutionPlan.model_validate(plan_dict)

    def _get_or_create_local_runtime(self) -> LocalHFPlannerRuntime:
        if self._local_runtime is not None:
            return self._local_runtime

        model_dir = settings.local_model_dir
        if model_dir is None:
            raise RuntimeError("LPA_LOCAL_MODEL_DIR is required when planner backend is local_hf")

        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "Local HF backend requires transformers and torch. Install dependencies in the active environment."
            ) from exc

        dtype_raw = settings.local_dtype.strip().lower()
        dtype_map: dict[str, Any] = {
            "float32": torch.float32,
            "float16": torch.float16,
            "bfloat16": torch.bfloat16,
            "auto": "auto",
        }
        if dtype_raw not in dtype_map:
            raise RuntimeError("LPA_LOCAL_DTYPE must be one of: float32, float16, bfloat16, auto")

        device_raw = settings.local_device.strip().lower()
        if device_raw not in {"cpu", "cuda", "mps", "auto"}:
            raise RuntimeError("LPA_LOCAL_DEVICE must be one of: cpu, cuda, mps, auto")

        model_path = _resolve_hf_model_dir(Path(model_dir))
        _ensure_torch_autocast_compat(torch)

        tokenizer = AutoTokenizer.from_pretrained(str(model_path), trust_remote_code=True)

        quantization = settings.local_quantization.strip().lower()
        quant_config = None
        if quantization in ("4bit", "nf4", "bitsandbytes", "int4"):
            from transformers import BitsAndBytesConfig

            quant_config = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=dtype_map.get(dtype_raw, torch.bfloat16),
                bnb_4bit_use_double_quant=True,
                bnb_4bit_quant_type="nf4",
            )
        elif quantization in ("8bit", "int8"):
            from transformers import BitsAndBytesConfig

            quant_config = BitsAndBytesConfig(load_in_8bit=True)

        model_kwargs: dict[str, object] = {
            "trust_remote_code": True,
        }
        if quant_config is not None:
            model_kwargs["quantization_config"] = quant_config
        else:
            model_kwargs["dtype"] = dtype_map[dtype_raw]

        model_kwargs["device_map"] = "auto" if device_raw == "auto" else device_raw

        model = AutoModelForCausalLM.from_pretrained(str(model_path), **model_kwargs)

        # Avoid noisy warnings when do_sample=False.
        if hasattr(model, "generation_config"):
            model.generation_config.temperature = None
            model.generation_config.top_p = None
            model.generation_config.top_k = None

        self._local_runtime = LocalHFPlannerRuntime(tokenizer=tokenizer, model=model)
        return self._local_runtime

    def _build_local_messages(self, request: AgentRequest, library_summary: dict[str, object]) -> list[dict[str, str]]:
        payload = self._build_planner_payload(request, library_summary)
        raw_messages = payload.get("messages", [])
        local_messages: list[dict[str, str]] = []
        for msg in raw_messages:
            role = str(msg.get("role", "user")) if isinstance(msg, dict) else "user"
            content_raw = msg.get("content", "") if isinstance(msg, dict) else str(msg)
            if isinstance(content_raw, str):
                content = content_raw
            else:
                content = json.dumps(content_raw, ensure_ascii=False)
            local_messages.append({"role": role, "content": content})
        return local_messages

    def _call_local_chat_planner(
        self,
        request: AgentRequest,
        library_summary: dict[str, object],
    ) -> ExecutionPlan:
        """Parse chat into one constrained smart-collage command.

        Chat is not allowed to choose arbitrary L0 tools.  It may search, pick
        an existing template, or mutate the current result by replacing one
        slot.  The actual media workflow remains inside ``smart_collage``.
        """
        runtime = self._get_or_create_local_runtime()
        try:
            import torch
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("Local HF backend requires torch. Install torch in the active environment.") from exc

        templates = library_summary.get("template_catalog", [])
        state = library_summary.get("dialog_state", {})
        # Compact state: only what the model needs to decide. Full assignment
        # and recommendation lists are too long and confuse small models.
        compact_state = {
            "has_previous": bool(state.get("turn_count")),
            "previous_query": state.get("last_query", ""),
            "previous_asset_ids": state.get("last_asset_ids", []),
            "previous_template_id": state.get("last_template_id", ""),
            "previous_template_name": state.get("last_template_name", ""),
            "used_template_ids": state.get("template_history", []),
        }
        previous_asset_count = len(compact_state["previous_asset_ids"])
        matching_templates = [
            {
                "id": item.get("id", ""),
                "name": item.get("name", ""),
                "slot_count": item.get("slot_count", 0),
            }
            for item in templates
            if previous_asset_count and item.get("slot_count") == previous_asset_count
        ]
        prompt = (
            "你是 Live Photo 智能拼贴的命令解析器。只输出合法 JSON，不能输出解释。\n"
            "你只能选择已有模板，不能创建新模板，不能输出除 smart_collage 以外的媒体工具。\n"
            "\n"
            "## 核心任务：输出 action\n"
            "tool_calls[0].arguments 里必须包含一个 action 字段，取值只能是以下三种之一：\n"
             "- \"new_search\"：全新请求。用户提到新主题（猫/狗/海边/食物等），需要搜索新素材。\n"
             "  arguments 只需 query 和 k，asset_ids 留空。\n"
             "- \"replace_assets\"：用户说换一批素材/重新选一组，但没有要求换模板。\n"
             "  arguments 带 query、k，asset_ids 留空；后端保留当前模板并排除上一批素材。\n"
             "- \"change_template\"：用户对当前拼贴满意素材、只想换排版/布局/样式。\n"
             "  arguments 带 asset_ids（沿用上一轮的）；template_id 只有在用户明确指定模板时才填写，\n"
             "  否则不要猜模板 ID，由后端从同素材数量的可用模板中选择。\n"
            "- \"replace_slot\"：用户想换掉其中某一张。arguments 带 asset_ids、"
            "replace_slot_index 和 replace_query。\n"
            "\n"
            "## 判断标准\n"
            "下方「当前临时结果状态」是上一轮拼贴的素材、模板和结果。\n"
            "- has_previous 为 false → action=new_search。\n"
             "- 用户提到新的主题词 → action=new_search（即使上一轮有结果也忽略）。\n"
             "- 用户说换一批素材/重新挑一组，且没有要求换模板 → action=replace_assets。\n"
            "- 用户说换模板/换个样式/不要这个/来点不一样的，且没有新主题词 → action=change_template。\n"
            "- 用户说换掉某一张/第三张换成别的 → action=replace_slot。\n"
            "- 用户只是聊天/提问 → intent 为 conversation，tool_calls 为空。\n"
            "\n"
            "query 直接使用用户提到的主题词（如「猫」「去海边玩的照片」），不要编造素材 id。\n"
            "除非真的缺少必要信息，否则 need_clarification 保持 false。\n"
            "返回格式：{user_goal,intent,selected_asset_ids,required_context,need_clarification,"
            "clarification_questions,blocking_missing_info,tool_calls}。\n"
            "required_context 必须是字符串数组（例如 [\"沿用上一轮素材\"]），不能是对象。\n"
            "JSON 里所有键和字符串值必须用英文双引号，不能有单引号，键后面用冒号。\n"
            "输出示例（全新请求）：\n"
            '{"user_goal":"三拼小猫","intent":"smart_collage","selected_asset_ids":[],"required_context":[],"need_clarification":false,"clarification_questions":[],"blocking_missing_info":[],"tool_calls":[{"tool":"smart_collage","reason":"search and collage","arguments":{"action":"new_search","query":"小猫","k":3}}]}\n'
             "输出示例（换模板，沿用素材）：\n"
             '{"user_goal":"换个模板","intent":"smart_collage","selected_asset_ids":["a1","a2","a3"],"required_context":["沿用上一轮素材"],"need_clarification":false,"clarification_questions":[],"blocking_missing_info":[],"tool_calls":[{"tool":"smart_collage","reason":"reuse assets and let backend choose a valid alternative","arguments":{"action":"change_template","query":"小猫","k":3,"asset_ids":["a1","a2","a3"]}}]}\n\n'
             f"已有模板：{json.dumps(templates, ensure_ascii=False)}\n"
             f"当前素材数量对应的可用模板：{json.dumps(matching_templates, ensure_ascii=False)}\n"
             f"当前临时结果状态：{json.dumps(compact_state, ensure_ascii=False)}\n"
            f"用户请求：{request.text}\n"
        )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": request.text},
        ]
        rendered = runtime.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = runtime.tokenizer(rendered, return_tensors="pt")
        if hasattr(runtime.model, "device") and runtime.model.device is not None:
            inputs = {key: value.to(runtime.model.device) for key, value in inputs.items()}
        with torch.no_grad():
            output = runtime.model.generate(
                **inputs,
                max_new_tokens=min(settings.local_max_new_tokens, 512),
                do_sample=False,
                use_cache=True,
            )
        generated = output[:, inputs["input_ids"].shape[1]:]
        text = runtime.tokenizer.decode(generated[0], skip_special_tokens=True).strip()
        del output, generated, inputs
        print(f"  [chat_planner] raw output: {text[:600]!r}")
        plan_dict = self._parse_json_text(text)
        plan_dict = self._coerce_chat_plan_dict(plan_dict)
        return ExecutionPlan.model_validate(plan_dict)

    def _coerce_chat_plan_dict(self, plan_dict: dict[str, object]) -> dict[str, object]:
        """Tolerate sloppy LLM output for the chat planner.

        Small quantized models often emit:
          - required_context / clarification_questions / blocking_missing_info
            as a bare string instead of a list
          - tool_calls entries without a ``reason`` field
          - intents like "search" instead of "search_only"
        """
        # List-typed fields that models frequently emit as strings/dicts
        for field in ("required_context", "clarification_questions", "blocking_missing_info"):
            value = plan_dict.get(field)
            if isinstance(value, str) and value.strip():
                plan_dict[field] = [value.strip()]
            elif isinstance(value, str):
                plan_dict[field] = []
            elif isinstance(value, dict):
                # e.g. {"last_template_id": "T02"} — preserve as a single string summary
                plan_dict[field] = [str(value)]
            elif not isinstance(value, list):
                plan_dict[field] = []

        # selected_asset_ids must be a list
        if not isinstance(plan_dict.get("selected_asset_ids"), list):
            plan_dict["selected_asset_ids"] = []

        # tool_calls entries: fill missing reason, coerce arguments to dict
        calls = plan_dict.get("tool_calls")
        if isinstance(calls, list):
            for call in calls:
                if not isinstance(call, dict):
                    continue
                # Some models emit "type" instead of "tool"
                if "tool" not in call and "type" in call:
                    call["tool"] = call.pop("type")
                if not call.get("reason"):
                    call["reason"] = "chat command"
                if not isinstance(call.get("arguments"), dict):
                    call["arguments"] = {}
                args = call["arguments"]
                # Normalize action: models may omit it or use Chinese labels
                raw_action = str(args.get("action", "")).strip().lower()
                if raw_action in ("新搜索", "全新", "搜索", "search"):
                    args["action"] = "new_search"
                elif raw_action in ("换模板", "变更模板", "change", "换布局"):
                    args["action"] = "change_template"
                elif raw_action in ("换一批", "换素材", "重新选", "replace_assets"):
                    args["action"] = "replace_assets"
                elif raw_action in ("换一张", "替换", "replace"):
                    args["action"] = "replace_slot"
                elif not raw_action:
                    # Infer: asset_ids present → change_template, else new_search
                    args["action"] = "change_template" if args.get("asset_ids") else "new_search"

        # intent normalization for common LLM sloppiness
        intent = str(plan_dict.get("intent", "")).strip().lower()
        intent_aliases = {
            "search": "search_only",
            "collage": "smart_collage",
            "triptych": "smart_collage",
        }
        if intent in intent_aliases:
            plan_dict["intent"] = intent_aliases[intent]

        return plan_dict

    def _build_chat_payload(self, request: AgentRequest, library_summary: dict[str, object]) -> dict[str, object]:
        """Kept as a small inspection hook for UI/debug tooling."""
        return {
            "mode": "chat",
            "request": request.text,
            "library_summary": library_summary,
        }

    def _build_planner_payload(self, request: AgentRequest, library_summary: dict[str, object]) -> dict[str, object]:
        if str(request.mode).strip().lower() == "chat":
            return self._build_chat_payload(request, library_summary)
        tool_choices = "|".join(spec.name.value for spec in TOOL_SPECS)
        layout_assets = self._extract_layout_assets(request.layout_context)
        edit_directives = self._extract_edit_directives(request.layout_context)
        # 精简 tool_catalog：只保留 tool name + purpose + when_to_use + allowed_arguments
        # 不再塞 preconditions/side_effects/failure_modes/quality_metrics 等冗余字段
        tool_catalog = [
            {
                "tool": spec.name.value,
                "level": spec.level,
                "purpose": spec.purpose,
                "when_to_use": spec.when_to_use,
                "arguments": spec.arguments,
            }
            for spec in TOOL_SPECS
        ]
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": (
                    "You are the planning brain of a live photo agent.\n"
                    "\n"
                    "## Intent Labels\n"
                    "You must pick one of these exact intent labels:\n"
                    "- smart_collage: User wants a 3-panel collage from searched assets (三拼, 拼贴, 三格)\n"
                    "- template_collage: User wants a specific layout collage (左右拼, 上下拼, 横排, 竖排)\n"
                    "- triptych_export: User wants to export a triptych video (导出, 三拼导出)\n"
                    "- subject_overlay_composite: User wants to cut out a subject and overlay it (抠图, 叠加, 抠出来贴到)\n"
                    "- search_only: User only wants to search/browse assets (找, 看看, 有没有, 选)\n"
                    "- conversation: User is chatting, asking questions, or greeting (你好, 你能做什么, 谢谢)\n"
                    "\n"
                    "## Key Tool Selection Rules\n"
                    "- '三拼XXX' → smart_collage (query=XXX, k=3). Do NOT also call search_by_text — smart_collage does its own search internally.\n"
                    "- '左右拼/上下拼' with selected assets → template_collage\n"
                    "- '导出' → triptych_export (scan_library → concat_clips → export_mp4)\n"
                    "- '抠图/叠加' → subject_overlay_composite\n"
                    "- '找/有没有/看看' → search_by_text only\n"
                    "- '你好/谢谢/你能做什么' → conversation (no tools)\n"
                    "- For smart_collage, the tool_calls should be: [{tool:scan_library}, {tool:smart_collage, query:XXX, k:3}]. Nothing else.\n"
                    "\n"
                    "## Output Rules\n"
                    "- Return ONLY valid JSON matching the ExecutionPlan schema.\n"
                    "- intent MUST be one of the exact labels above (not a description).\n"
                    "- Plan only the tools required; never enumerate the whole catalog.\n"
                    "- Every tool_calls[].arguments must be concrete values (not null, '' or {}).\n"
                    "- smart_collage is a complete pipeline: search + template match + VLM score + compose. Do NOT decompose it into L0 tools.\n"
                    "- No prose, no markdown, no code fences.\n"
                    "\n"
                    "## Examples\n"
                    '{"user_goal":"三拼小猫","intent":"smart_collage","selected_asset_ids":[],"required_context":[],"need_clarification":false,"clarification_questions":[],"blocking_missing_info":[],"tool_calls":[{"tool":"scan_library","reason":"scan","arguments":{}},{"tool":"smart_collage","reason":"search and collage","arguments":{"query":"小猫","k":3}}]}\n'
                    '{"user_goal":"你好","intent":"conversation","selected_asset_ids":[],"required_context":[],"need_clarification":false,"clarification_questions":[],"blocking_missing_info":[],"tool_calls":[]}\n'
                    '{"user_goal":"三拼导出","intent":"triptych_export","selected_asset_ids":[],"required_context":[],"need_clarification":false,"clarification_questions":[],"blocking_missing_info":[],"tool_calls":[{"tool":"scan_library","reason":"scan","arguments":{}},{"tool":"concat_clips","reason":"build timeline","arguments":{}},{"tool":"export_mp4","reason":"export","arguments":{}}]}\n'
                    '{"user_goal":"换个模板","intent":"smart_collage","selected_asset_ids":["cat_1","cat_2","cat_3"],"required_context":[],"need_clarification":false,"clarification_questions":[],"blocking_missing_info":[],"tool_calls":[{"tool":"smart_collage","reason":"reuse pre-selected assets, change template","arguments":{"query":"cat","k":3,"asset_ids":["cat_1","cat_2","cat_3"],"exclude_template_id":"T07"}}]}\n'
                    "\n"
                    "## Slot Inheritance\n"
                    "If selected_asset_ids is non-empty, the user has already chosen assets (possibly from a previous turn via dialog state tracking). In this case:\n"
                    "- For smart_collage: still call scan_library + smart_collage, but smart_collage will use the pre-selected assets instead of searching.\n"
                    "- For template_collage: use the pre-selected assets directly with the requested template.\n"
                    "- Do NOT call search_by_text when selected_asset_ids is already provided.\n"
                ),
            },
        ]

        # Insert conversation history between system and current user message
        history = request.conversation_history or []
        if history:
            for turn in history[-6:]:  # last 3 turns (user+assistant = 6 messages)
                if isinstance(turn, dict):
                    role = str(turn.get("role", "user"))
                    text = str(turn.get("text", ""))
                    if text:
                        messages.append({"role": role, "content": text})

        messages.append({
            "role": "user",
            "content": json.dumps({
                "request": {
                    "text": request.text,
                    "selected_asset_ids": request.selected_asset_ids,
                    "guided_tool_names": [tool.value for tool in request.guided_tool_names],
                    "library_root": str(request.library_root),
                    "input_video_paths": [str(p) for p in request.input_video_paths],
                    "input_image_paths": [str(p) for p in request.input_image_paths],
                    "layout_context": request.layout_context,
                    "layout_assets": layout_assets,
                    "edit_directives": edit_directives,
                    "has_canvas_edits": bool(edit_directives),
                    "operation_log": request.operation_log,
                },
                "library_summary": library_summary,
                "tool_catalog": tool_catalog,
                "execution_plan_schema": {
                    "user_goal": "string",
                    "intent": "string (must be one of: smart_collage, template_collage, triptych_export, subject_overlay_composite, search_only, conversation)",
                    "selected_asset_ids": ["string"],
                    "required_context": ["string"],
                    "need_clarification": "boolean(default=false)",
                    "clarification_questions": ["string"],
                    "blocking_missing_info": ["string"],
                    "tool_calls": [
                        {
                            "tool": tool_choices,
                            "reason": "string",
                            "arguments": {"key": "value"},
                        }
                    ],
                },
            }, ensure_ascii=False),
        })

        return {
            "response_format": {"type": "json_object"},
            "messages": messages,
        }

    def _extract_layout_assets(self, layout_context: list[dict[str, object]]) -> list[dict[str, object]]:
        assets: list[dict[str, object]] = []
        for item in layout_context:
            if not isinstance(item, dict):
                continue
            asset_id = item.get("asset_id")
            if not asset_id:
                continue
            assets.append(
                {
                    "asset_id": str(asset_id),
                    "id": str(item.get("id", "")),
                    "label": str(item.get("label", "")),
                    "order": int(item.get("order", 0)) if isinstance(item.get("order"), int) else item.get("order"),
                    "grid": {
                        "x": item.get("grid_x"),
                        "y": item.get("grid_y"),
                        "w": item.get("grid_w"),
                        "h": item.get("grid_h"),
                    },
                    "z_index": item.get("z_index"),
                }
            )
        return assets

    def _extract_edit_directives(self, layout_context: list[dict[str, object]]) -> list[dict[str, object]]:
        directives: list[dict[str, object]] = []
        for item in layout_context:
            if not isinstance(item, dict):
                continue
            edit_rect = item.get("edit_rect")
            edit_prompt = item.get("edit_prompt")
            if not edit_rect and not edit_prompt:
                continue
            directives.append(
                {
                    "asset_id": str(item.get("asset_id", "")),
                    "layout_id": str(item.get("id", "")),
                    "label": str(item.get("label", "")),
                    "edit_prompt": str(edit_prompt or "").strip(),
                    "edit_rect": edit_rect if isinstance(edit_rect, dict) else None,
                }
            )
        return directives

    def _parse_json_text(self, text: str) -> dict[str, object]:
        stripped = text.strip()
        if stripped.startswith("```"):
            lines = [line for line in stripped.splitlines() if not line.startswith("```")]
            stripped = "\n".join(lines).strip()
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        start = stripped.find("{")
        end = stripped.rfind("}")
        if start == -1 or end == -1 or start >= end:
            raise RuntimeError("Planner text output is not valid JSON")
        candidate = stripped[start : end + 1]

        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        # Trailing garbage (phantom tokens): find the longest prefix that is
        # a balanced, complete JSON object. Walk brace-depth from start.
        import json as _json

        depth = 0
        in_string = False
        escape = False
        object_end = -1
        for idx, ch in enumerate(candidate):
            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    object_end = idx
                    break
        if object_end != -1:
            try:
                parsed = _json.loads(candidate[: object_end + 1])
                if isinstance(parsed, dict):
                    return parsed
            except _json.JSONDecodeError:
                pass

        # Fallback: single-quoted or unquoted-key JSON emitted by smaller
        # quantized models, e.g. {user_goal:"三拼小猫",intent:"smart_collage",...}
        # or {'user_goal': '三拼小猫', ...}.
        import ast
        import re

        try:
            reparsed = ast.literal_eval(candidate)
            if isinstance(reparsed, dict):
                return {str(key): value for key, value in reparsed.items()}
        except (ValueError, SyntaxError):
            pass

        # Unquoted keys with ':' or '=' separator:
        # {user_goal:"x",intent:"y"} or {user_goal="x",intent="y"}
        # → {"user_goal":"x","intent":"y"}
        try:
            unquoted_keys = re.sub(
                r"(?<![A-Za-z0-9_\"'])([A-Za-z_][A-Za-z0-9_]*)(?=\s*[:=])",
                r'"\1"',
                candidate,
            )
            unquoted_keys = re.sub(r'"(\w+)"\s*=', r'"\1":', unquoted_keys)
            # Missing colon entirely: {key,{...}} or {key,[...]} → {key:{...}}
            unquoted_keys = re.sub(r'"(\w+)"\s*,(\s*[\[{])', r'"\1":\2', unquoted_keys)
            parsed = json.loads(unquoted_keys)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        raise RuntimeError("Planner JSON payload must be an object")

    def preview_prompt(self, request: AgentRequest, library_summary: dict[str, object]) -> str:
        tool_catalog = [
            {
                "tool": spec.name.value,
                "level": spec.level,
                "purpose": spec.purpose,
                "when_to_use": spec.when_to_use,
                "allowed_arguments": list(spec.arguments.keys()),
                "argument_help": spec.arguments,
                "output_schema": spec.output_schema,
                "preconditions": list(contract.preconditions),
                "side_effects": list(contract.side_effects),
                "failure_modes": list(contract.failure_modes),
                "idempotent": contract.idempotent,
                "security_scope": contract.security_scope,
                "timeout_budget_ms": contract.timeout_budget_ms,
                "quality_metrics": list(contract.quality_metrics),
            }
            for spec in TOOL_SPECS
            for contract in [TOOL_CONTRACTS[spec.name]]
        ]
        messages = [
            QwenMessage(
                role="system",
                content=(
                    "You are the planning brain of a live photo agent. "
                    "Your job is to understand the user goal and return only JSON matching "
                    "the ExecutionPlan schema. Do not answer the user directly. "
                    "Do not invent tools outside the provided catalog or hidden workflow rules. "
                    "If guided_tool_names is non-empty, prefer those tools when they fit the request."
                ),
            ),
            QwenMessage(
                role="user",
                content=json.dumps(
                    {
                        "text": request.text,
                        "selected_asset_ids": request.selected_asset_ids,
                        "guided_tool_names": [tool.value for tool in request.guided_tool_names],
                        "layout_context": request.layout_context,
                        "layout_assets": self._extract_layout_assets(request.layout_context),
                        "edit_directives": self._extract_edit_directives(request.layout_context),
                        "operation_log": request.operation_log,
                        "library_summary": library_summary,
                        "tool_catalog": tool_catalog,
                    },
                    ensure_ascii=False,
                ),
            ),
        ]
        return "\n".join(f"{message.role}: {message.content}" for message in messages)
