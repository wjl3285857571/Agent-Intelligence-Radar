"""Playwright 内置桥：一个专属浏览器 profile，登录一次长期复用。

协议与 ``examples/browser_bridge/README.md`` 一致：**stdin 收 JS、stdout 出单行
``__AIR_JSON__{...}``、失败非零退出**。这里提供同步入口 :func:`run_js`，``cli`` 负责
读写标准流。

两条页面分工（为什么不是一条）：

- **驱动页**（about:blank）跑脚本。脚本里的 ``await page.goto(...)`` 会让内容页导航；
  如果脚本自己住在内容页，导航会销毁执行上下文，脚本就永远等不到结果。
- **内容页**是真浏览器页面：``page.goto`` / ``page.evaluate`` / ``page.cdp`` /
  ``page.events`` 全部作用在它身上。页面永远拿不到本地文件系统 —— ``node:fs`` 的
  读取在 :mod:`air.bridge.runtime` 里由桥进程内联成字符串。

Playwright 是**可选依赖**：没装时抛 ``NEED_CONFIG``，文案是能照做的安装命令。
"""

import asyncio
import json
import time
from pathlib import Path

from . import runtime
from .errors import BridgeError

INSTALL_HINT = (
    "浏览器桥未安装 Playwright。在跑 AIR 的那个 Python 环境里执行：\n"
    "    pip install playwright\n"
    "    playwright install chromium\n"
    "（不想下载 Chromium、想直接用本机已装的 Chrome：在 ~/.config/air/config.toml\n"
    "  的 [browser] 段写 channel = \"chrome\"）"
)

CDP_HINT = (
    "连不上调试端口 {url}。要接管自己已登录的浏览器，先让它带调试端口启动：\n"
    "  macOS:   先完全退出 Chrome（⌘Q），再执行\n"
    "           open -na \"Google Chrome\" --args --remote-debugging-port={port}\n"
    "  Linux:   google-chrome --remote-debugging-port={port}\n"
    "  Windows: \"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe\" --remote-debugging-port={port}\n"
    "Chrome 136 起，默认 profile 不允许开调试端口：加 --user-data-dir=/tmp/air-cdp-profile\n"
    "起一个干净 profile（那个目录没有你日常的登录态，得在里面重新登录一次）。"
)

# 只会转发这三个 CDP 方法：够页面自发请求的拦截链路用，不给任意指令执行的口子。
ALLOWED_CDP = {"Network.enable", "Network.disable", "Network.getResponseBody"}
NETWORK_EVENTS = (
    "Network.responseReceived",
    "Network.loadingFinished",
    "Network.requestWillBeSent",
    "Network.loadingFailed",
)


def load_async_api():
    """惰性导入 Playwright；没装就报 NEED_CONFIG（不是 traceback）。"""
    try:
        from playwright.async_api import async_playwright
    except ModuleNotFoundError as exc:  # pragma: no cover - 依赖真实环境
        raise BridgeError("NEED_CONFIG", "playwright_not_installed", INSTALL_HINT) from exc
    return async_playwright


def _read_text(path):
    return Path(path).read_text(encoding="utf-8")


def _launch_error(exc):
    message = str(exc).lower()
    if "executable doesn't exist" in message or "please run the following command" in message:
        return BridgeError("NEED_CONFIG", "playwright_browser_missing", INSTALL_HINT)
    if "processsingleton" in message or "profile" in message and "in use" in message:
        return BridgeError(
            "UPSTREAM_BROKEN", "browser_profile_in_use",
            "AIR 专属浏览器 profile 正被另一个进程占用：关掉上一次留下的浏览器窗口再试。")
    return BridgeError("UPSTREAM_BROKEN", "browser_launch_failed", f"浏览器启动失败：{exc}")


class _Session:
    """一次运行的内容页 / 驱动页 / CDP 会话状态。"""

    def __init__(self, content_page):
        self.content = content_page
        self.messages = []
        self.events = []
        self._cdp = None

    def on_console(self, message):
        self.messages.append(message.text)

    def _listen(self, session):
        for name in NETWORK_EVENTS:
            def handler(params, _name=name):
                self.events.append({"method": _name, "params": params})

            session.on(name, handler)

    async def call(self, request):
        """驱动页里 ``window.__air_bridge({op: ...})`` 的 Python 端。"""
        op = request.get("op") if isinstance(request, dict) else None
        if op == "goto":
            await self.content.goto(
                request["url"], wait_until=request.get("wait_until") or "load",
                timeout=request.get("timeout") or 30000)
            return {"ok": True, "url": self.content.url}
        if op == "wait":
            await asyncio.sleep(max(0.0, float(request.get("ms") or 0)) / 1000.0)
            return {"ok": True}
        if op == "evaluate":
            return await self.content.evaluate(str(request.get("source") or ""))
        if op == "cdp":
            method = str(request.get("method") or "")
            if method not in ALLOWED_CDP:
                raise BridgeError(
                    "INPUT_ERROR", "unsupported_cdp_method",
                    f"桥不允许 CDP 方法 {method!r}；只转发 {sorted(ALLOWED_CDP)}。")
            if self._cdp is None:
                self._cdp = await self.content.context.new_cdp_session(self.content)
                self._listen(self._cdp)
            return await self._cdp.send(method, request.get("params") or {})
        if op == "events":
            return list(self.events)
        raise BridgeError("INPUT_ERROR", "unsupported_bridge_op", f"未知的桥操作：{op!r}")


