"""Instagram 公开页：游客态浏览器读取（不登录、不读 cookie、不解验证码）。

2026-12-04 在本机游客态实测：

* 公开帖子页 ``https://www.instagram.com/<用户>/p/<code>/`` → ``role=main`` 里
  有作者、正文与评论，``og:description`` 带点赞/评论数；
* 公开主页 ``https://www.instagram.com/<用户名>/`` → 简介、粉丝数、近期帖子可读；
* 搜索没有公开入口：``/explore/tags/<tag>/`` 直接 ERR_HTTP_RESPONSE_CODE_FAILURE，
  ``/web/search/topsearch/`` 与 ``/api/v1/web/search/topsearch/`` 都返回 404。
  所以本渠道只注册读取通道，搜索在 ``docs/channel-status.md`` 里记 upstream_broken。

浏览器登录态由持有会话的桥自己带上，AIR 只读桥输出的布尔标志与正文。
"""

import urllib.parse

from ..bridge import run_bridge
from ..common import PlatformError
from ..errors import ErrorClass
from .browser import _command

CHANNEL_PAGE = "instagram_page_browser"
_HOSTS = {"instagram.com", "www.instagram.com"}
# /p/<code>/、/reel/<code>/、/<用户名>/p/<code>/ 都算帖子页。
_POST_PATH = __import__("re").compile(r"^/(?:[^/]+/)?(?:p|reel|tv)/[^/]+")


class InstagramError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def kind_for_instagram(value):
    """``/p/``、``/reel/``、``/tv/`` → ``"post"``；其它 instagram.com 页面 → ``"profile"``。"""
    try:
        parsed = urllib.parse.urlparse((value or "").strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in _HOSTS:
        return None
    path = parsed.path or "/"
    if _POST_PATH.match(path):
        return "post"
    if path.strip("/"):
        return "profile"
    return None


def _run(url, params):
    from ..discover.x_timeline import _limiter

    command = _command(params)
    limiter = _limiter(CHANNEL_PAGE, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 60)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: InstagramError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise InstagramError(str(payload.get("reason") or "browser_driver_error"), category)
    if result.login_required:
        raise InstagramError(
            "Instagram 游客态读不到这条内容（登录墙）。登录入口：air login instagram",
            ErrorClass.NEED_CREDENTIAL)
    if payload.get("unavailable"):
        raise InstagramError(
            "Instagram 帖子不可访问（已删除 / 非公开 / 需要登录），不是空正文",
            ErrorClass.EMPTY_RESULT)
    if payload.get("blocked"):
        raise InstagramError("Instagram 风控页（challenge）", ErrorClass.PLATFORM_BLOCKED)
    if not result.complete or result.truncated:
        raise InstagramError("Instagram 页面不完整（truncated）", ErrorClass.UPSTREAM_BROKEN)
    return payload


def fetch_instagram_page(url, params=None):
    """读一条公开帖子 / 一个公开主页，返回 ``{"kind": "post"|"profile", "text": ...}``。"""
    params = dict(params or {})
    kind = kind_for_instagram(url)
    if kind is None:
        raise InstagramError(f"not an Instagram post/profile URL: {url}", ErrorClass.INPUT_ERROR)
    payload = _run(url, params)
    text = str(payload.get("text") or "").strip()
    if not text:
        raise InstagramError("Instagram 页面没有可读正文", ErrorClass.EMPTY_RESULT)
    return {
        "kind": payload.get("kind") or kind,
        "url": url,
        "final_url": payload.get("final_url") or url,
        "title": str(payload.get("title") or "").strip(),
        "description": str(payload.get("description") or "").strip(),
        "text": text,
        "text_source": "dom",
        "complete": True,
    }
