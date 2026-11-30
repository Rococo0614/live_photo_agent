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
            page.locator('[data-chat-asset-id="dinosaur_climb"]').click()
            page.fill("#chatInput", "给这张 Live Photo 加黑白滤镜")
            page.click("#chatSendBtn")
            page.wait_for_function(
                "document.querySelector('#chatMessages').textContent.includes('已到达手机 SDK 占位工具：live_photo_filter_effect')",
                timeout=120_000,
            )
            text = page.locator("#chatMessages").inner_text()
            assert "artifact：null" in text
            assert "implemented：false" in text
            assert "publishEligible：false" in text
            session_id = page.evaluate("state.sessionId")
            page.screenshot(path=args.output_dir / "text-interaction-pass.png", full_page=True)
            browser.close()

        session = json.load(urllib.request.urlopen(f"{url}/api/v2/sessions/{session_id}"))
        event = session["tool_events"][-1]
        assert event["kind"] == "text_interaction_turn"
        assert event["tool_call"]["tool_id"] == "live_photo_filter_effect"
        assert event["stub_result"]["artifact"] is None
        assert event["stub_result"]["publish_eligible"] is False
        report = {
            "status": "pass",
            "session_id": session_id,
            "tool_id": event["tool_call"]["tool_id"],
            "artifact": None,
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
