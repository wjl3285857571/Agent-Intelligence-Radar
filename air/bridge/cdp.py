"""CDP 内置桥：接管用户**自己**已经登录的浏览器（默认 ``http://127.0.0.1:9222``）。

只按 WebSocket 调试端口连过去，不读任何 cookie 文件、不复制 profile；登录态由用户
自己的浏览器带着。桥自己开两个标签页（驱动页 + 内容页），跑完只关这两个，不动用户
原本的标签页，也不关浏览器。
"""

import asyncio
import json
import urllib.request

from .errors import BridgeError
from .playwright import CDP_HINT, drive, load_async_api


def probe(cdp_url, *, timeout=1.5):
    """探测调试端口是否可达：可达返回 ``/json/version`` 的 dict，否则 ``None``。

    只用标准库（``urllib``），所以没装 Playwright 也能先判断端口通不通。
    """
    url = str(cdp_url).rstrip("/") + "/json/version"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


async def _run(js, cdp_url):
    async_playwright = load_async_api()
    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.connect_over_cdp(cdp_url, timeout=10000)
        except Exception as exc:
            port = 9222
            try:
                port = int(str(cdp_url).rstrip("/").rsplit(":", 1)[-1])
            except ValueError:
                pass
            raise BridgeError(
                "UPSTREAM_BROKEN", "cdp_connect_failed",
                CDP_HINT.format(url=cdp_url, port=port)) from exc
        context = browser.contexts[0] if browser.contexts else await browser.new_context()
        before = set(context.pages)
        try:
            return await drive(context, js, take_first_page=False)
        finally:
            for page in context.pages:
                if page not in before:
                    try:
                        await page.close()
                    except Exception:  # noqa: BLE001 - 关标签页失败不该盖住真正的错误
                        pass


def run_js(js, *, cdp_url, timeout=300.0):
    """接管用户浏览器跑一段 JS，返回单行 JSON 的 payload（dict）。"""
    try:
        return asyncio.run(asyncio.wait_for(_run(js, cdp_url), timeout))
    except asyncio.TimeoutError as exc:
        raise BridgeError(
            "TIMEOUT", "bridge_timeout",
            f"浏览器桥超过 {timeout:g}s 没结束（页面太慢或脚本卡住了）。") from exc


__all__ = ["probe", "run_js"]
