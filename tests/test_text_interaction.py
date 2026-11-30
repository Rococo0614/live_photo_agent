from live_photo_agent.web_runtime.mobile_tool_stubs import MobileSdkStubResult
from live_photo_agent.web_runtime.sessions import WebSessionState
from live_photo_agent.web_runtime.text_interaction import (
    ModelToolCall,
    SemanticRouteDecision,
    TextInteractionService,
    TextSessionMedia,
    _extract_json_object,
    _extract_tool_call,
    compatible_stub_tools,
)


class FakePlanner:
    def route(self, query, media, history=None):
        return SemanticRouteDecision(family="STYLE", instruction="黑白滤镜")

    def bind_tool(self, query, route, media, candidates):
        assert "live_photo_filter_effect" in {item.tool_id for item in candidates}
        return ModelToolCall(
            tool_id="live_photo_filter_effect",
            arguments={"effect": "黑白", "asset_ids": ["invented"]},
        )


class FakeConversationPlanner:
    def route(self, query, media, history=None):
        return SemanticRouteDecision(reply="我是Live Photo Agent。")

    def bind_tool(self, query, route, media, candidates):
        raise AssertionError("conversation must not bind a tool")


class LegacyTwoArgumentConversationPlanner:
    def route(self, query, media):
        return SemanticRouteDecision(reply="兼容旧适配器。")

    def bind_tool(self, query, route, media, candidates):
        raise AssertionError("conversation must not bind a tool")


def test_live_photo_text_turn_reaches_null_stub_with_host_ids() -> None:
    session = WebSessionState(
        session_id="web-test",
        library_root="/library",
        source_asset_ids=["real-live-photo"],
        selected_asset_ids=["real-live-photo"],
    )
    result = TextInteractionService(planner=FakePlanner()).execute(
        "给这张Live Photo加黑白滤镜",
        session,
        TextSessionMedia(media_kind="LIVE_PHOTO", asset_count=1),
    )

    assert result.status == "stub_reached"
    assert result.tool_call.tool_id == "live_photo_filter_effect"
    assert result.stub_result == MobileSdkStubResult(
        tool_id="live_photo_filter_effect",
        sdk_backend="vivo_livephotosdk+vivo_videoeditorsdk",
        bound_asset_ids=["real-live-photo"],
        resolved_arguments={"effect": "黑白", "asset_ids": ["real-live-photo"]},
    )
    assert result.stub_result.artifact is None
    assert result.stub_result.publish_eligible is False
    assert "没有生成或发布媒体" in result.message
    assert not result.message.startswith("stub:")


def test_dynamic_catalog_filters_family_media_and_arity() -> None:
    one_live = compatible_stub_tools(
        "STYLE", TextSessionMedia(media_kind="LIVE_PHOTO", asset_count=1)
    )
    ids = {item.tool_id for item in one_live}
    assert "live_photo_filter_effect" in ids
    assert "portrait_beauty" not in ids
    assert "video_dynamic_sticker" not in ids
    assert len(ids) <= 10

    transition = compatible_stub_tools(
        "COMPOSE", TextSessionMedia(media_kind="LIVE_PHOTO", asset_count=2)
    )
    assert {item.tool_id for item in transition} == {"video_transition"}


def test_no_asset_conversation_is_allowed_but_edit_requests_ask_for_assets() -> None:
    empty = WebSessionState(session_id="empty", library_root="/library")
    media = TextSessionMedia(media_kind="NONE", asset_count=0)
    conversation = TextInteractionService(planner=FakeConversationPlanner()).execute(
        "你好，你是谁？", empty, media
    )
    assert conversation.status == "reply"
    assert conversation.route.reply == "我是Live Photo Agent。"

    edit = TextInteractionService(planner=FakePlanner()).execute(
        "给素材加黑白滤镜", empty, media
    )
    assert edit.status == "needs_assets"
    assert edit.tool_call is None
    assert "选择至少一个素材" in edit.message


def test_service_keeps_two_argument_planner_adapter_compatibility() -> None:
    empty = WebSessionState(session_id="empty", library_root="/library")
    result = TextInteractionService(
        planner=LegacyTwoArgumentConversationPlanner()
    ).execute("你好", empty, TextSessionMedia(media_kind="NONE", asset_count=0))
    assert result.route.reply == "兼容旧适配器。"


def test_model_output_parsers_accept_qwen_tool_call_format() -> None:
    route = _extract_json_object('```json\n{"family":"STYLE","instruction":"黑白"}\n```')
    assert route["family"] == "STYLE"
    call = _extract_tool_call(
        '<tool_call>\n{"name":"video_filter","arguments":{"effect":"黑白"}}\n</tool_call>'
    )
    assert call == {"name": "video_filter", "arguments": {"effect": "黑白"}}