async def drive(context, js, *, take_first_page=True):
    """在一个浏览器 context 里跑脚本：驱动页跑脚本，内容页干实事。

    ``take_first_page`` 只对**自己新建**的 context 用（persistent profile 的第一个
    页面是自己的 about:blank）。接管用户浏览器时传 ``False``：绝不拿用户的标签页
    当驱动页，也绝不当内容页。
    """
    prepared = runtime.inline_staged_reads(js, _read_text)
    expression = runtime.wrap_script(prepared)
    driver = (context.pages[0] if take_first_page and context.pages
              else await context.new_page())
    content = await context.new_page()
    session = _Session(content)
    await context.expose_function("__air_bridge", session.call)
    driver.on("console", session.on_console)
    content.on("console", session.on_console)
    try:
        value = await driver.evaluate(expression)
    except Exception as exc:
        raise BridgeError(
            "UPSTREAM_BROKEN", "page_error", f"页面脚本执行失败：{exc}") from exc
    # console 事件是异步派发的：脚本最后一行 log 可能在 evaluate 返回后才到。
    await asyncio.sleep(0.1)
    return runtime.result_payload(session.messages, value)


def _launch_args(ignore_https_errors=False):
    args = ["--no-first-run", "--no-default-browser-check"]
    if ignore_https_errors:
        args.append("--ignore-certificate-errors")
    return args


async def _run(js, profile, headless, channel, ignore_https_errors=False):
    async_playwright = load_async_api()
    async with async_playwright() as pw:
        try:
            context = await pw.chromium.launch_persistent_context(
                str(profile), headless=headless, channel=channel or None,
                ignore_https_errors=bool(ignore_https_errors),
                args=_launch_args(ignore_https_errors))
        except Exception as exc:
            raise _launch_error(exc) from exc
        try:
            return await drive(context, js)
        finally:
            await context.close()


def run_js(js, *, profile, headless=True, channel=None, timeout=300.0,
           ignore_https_errors=False):
    """在持久化 profile 里跑一段 JS，返回单行 JSON 的 payload（dict）。"""
    try:
        return asyncio.run(asyncio.wait_for(
            _run(js, profile, headless, channel, ignore_https_errors=ignore_https_errors),
            timeout))
    except asyncio.TimeoutError as exc:
        raise BridgeError(
            "TIMEOUT", "bridge_timeout",
            f"浏览器桥超过 {timeout:g}s 没结束（页面太慢或脚本卡住了）。") from exc


def launch_login(url, *, profile, channel=None, wait_for=None, timeout_s=0.0,
                 ignore_https_errors=False):
    """有头浏览器打开登录页，等用户自己登录；profile 留在磁盘上长期复用。

    ``wait_for(page)`` 是可选的就地判据（返回 True 即认为登录完成），最多等
    ``timeout_s`` 秒；不给就一直停在页面上，等用户自己关窗口。
    """
    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError as exc:  # pragma: no cover - 依赖真实环境
        raise BridgeError("NEED_CONFIG", "playwright_not_installed", INSTALL_HINT) from exc
    with sync_playwright() as pw:
        try:
            context = pw.chromium.launch_persistent_context(
                str(profile), headless=False, channel=channel or None,
                ignore_https_errors=bool(ignore_https_errors),
                args=_launch_args(ignore_https_errors))
        except Exception as exc:
            raise _launch_error(exc) from exc
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            if wait_for is not None and timeout_s > 0:
                deadline = time.monotonic() + timeout_s
                while time.monotonic() < deadline:
                    try:
                        if wait_for(page):
                            break
                    except Exception:  # noqa: BLE001 - 页面还在加载时判据会抛，继续等
                        pass
                    page.wait_for_timeout(2000)
            return page.url
        finally:
            context.close()


__all__ = ["ALLOWED_CDP", "CDP_HINT", "INSTALL_HINT", "drive", "launch_login",
           "load_async_api", "run_js"]
