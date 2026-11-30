from PIL import Image

from live_photo_agent.foundation.vlm_semantics import VLMSemanticAnalyzer


def test_temporal_grid_matches_phone_cell_order_and_size() -> None:
    analyzer = VLMSemanticAnalyzer()
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)]
    frames = [Image.new("RGB", (32, 18), color=color) for color in colors]
    grid = analyzer._stitch_temporal_grid(frames)
    assert grid.size == (512, 512)
    assert grid.getpixel((128, 128)) == colors[0]
    assert grid.getpixel((384, 128)) == colors[1]
    assert grid.getpixel((128, 384)) == colors[2]
    assert grid.getpixel((384, 384)) == colors[3]


def test_vlm_prompt_describes_pixels_not_filename() -> None:
    prompt = VLMSemanticAnalyzer()._build_user_prompt(
        has_video=True,
        frame_count=4,
        temporal_grid=True,
    )
    assert "文件名" not in prompt
    assert "四格均已填满" in prompt
    assert "禁止提及拼图" in prompt
