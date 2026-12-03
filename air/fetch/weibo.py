"""Weibo status (detail) fetch: full long-form text the list JSON truncates.

The configured session bridge opens the *guest* m.weibo.cn detail page (no
account login, no cookie access, no signing, no UA change) and reads back the
two responses the page itself requests with CDP network interception:
``/statuses/show?id=<id>`` and, for long posts, ``/statuses/extend?id=<id>``.
The latter carries ``data.longTextContent`` — the full body that the search
list JSON only ships as ``isLongText`` + "…全文". Nothing is modified or
re-issued, and only the rendered ``.weibo-text`` DOM is used when interception
captures neither response.

``fetch_weibo_http`` is the last-resort channel: a plain HTTP read of the same
status page, which usually yields only the server-rendered shell. It exists so
a missing browser bridge degrades instead of losing the fetch entirely.

Error mapping matches the other guest channels: a login wall is
``NEED_CREDENTIAL``, a risk-control page ``PLATFORM_BLOCKED``, a detail page
whose responses never arrived ``UPSTREAM_BROKEN``, an empty post
``EMPTY_RESULT``.
"""

import re
import urllib.request
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..common import PlatformError, htmltext, normalize_datetime, note_http_request, url_kind
from ..errors import ErrorClass
from .browser import _command

WEIBO_DETAIL_CHANNEL = "weibo_detail"
WEIBO_HTTP_CHANNEL = "weibo_http"
USER_AGENT = "Mozilla/5.0 AIR/1.0"
_HOSTS = {"m.weibo.cn"}
_DETAIL_PATH = re.compile(r"^/(?:status|detail)/(\d+)")


class WeiboError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def kind_for_input(value):
    """Return "status" for m.weibo.cn status/detail URLs, else None.

    Only the mobile guest host is accepted: the desktop ``weibo.com`` status
    pages sit behind the SSO login wall (probed 2026-11-30), so an AIR guest
    channel cannot read them and pretending otherwise would just fail later.
    """
    return url_kind(value, _HOSTS, _kind_for_path)


def _kind_for_path(path):
    return "status" if _DETAIL_PATH.match(path) else None


def _bridge_fetch(url, params):
    from ..discover.x_timeline import _limiter

    command = _command(params)
    limiter = _limiter(WEIBO_DETAIL_CHANNEL, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 60)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: WeiboError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise WeiboError(str(payload.get("reason") or "browser_driver_error"), category)
    if result.login_required:
        raise WeiboError("login_wall", ErrorClass.NEED_CREDENTIAL)
    if payload.get("blocked"):
        raise WeiboError("risk_control_page", ErrorClass.PLATFORM_BLOCKED)
    if not result.complete or result.truncated:
        raise WeiboError("truncated_text")
    return payload


def fetch_weibo_detail(value, params=None):
    """Fetch one weibo status page (guest mode) and return its full text.

    Returns ``{"kind": "status", "url", "final_url", "id", "title", "author",
    "text", "complete", "text_source", "published_at", "captured",
    "fetched_at"}``. ``text_source`` says whether the body came from the detail
    page's own show/extend responses (``detail_response``) or the rendered DOM
    fallback (``dom``); ``published_at`` is UTC ISO. Requires
    ``AIR_BROWSER_CMD`` to point at ``weibo_detail.sh``.
    """
    params = dict(params or {})
    if kind_for_input(value) != "status":
        raise ValueError(f"not a weibo status URL: {value}")
    payload = _bridge_fetch(value, params)
    text = str(payload.get("text") or "").strip()
    if not text:
        raise WeiboError("detail_page_has_no_text", ErrorClass.EMPTY_RESULT)
    title = str(payload.get("title") or "").strip() or text.splitlines()[0][:200]
    return {
        "kind": "status",
        "url": value,
        "final_url": payload.get("url") or value,
        "id": str(payload.get("id") or ""),
        "title": title,
        "author": str(payload.get("author") or ""),
        "text": text,
        "complete": True,
        # 正文来源如实标注：detail_response = 详情页自己请求的 show/extend 响应，
        # dom = 渲染后的 .weibo-text 兜底。两者都是详情页全文，来源不同而已。
        "text_source": str(payload.get("text_source") or "dom"),
        "published_at": normalize_datetime(payload.get("published_at"), "auto"),
        "captured": payload.get("captured"),
        "channel": WEIBO_DETAIL_CHANNEL,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def fetch_weibo_http(value, params=None):
    """Last-resort channel: plain HTTP read of the status page.

    The mobile page is a JS app, so this usually returns the shell only; it is
    registered *after* ``weibo_detail`` and exists so a machine without the
    browser bridge still degrades to whatever server-rendered text exists.

    As a guest the server normally answers with Sina's visitor-wall page
    (``Sina Visitor System``, or the ``visitor/visitor`` skeleton). Returning
    that shell as ``text`` would dress a login wall up as post content, so it
    is reported as ``NEED_CREDENTIAL`` instead.
    """
    params = dict(params or {})
    if kind_for_input(value) != "status":
        raise ValueError(f"not a weibo status URL: {value}")
    request = urllib.request.Request(value, headers={"User-Agent": USER_AGENT})
    try:
        note_http_request(request.full_url)
        with urllib.request.urlopen(request, timeout=params.get("timeout_s", 30)) as response:
            final_url = response.geturl()
            page = response.read().decode("utf-8", errors="replace")
    except Exception as exc:
        raise WeiboError(f"weibo request failed: {exc}") from exc
    if "Sina Visitor System" in page or "visitor/visitor" in page or "/visitor/" in final_url:
        raise WeiboError("login_wall: guest HTTP read hit the Sina visitor system "
                         "(use the browser channel weibo_detail)",
                         ErrorClass.NEED_CREDENTIAL)
    text = htmltext(page).strip()
    if not text:
        raise WeiboError("no_content", ErrorClass.EMPTY_RESULT)
    return {
        "kind": "status",
        "url": value,
        "final_url": value,
        "id": "",
        "title": text.splitlines()[0][:200],
        "author": "",
        "text": text,
        "complete": True,
        "text_source": "http_fallback",
        "published_at": None,
        "captured": None,
        "channel": WEIBO_HTTP_CHANNEL,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
