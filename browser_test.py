"""Run python browser_test.py with Playwright installed. Uses a disposable database."""
from pathlib import Path
import os
import socket
import tempfile
from threading import Thread
import time

from playwright.sync_api import expect, sync_playwright
import uvicorn

from app import create_app


def smoke(page):
    page.get_by_role("button", name="ORD-1043").click()
    expect(page.locator("#detail")).to_contain_text("Value mismatch")
    expect(page.get_by_text("Approve and retry")).to_have_count(0)
    page.get_by_role("button", name="ORD-1042").click()
    page.get_by_label("Simulate a lost response").check()
    page.get_by_text("Approve and retry").click()
    expect(page.locator("#detail")).to_contain_text("Receipt unknown")
    page.get_by_text("Approve and retry").click()
    expect(page.locator("#detail")).to_contain_text("Already applied")
    page.reload()
    page.get_by_label("Filter status").select_option("Delivered")
    expect(page.locator(".case")).to_have_count(1)
    page.get_by_label("Find order ID").fill("999")
    expect(page.locator("#detail")).to_contain_text("No matching orders")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock, sync_playwright() as p:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(create_app(Path(tmp)), log_level="error"))
        worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        try:
            for width in [1260, 390]:
                page = browser.new_page(viewport={"width": width, "height": 880})
                page.goto(f"http://127.0.0.1:{sock.getsockname()[1]}")
                expect(page.locator(".case")).to_have_count(8)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if width == 1260:
                    page.screenshot(path="preview.png", full_page=True)
                else:
                    page.get_by_label("Find order ID").fill("1048")
                    expect(page.locator(".case")).to_have_count(1)
                    expect(page.locator("#detail")).to_contain_text("ORD-1048")
                if width == 1260:
                    smoke(page)
                page.close()
            print("Desktop recovery and mobile lookup passed.")
        finally:
            browser.close()
            server.should_exit = True
            worker.join(5)
