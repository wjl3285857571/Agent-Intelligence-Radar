"""Facebook 公开页：游客态浏览器读取（不登录、不读 cookie、不解验证码）。

2026-12-04 在本机游客态实测：

* 公开主页 ``https://www.facebook.com/facebook/`` → ``role=main`` 里能看到
  主页信息与最新帖子正文；
* 公开目录 ``https://www.facebook.com/public/<关键词>`` → 返回公开用户/主页列表；
* 单条帖子链接（``/xxx/posts/<id>``）对游客报「内容暂时无法显示」——
  这种情况判 ``NEED_CREDENTIAL``，不伪装成空结果。

浏览器登录态由持有会话的桥自己带上，AIR 只读桥输出的布尔标志与正文。
"""

import urllib.parse

from ..bridge import run_bridge
from ..common import PlatformError
from ..errors import ErrorClass
from .browser import _command

CHANNEL_PAGE = "facebook_page_browser"
CHANNEL_SEARCH = "facebook_search_browser"
PUBLIC_DIRECTORY = "https://www.facebook.com/public/{query}"
_HOSTS = {"facebook.com", "www.facebook.com", "web.facebook.com", "m.facebook.com"}


class FacebookError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def kind_for_facebook(value):
    """任何 facebook.com 页面 URL → ``"page"``；其它返回 ``None``。"""
    try:
        parsed = urllib.parse.urlparse((value or "").strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in _HOSTS:
        return None
    return "page"


def search_url(query):
    return PUBLIC_DIRECTORY.format(query=urllib.parse.quote(str(query), safe=""))


def _run(url, params, channel):
    """跑一次桥，返回 payload；失败按 AIR 错误类抛 ``FacebookError``。"""
    from ..discover.x_timeline import _limiter

    command = _command(params)
    limiter = _limiter(channel, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 60)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: FacebookError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise FacebookError(str(payload.get("reason") or "browser_driver_error"), category)
    if result.login_required:
        raise FacebookError(
            "Facebook 游客态读不到这条内容（登录墙）。登录入口：air login facebook",
            ErrorClass.NEED_CREDENTIAL)
    if payload.get("blocked"):
        raise FacebookError("Facebook 风控页（challenge）", ErrorClass.PLATFORM_BLOCKED)
    if not result.complete or result.truncated:
        raise FacebookError("Facebook 页面不完整（truncated）", ErrorClass.UPSTREAM_BROKEN)
    return payload


def fetch_facebook_page(url, params=None):
    """读一个公开主页的正文，返回 ``{"kind": "page", "text": ...}``。"""
    params = dict(params or {})
    if kind_for_facebook(url) != "page":
        raise FacebookError(f"not a Facebook URL: {url}", ErrorClass.INPUT_ERROR)
    payload = _run(url, params, CHANNEL_PAGE)
    text = str(payload.get("text") or "").strip()
    if not text:
        raise FacebookError("Facebook 页面没有可读正文", ErrorClass.EMPTY_RESULT)
    return {
        "kind": "page",
        "url": url,
        "final_url": payload.get("final_url") or url,
        "title": str(payload.get("title") or "").strip(),
        "text": text,
        "text_source": "dom",
        "complete": True,
    }
