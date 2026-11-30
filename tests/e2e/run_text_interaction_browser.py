#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.request

from playwright.sync_api import sync_playwright


def wait_for_server(url: str, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(f"{url}/health", timeout=0.5).read()
            return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("web server did not become ready")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("/mnt/ssd/lpa-web-v2-state/browser-e2e"),
    )
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{args.port}"
    env = os.environ.copy()
    env["LPA_WEB_PORT"] = str(args.port)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    server_log = (args.output_dir / "server.log").open("w", encoding="utf-8")
    server = subprocess.Popen(
        ["scripts/run_web_cuda.sh", "--log-level", "warning"],
        env=env,
        stdout=server_log,
        stderr=subprocess.STDOUT,
        text=True,
    )
    errors: list[str] = []
    try:
        wait_for_server(url)
        bootstrap = json.load(urllib.request.urlopen(f"{url}/api/ui/bootstrap"))
        dinosaur = next(
            asset for asset in bootstrap["assets"] if asset["asset_id"] == "dinosaur_climb"
        )
        expected_summary = dinosaur["preprocess_summary"]["semantic_signals"]["summary"]
        assert expected_summary
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path="/usr/bin/google-chrome",
                headless=True,
                args=["--no-sandbox", "--disable-gpu"],
            )
            page = browser.new_page(viewport={"width": 1440, "height": 1100})
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url, wait_until="networkidle")
            page.click("#viewChatBtn")
            page.wait_for_function(
                "document.querySelector('#chatRuntimeStatus').textContent.includes('新 Router 已连接')"
            )
            assert "BGE 可用" in page.locator("#chatRuntimeStatus").inner_text()
            assert "协议 v3" in page.locator("#chatRuntimeStatus").inner_text()
            assert "State production_web_sessions.json" in page.locator("#chatRuntimeStatus").inner_text()
            assert "Qwen3-VL 预标注 3/3" in page.locator("#chatAssetSummary").inner_text()
            assert "四帧时序网格 3/3" in page.locator("#chatAssetSummary").inner_text()
            picker_text = page.locator("#chatAssetPicker").inner_text()
            assert expected_summary in picker_text
            page.fill("#chatInput", "你好，你是谁？")
            page.click("#chatSendBtn")
            page.wait_for_function(
                "document.querySelector('#chatMessages').textContent.includes('语义族: 无')",
                timeout=120_000,
            )
            page.fill("#chatInput", "给雨中攀爬金属结构的恐龙素材加黑白滤镜")
            page.click("#chatSendBtn")
            page.wait_for_function(
                "document.querySelector('#chatMessages').textContent.includes('已到达手机工具 live_photo_filter_effect')",
                timeout=120_000,
            )
            text = page.locator("#chatMessages").inner_text()
            assert "BGE 检索: dinosaur_climb" in text
            assert "artifact: null" in text
            assert "implemented: false" in text
            assert "publishEligible: false" in text
            assert "网页端没有执行手机 SDK" in text
            session_id = page.evaluate("state.sessionId")
            page.screenshot(path=args.output_dir / "text-interaction-pass.png", full_page=True)

            page.reload(wait_until="networkidle")
            page.click("#viewChatBtn")
            page.wait_for_function(
                "(expected) => state.sessionId === expected",
                arg=session_id,
                timeout=30_000,
            )
            restored_text = page.locator("#chatMessages").inner_text()
            assert "给雨中攀爬金属结构的恐龙素材加黑白滤镜" in restored_text
            assert "网页端没有执行手机 SDK" in restored_text
            browser.close()

        session = json.load(urllib.request.urlopen(f"{url}/api/v2/sessions/{session_id}"))
        event = session["tool_events"][-1]
        assert event["kind"] == "text_interaction_turn"
        assert event["retrieval"]["matches"][0]["asset_id"] == "dinosaur_climb"
        assert event["tool_call"]["tool_id"] == "live_photo_filter_effect"
        assert event["stub_result"]["artifact"] is None
        assert event["stub_result"]["publish_eligible"] is False
        assert len(session["messages"]) == 4
        assert session["revision"] == 2
        assert session["messages"][0]["role"] == "user"
        assert session["messages"][1]["role"] == "assistant"
        assert session["source_asset_ids"] == ["dinosaur_climb"]
        assert session["messages"][-1]["text"].startswith("已检索并选择 1 个匹配素材")
        assert not session["messages"][-1]["text"].startswith("stub:")
        report = {
            "status": "pass",
            "no_asset_conversation": True,
            "semantic_summary_visible": True,
            "pretag_status_visible": True,
            "no_asset_bge_retrieval": True,
            "atomic_turn_revision": True,
            "session_restore": True,
            "session_id": session_id,
            "tool_id": event["tool_call"]["tool_id"],
            "artifact": None,
            "message_count": len(session["messages"]),
            "retrieved_asset_ids": session["source_asset_ids"],
            "page_errors": errors,
        }
        (args.output_dir / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(report, ensure_ascii=False))
        if errors:
            raise RuntimeError(f"browser page errors: {errors}")
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        server_log.close()


if __name__ == "__main__":
    main()
