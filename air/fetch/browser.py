"""Credential-free subprocess bridge for browser-backed page fetching."""

import os
import shlex
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..common import PlatformError
from ..errors import ErrorClass


@dataclass
class BrowserFetchResult:
    url: str
    final_url: str
    text: str
    complete: bool
    channel: str = "x_browser"
    fetched_at: str = ""
    meta: dict = field(default_factory=dict)


class BrowserFetchError(PlatformError):
    """An error reported by or detected around the configured bridge."""

    def __init__(self, error_class, reason):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        self.reason = reason
        super().__init__(reason)


_LOGIN_MARKERS = (
    "sign in to",
    "log in to",
    "login to",
    "sign up or log in",
    "please log in",
    "请登录",
)


def _command(params):
    """解析桥命令；没配置就抛 ``NEED_CONFIG``（不是「上游坏了」）。

    缺的是环境变量，不是登录态、也不是 driver 崩了——错误类必须让调用方一眼
    看出「该去设哪个变量」。配了桥但可执行文件不存在仍走 ``run_bridge`` 的
    ``OSError`` → ``UPSTREAM_BROKEN``，两者不混。
    """
    env_name = params.get("command_env") or "AIR_BROWSER_CMD"
    configured = params.get("command")
    if configured is None:
        configured = os.environ.get(env_name)
    if isinstance(configured, str):
        configured = shlex.split(configured)
    if not isinstance(configured, (list, tuple)) or not configured or not all(
        isinstance(item, str) and item for item in configured
    ):
        raise BrowserFetchError(
            ErrorClass.NEED_CONFIG,
            f"未配置浏览器桥：请设置 {env_name}"
            "（示例：bash /path/to/examples/browser_bridge/<通道>.sh，"
            "脚本清单见 examples/browser_bridge/README.md）"
            "；或者用 AIR_BRIDGE_CMD / AIR_BRIDGE_BIN",
        )
    return list(configured)


def _error_from_payload(payload):
    error_class = payload.get("error_class")
    if error_class:
        try:
            error_class = ErrorClass(error_class)
        except ValueError:
            error_class = ErrorClass.UPSTREAM_BROKEN
        raise BrowserFetchError(error_class, payload.get("reason") or payload.get("error") or "browser_driver_error")


def browser_fetch(url: str, params: dict, *, timeout: float = 60.0) -> BrowserFetchResult:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise BrowserFetchError(ErrorClass.INPUT_ERROR, "invalid_url")
    if timeout <= 0:
        raise BrowserFetchError(ErrorClass.INPUT_ERROR, "timeout_must_be_positive")
    command = _command(params)
    result = run_bridge(
        command, url, timeout=timeout, timeout_reason="browser_fetch_timeout",
        error=lambda error_class, reason: BrowserFetchError(error_class, reason),
    )
    if result.returncode:
        _error_from_payload(result.payload)
        raise BrowserFetchError(ErrorClass.UPSTREAM_BROKEN, "browser_driver_error")
    payload = result.payload
    text = payload.get("text", "")
    if not isinstance(text, str):
        raise BrowserFetchError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_text")
    if result.login_required or any(marker in text.lower() for marker in _LOGIN_MARKERS):
        raise BrowserFetchError(ErrorClass.NEED_CREDENTIAL, "login_required")
    if payload.get("blocked"):
        # 风控判定先于截断判定（E3）：被拦页面往往也「看起来完整」，
        # 判成 truncated 会让上层把被封当成上游抖动。
        raise BrowserFetchError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    if result.truncated or not result.complete:
        raise BrowserFetchError(ErrorClass.UPSTREAM_BROKEN, "truncated_text")
    if not text.strip():
        raise BrowserFetchError(ErrorClass.EMPTY_RESULT, "empty_text")
    return BrowserFetchResult(
        url=url,
        final_url=payload.get("final_url") or url,
        text=text,
        complete=True,
        fetched_at=datetime.now(timezone.utc).isoformat(),
        meta={"driver": command[0], "text_len": len(text), "elapsed_ms": result.elapsed_ms},
    )