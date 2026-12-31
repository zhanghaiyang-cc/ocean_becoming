"""Optional local Chrome smoke test, using an isolated data directory."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import sync_playwright

from ocean.store import Store


@pytest.mark.skipif(os.environ.get("OCEAN_BROWSER_TEST") != "1", reason="requires local Chrome")
def test_observer(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    # The isolated browser starts with a committed, unsolicited message.
    db = Store(tmp_path / "state.db")
    with db.db:
        db.run(
            "insert into outbox values('test-mail','human_001',null,'你好，Creator',?,1)",
            ("2025-01-01T00:00:00+00:00",),
        )
    db.db.close()
    proc = subprocess.Popen(
        [sys.executable, "main.py"],
        env=dict(
            os.environ,
            OCEAN_DATA=str(tmp_path),
            OCEAN_PORT=str(port),
            DASHSCOPE_API_KEY="test-only",
        ),
    )
    try:
        with httpx.Client(trust_env=False) as client:
            for _ in range(100):
                try:
                    if client.get(url).status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("Web server failed to start")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(8000)
            page.goto(url)
            page.fill("#auth input", Path(tmp_path, "admin.token").read_text())
            page.click("#auth button")
            page.click("button[data-tab=settings]")
            page.click("input[value=openai]")
            page.fill("[name=base_url]", "http://127.0.0.1:12345/v1")
            page.fill("[name=name]", "test-adapter")
            page.fill("[name=api_key]", "test-only")
            page.fill("[name=input_per_million]", "0")
            page.fill("[name=output_per_million]", "0")
            page.click("#settings-save")
            page.wait_for_selector("#cfg-summary :text('test-adapter')")
            page.reload()
            page.wait_for_selector("#cfg-summary :text('test-adapter')")
            assert not page.input_value("[name=api_key]")
            page.click("input[value=demo]")
            page.check("[name=forget]")
            page.click("#settings-save")
            page.wait_for_selector("#cfg-summary :text('离线演示')")
            page.click("button[data-section=search]")
            page.click("input[value=bailian]")
            assert page.locator("[name=url]").input_value().endswith("/EnhancedSearch/mcp")
            assert not page.is_editable("[name=url]")
            assert not page.is_visible("[name=api_key]")
            page.fill("[name=per_request]", "0.005")
            page.click("#settings-save")
            page.wait_for_selector("#cfg-summary :text('百炼增强搜索')")
            page.click("input[value=generic]")
            assert page.is_editable("[name=url]") and not page.input_value("[name=url]")
            assert page.is_visible("[name=api_key]") and not page.input_value("[name=api_key]")
            page.click("#reset-section")
            page.click("input[value=disabled]")
            page.click("#settings-save")
            page.wait_for_selector("#cfg-summary :text('关闭')")
            page.click("button[data-section=limits]")
            page.fill("[name=daily_usd]", "1.5")
            page.click("#settings-save")
            page.wait_for_selector("#cfg-summary :text('$1.5 / 天')")
            page.wait_for_selector("#mail-badge")
            page.click("button[data-tab=messages]")
            page.wait_for_selector("#thread .mail-label:text('主动发信')")
            page.wait_for_selector("#mail-badge", state="hidden")
            assert "你好，Creator" in page.inner_text("#thread")
            page.fill("textarea", "浏览器测试")
            page.click("#send button")
            page.wait_for_selector("#thread .entry:has-text('浏览器测试')")
            page.click("button[data-tab=run]")
            page.click("button[data-action=start]")
            page.wait_for_selector("#feed .event")
            page.click("button[data-action=pause]")
            page.wait_for_selector("button[data-action=resume]")
            page.click("button[data-tab=control]")
            page.select_option("select[name=mode]", "full")
            page.wait_for_selector('select[name=target] option[value="2"]', state="attached")
            page.select_option("select[name=target]", "1")
            page.fill("textarea", "恢复预览")
            page.click("#restore button.primary")
            page.click("#confirm")
            page.wait_for_selector("dialog[open]", state="hidden")
            page.click("button[data-tab=identity]")
            page.wait_for_selector("#timeline button")
            assert "V2" in page.inner_text("#timeline")
            page.click("button[data-action=stop]")
            page.set_viewport_size({"width": 390, "height": 844})
            page.click("button[data-tab=run]")
            page.wait_for_selector("#numbers")
            assert page.evaluate("document.body.scrollWidth") <= 390
            assert not errors
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
