from __future__ import annotations

import contextlib
import re
import tempfile
from pathlib import Path
from typing import Any, Generator

from ..capability.live_photo_cli import is_live_photo_container, unpack_motion_photo
from ..config import settings
from .local_vlm import chat_with_images, parse_json_response
from ..models import AssetPreprocessSummary, LivePhotoAsset
from .media_ops import MediaOps


class VLMSemanticAnalyzer:
    """Generate semantic enrichment for any media asset via local VLM inference.

    Supports live photos (packed or split jpg+mp4), plain images, and standalone
    video files. Media bytes are prepared inside a TemporaryDirectory context
    manager — unpacked on entry, sent to the VLM, then discarded on exit.
    No intermediate files persist after the call.
    """

    def __init__(self, media_ops: MediaOps | None = None) -> None:
        self.media_ops = media_ops or MediaOps()

    def enrich_summary(self, asset: LivePhotoAsset, base_summary: AssetPreprocessSummary | None = None) -> dict[str, Any]:
        summary = base_summary or AssetPreprocessSummary(media_format="livephoto" if asset.motion_path else "photo")
        semantic_payload = self._build_semantic_payload(asset=asset)
        # Filename-derived scan tags are intentionally not carried into a successful
        # semantic pass.  The persisted tags below must be attributable to pixels seen
        # by the VLM, not to an asset name such as ``dinosaur_climb``.
        tags = self._normalize_tags(
            list(semantic_payload.get("search_keywords", []))
            + list(semantic_payload.get("scene_tags", []))
            + list(semantic_payload.get("subject_tags", []))
            + list(semantic_payload.get("motion_tags", []))
            + [str(semantic_payload.get("theme", ""))]
        )
        content_summary = str(semantic_payload.get("summary") or summary.content_summary or asset.image_path.stem)
        coarse_semantics = dict(summary.coarse_semantics)
        coarse_semantics.update(
            {
                "scene": semantic_payload.get("scene_tags", []),
                "summary": content_summary,
                "subjects": semantic_payload.get("subject_tags", []),
                "motion": semantic_payload.get("motion_tags", []),
                "theme": semantic_payload.get("theme", ""),
            }
        )
        semantic_signals = dict(summary.semantic_signals)
        semantic_signals.update(
            {
                "producer": semantic_payload.get("producer", "local_vlm"),
                "model": semantic_payload.get("model", "local_vlm"),
                "source": semantic_payload.get("source", "local_vlm"),
                "summary": content_summary,
                "scene_tags": semantic_payload.get("scene_tags", []),
                "subject_tags": semantic_payload.get("subject_tags", []),
                "motion_tags": semantic_payload.get("motion_tags", []),
                "search_keywords": semantic_payload.get("search_keywords", []),
                "theme": semantic_payload.get("theme", ""),
                "frames_analyzed": semantic_payload.get("frames_analyzed", 1),
                "temporal_grid": semantic_payload.get("temporal_grid", False),
            }
        )
        provenance = dict(summary.provenance)
        provenance.update(
            {
                "semantic_producer": semantic_payload.get("producer", "local_vlm"),
                "semantic_version": semantic_payload.get("version", "v1"),
                "semantic_model": semantic_payload.get("model", "local_vlm"),
                "semantic_frames_analyzed": semantic_payload.get("frames_analyzed", 1),
                "semantic_temporal_grid": semantic_payload.get("temporal_grid", False),
            }
        )
        return {
            "content_tags": tags,
            "content_summary": content_summary,
            "semantic_signals": semantic_signals,
            "coarse_semantics": coarse_semantics,
            "provenance": provenance,
        }

    def _build_semantic_payload(self, asset: LivePhotoAsset) -> dict[str, Any]:
        from ..web_runtime.vlm_identity import (
            VLM_REPO_ID,
            VLM_REVISION,
            vlm_manifest_matches,
        )

        model_root = (
            Path(settings.vlm_model_dir).expanduser().resolve()
            if settings.vlm_model_dir
            else None
        )
        pinned = bool(model_root and vlm_manifest_matches(model_root))
        provider = "qwen3_vl" if pinned else "local_vlm"
        model_name = (
            f"{VLM_REPO_ID}@{VLM_REVISION}"
            if pinned
            else (model_root.name if model_root else "local_vlm")
        )
        source = "local_vlm"

        payload = self._call_local_vlm(asset)
        if payload is None:
            raise RuntimeError("VLM returned no visual semantics")

        payload.setdefault("producer", provider)
        payload.setdefault("model", model_name)
        payload.setdefault("source", source)
        payload.setdefault("version", "v1")
        return payload

    def _call_local_vlm(self, asset: LivePhotoAsset) -> dict[str, Any] | None:
        """调用本地 VLM 分析素材，返回语义 payload dict。"""
        from PIL import Image
        import cv2

        with self._media_context(asset) as (image_path, video_path, has_video, has_image):
            if not has_video and not has_image:
                return None

            images: list[Image.Image] = []
            frame_count = 0
            temporal_grid = False
            if has_video and video_path and Path(video_path).exists():
                frames = self._extract_key_frames(video_path)
                frame_count = len(frames)
                if len(frames) > 1:
                    images = [self._stitch_temporal_grid(frames)]
                    temporal_grid = True
                else:
                    images = frames
                if not images and has_image and image_path and Path(image_path).exists():
                    images = [Image.open(image_path).convert("RGB")]
                    frame_count = 1
            elif has_image and image_path and Path(image_path).exists():
                images = [Image.open(image_path).convert("RGB")]
                frame_count = 1

            if not images:
                return None

            prompt = self._build_user_prompt(
                has_video=has_video,
                frame_count=frame_count,
                temporal_grid=temporal_grid,
            )
            system_prompt = self._default_prompt()

            text = chat_with_images(
                images=images,
                prompt=prompt,
                system_prompt=system_prompt,
                max_new_tokens=256,
            )

            parsed = parse_json_response(text)
            if parsed is None:
                raise ValueError("VLM response is not a JSON object")

            normalized = self._normalize_payload(parsed)
            if not normalized["summary"]:
                raise ValueError("VLM response has no summary")
            if not any(
                normalized[key]
                for key in ("scene_tags", "subject_tags", "motion_tags", "search_keywords")
            ):
                raise ValueError("VLM response has no semantic tags")
            normalized["frames_analyzed"] = frame_count
            normalized["temporal_grid"] = temporal_grid
            return normalized

    def _extract_key_frames(self, video_path: str, max_frames: int = 4) -> list:
        """Extract evenly-spaced key frames from a video as PIL Images."""
        from PIL import Image
        import cv2

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return []

        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if total <= 0:
            cap.release()
            return []

        sample_count = min(max_frames, total)
        indices = (
            [0]
            if sample_count == 1
            else [round((total - 1) * i / (sample_count - 1)) for i in range(sample_count)]
        )
        frames = []
        for idx in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ret, frame = cap.read()
            if ret:
                frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                frames.append(Image.fromarray(frame_rgb))

        cap.release()
        return frames

    def _stitch_temporal_grid(self, frames: list) -> Any:
        """Match the phone's fixed 512×512, 2×2 temporal-grid input."""
        from PIL import Image

        if len(frames) == 1:
            return frames[0].resize((512, 512), Image.Resampling.BILINEAR)
        canvas = Image.new("RGB", (512, 512), color=(0, 0, 0))
        for index, frame in enumerate(frames[:4]):
            cell = frame.resize((256, 256), Image.Resampling.BILINEAR)
            canvas.paste(cell, ((index % 2) * 256, (index // 2) * 256))
        return canvas

    @contextlib.contextmanager
    def _media_context(self, asset: LivePhotoAsset) -> Generator[tuple, None, None]:
        """Yield (image_path, video_path, has_video, has_image).

        If the image path is a packed live-photo container, unpack it to a
        TemporaryDirectory; the temp dir is cleaned up on exit.
        """
        with tempfile.TemporaryDirectory(prefix="vlm-unpack-") as tmp_dir:
            tmp = Path(tmp_dir)
            image_path = asset.image_path
            motion_path = asset.motion_path

            if image_path.exists() and is_live_photo_container(image_path):
                unpacked_jpg, unpacked_mp4 = unpack_motion_photo(image_path, out_dir=tmp)
                image_path = unpacked_jpg
                motion_path = unpacked_mp4

            has_video = bool(motion_path and Path(motion_path).exists())
            has_image = bool(image_path and Path(image_path).exists())
            yield (image_path, motion_path, has_video, has_image)

    def _normalize_payload(self, parsed: dict[str, Any]) -> dict[str, Any]:
        """Normalize VLM response keys to the canonical schema."""
        return {
            "summary": str(parsed.get("summary") or parsed.get("content_summary") or ""),
            "theme": str(parsed.get("theme") or ""),
            "scene_tags": self._tag_list(parsed.get("scene_tags")),
            "subject_tags": self._tag_list(parsed.get("subject_tags")),
            "motion_tags": self._tag_list(parsed.get("motion_tags")),
            "search_keywords": self._tag_list(parsed.get("search_keywords")),
        }

    def _build_user_prompt(self, has_video: bool, frame_count: int, temporal_grid: bool) -> str:
        if temporal_grid:
            cells = ["左上", "右上", "左下", "右下"]
            filled = "、".join(cells[:frame_count])
            blank = "、".join(cells[frame_count:])
            layout = (
                f"输入是同一段 Live Photo 短视频的 {frame_count} 个关键帧拼图，"
                f"按时间先后排列在：{filled}"
                + ("，四格均已填满。" if not blank else f"；{blank}为空白，请忽略。")
                + "请对比主体的位置、姿态与肢体变化，判断动作和运动趋势。"
            )
        elif has_video:
            layout = "输入是一段 Live Photo 的单帧画面，请描述实际画面内容与主体。"
        else:
            layout = "输入是一张图片，请描述实际画面内容与主体。"
        return (
            f"{layout}\n"
            "提取一个适合 agent 检索的语义摘要。\n"
            "输出必须是纯 JSON，字段包含：\n"
            "  summary      （1 句话，描述素材核心内容，贴近用户搜索语义）\n"
            "  theme        （1 个核心主题词）\n"
            "  scene_tags   （2-5 个场景标签）\n"
            "  subject_tags （2-5 个主体标签：人物、物体、事件、动作主体）\n"
            "  motion_tags  （1-3 个动作或动态描述标签，如无动态则写 static）\n"
            "  search_keywords（至少 5 个可检索短词，涵盖主题、场景、人物、动作）\n"
            "summary 禁止提及拼图、网格、帧序号、左上右下等排版信息。"
            "不能包含任何解释文字，只输出 JSON。"
        )

    def _default_prompt(self) -> str:
        return (
            "你是一个面向 agent 检索的多媒体语义标注器。"
            "你的任务是通过观看视频/图片内容，生成可检索的语义摘要。"
            "请返回纯 JSON，字段包含 summary, theme, scene_tags, subject_tags, motion_tags, search_keywords。"
            "字段值简洁、稳定，适合用于后续检索和 chunk 构建，不含任何解释文字。"
        )

    def _normalize_tags(self, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for value in values:
            if not value:
                continue
            text = str(value).strip().lower()
            text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", text)
            text = " ".join(text.split())
            if not text:
                continue
            if text not in normalized:
                normalized.append(text)
        return normalized

    def _tag_list(self, value: Any) -> list[str]:
        if isinstance(value, str):
            values = [value]
        elif isinstance(value, list):
            values = value
        else:
            values = []
        return [str(item).strip() for item in values if str(item).strip()]
