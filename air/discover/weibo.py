"""Weibo keyword discovery through the guest Ego Lite session channel.

The configured session bridge opens the m.weibo.cn search page in the browser
as a guest (no account login), and scrolls to let the page paginate itself.
Only same-origin JSON responses the page already requested
(``m.weibo.cn/api/container/getIndex``) are captured via CDP network
interception; no request is modified or re-issued, no cookies are read, and no
login is performed. If interception captures the search JSON but parses no
card, the bridge falls back to the rendered DOM (``.weibo-text`` cards). A
login/visitor wall maps to ``NEED_CREDENTIAL``, a risk-control page to
``PLATFORM_BLOCKED``; rate limiting and the error-class taxonomy are shared
with ``air.discover.site_search``.
"""

from ..common import clamp_int

WEIBO_GUEST_CHANNEL = "weibo_guest"
_MAX_PAGES_CAP = 3

# 微博列表 JSON 的互动量字段名（原样沿用上游 mblog 字段名）。桥脚本把
# 这些计数随行带出，这里映射进 Candidate.metrics，为将来按热度排序备数据。
#
# 刻意用上游原名而不归一成 comments/likes 之类的通用键：pipeline 的
# _interaction 今天读的通用键（view_count/play/likes/comments/favorites）
# 会直接参与混合池的互动量排序，用上游原名可以做到「只备数据、不改今天
# 的排序口径」——将来接热度排序时在 _interaction 里显式加键即可。
WEIBO_METRIC_KEYS = ("reposts_count", "comments_count", "attitudes_count")


def weibo_metrics(row):
    """Map the interaction counts the weibo bridge captured onto a row.

    只收数值型的计数；上游没给的字段不补 0（缺就是缺），全缺时返回 None。
    """
    values = {}
    for key in WEIBO_METRIC_KEYS:
        value = row.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        values[key] = value
    return values or None


def _max_pages(params):
    """Clamp the channel's max_pages into the bridge's supported 1..3 range."""
    return clamp_int(params.get("max_pages", 2), 2, 1, _MAX_PAGES_CAP)


def _search_url(query):
    """Guest search URL: m.weibo.cn containerid search (type=1 综合搜索).

    The containerid value itself embeds ``type=1&q=<query>`` (its separators
    and the encoded query are escaped exactly once, matching the URL the
    m.weibo.cn page itself requests).
    """
    import urllib.parse

    containerid = urllib.parse.quote(
        "100103type=1&q=" + urllib.parse.quote(str(query), safe=""), safe="%")
    return ("https://m.weibo.cn/search?containerid=" + containerid
            + "&page_type=searchall")


def _session_search(url, params):
    params = dict(params)
    pages = _max_pages(params)
    from .site_search import _browser_search
    return _browser_search(url, params, WEIBO_GUEST_CHANNEL,
                           extra_env={"AIR_WEIBO_MAX_PAGES": str(pages)})


def weibo_callables(query):
    """Chain callables for ``search_weibo``:
    1. ``weibo_visitor_http`` — crawl4weibo 游客路线（Playwright domcontentloaded 铸 cookie + m.weibo.cn JSON）；
    2. ``weibo_guest`` — 浏览器桥兜底（拦截优先、DOM 兜底）。
    """
    from .weibo_visitor import WEIBO_VISITOR_CHANNEL, search_weibo_visitor

    url = _search_url(query)
    return {
        WEIBO_VISITOR_CHANNEL: lambda params: search_weibo_visitor(query, params),
        WEIBO_GUEST_CHANNEL: lambda params: _session_search(url, params),
    }
