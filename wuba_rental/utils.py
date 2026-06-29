from __future__ import annotations

import re
import time
import random
from typing import Any

from playwright.sync_api import Error as PlaywrightError


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def safe_screenshot(page, path, *, full_page: bool = False) -> None:
    try:
        page.screenshot(path=str(path), full_page=full_page, timeout=10000)
    except PlaywrightError as exc:
        print(f"[warn] 截图失败但继续执行: {path} | {exc}")


def random_wait(page, min_ms: int, max_ms: int, reason: str = "") -> int:
    wait_ms = random.randint(min_ms, max_ms)
    if reason:
        print(f"[info] 随机等待 {wait_ms / 1000:.1f}s: {reason}")
    page.wait_for_timeout(wait_ms)
    return wait_ms


def needs_manual_intervention(page_text: str, page_url: str) -> bool:
    markers = (
        "验证码",
        "访问过于频繁",
        "安全验证",
        "会员登录",
        "普通方式登录",
        "手机验证登录",
        "登录|注册",
    )
    if any(marker in page_text for marker in markers):
        return True
    return "passport.58.com" in page_url


def wait_for_manual_resume(page, artifacts_dir, attempt: int, reason: str, wait_ms: int) -> str:
    print(
        f"[info] 页面需要人工处理，attempt={attempt}，原因: {reason}。"
        f" 请在打开的浏览器中完成登录/验证，完成后不要关闭窗口；"
        f"脚本最多等待 {wait_ms // 1000} 秒。"
    )
    deadline = time.monotonic() + wait_ms / 1000
    last_text = ""
    last_url = ""
    while time.monotonic() < deadline:
        try:
            if page.is_closed():
                print("[warn] 浏览器页面已关闭，结束本次人工等待。")
                return last_text
            page.wait_for_timeout(3000)
            last_url = page.url
            last_text = page.locator("body").inner_text(timeout=5000)
            safe_screenshot(page, artifacts_dir / f"58_manual_wait_{attempt}.png")
            if not needs_manual_intervention(last_text, last_url):
                print(f"[info] 人工处理已完成，当前页面: {last_url}")
                return last_text
        except PlaywrightError as exc:
            print(f"[warn] 人工等待过程中页面状态变化: {exc}")
            return last_text
    print(f"[warn] 人工处理等待超时，最后页面: {last_url or '<unknown>'}")
    return last_text
