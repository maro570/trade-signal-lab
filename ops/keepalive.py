"""One browser visit to the demo app, so the free host does not put it to sleep.

The host sleeps an app after 30 minutes without a browser visit, and a plain HTTP
request is not a visit. This opens the app in a real Chromium, presses the host's
wake button when the app is already asleep, and exits once the app answers. It never
signs in, never sends anything to the backend, and changes nothing.
"""
from __future__ import annotations

import sys
import time

from playwright.sync_api import sync_playwright

URL = "https://bakar.prod.page/"
WAKE_TEXTS = ("wake it up", "wake up")


def _wake_button(page):
    """The wake control, wherever the host renders it."""
    for frame in page.frames:
        for text in WAKE_TEXTS:
            locator = frame.locator(f"button:has-text('{text}'), a:has-text('{text}')")
            try:
                if locator.count():
                    return locator.first
            except Exception:
                continue
    return None


def visit() -> int:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(user_agent=(
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"))
        try:
            for attempt in range(10):
                page.goto(URL, wait_until="load", timeout=60_000)
                time.sleep(3)
                body = (page.content() or "").lower()
                if "is asleep" not in body:
                    print(f"awake on attempt {attempt}: {page.url}")
                    return 0
                button = _wake_button(page)
                if button is None:
                    print(f"attempt {attempt}: asleep page, no wake control found "
                          f"({len(page.frames)} frames); reloading", file=sys.stderr)
                    time.sleep(5)
                    continue
                button.click()
                print(f"attempt {attempt}: pressed the wake control")
                time.sleep(8)
            print("still asleep after 10 attempts", file=sys.stderr)
            return 1
        finally:
            browser.close()


if __name__ == "__main__":
    raise SystemExit(visit())
