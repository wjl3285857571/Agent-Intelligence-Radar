"""Douyin keyword discovery through the logged-in Ego Lite session channel.

The configured session bridge opens the douyin.com search page in the
browser's own logged-in tab, injects read-only ``fetch`` / ``XMLHttpRequest``
hooks, and scrolls to let the page paginate itself. Only same-origin JSON
responses the page already requested (``/aweme/v1/web/general/search/single/``)
are captured; no request is modified or re-issued, no cookies are read, and no
login is performed. Native ``fetch``/``XMLHttpRequest`` are restored before the
capture ends. A login wall maps to ``NEED_CREDENTIAL``, a risk-control page to
``PLATFORM_BLOCKED``; rate limiting and the error-class taxonomy are shared
with ``air.discover.site_search``.
"""

from ..common import clamp_int

DOUYIN_EGO_CHANNEL = "douyin_ego"
_MAX_PAGES_CAP = 3


def _max_pages(params):
    """Clamp the channel's max_pages into the bridge's supported 1..3 range."""
    return clamp_int(params.get("max_pages", 2), 2, 1, _MAX_PAGES_CAP)


def _session_search(url, params):
    params = dict(params)
    pages = _max_pages(params)
    from .site_search import _browser_search
    return _browser_search(url, params, DOUYIN_EGO_CHANNEL,
                           extra_env={"AIR_DOUYIN_MAX_PAGES": str(pages)})


def douyin_callables(query):
    """Chain callables for ``search_douyin``: the Ego session channel first,
    the P2-3 DOM bridge channel second (registry order decides the chain)."""
    from .site_search import _browser_search, _search_url
    url = _search_url("douyin", query)
    return {
        DOUYIN_EGO_CHANNEL: lambda params: _session_search(url, params),
        "douyin_browser": lambda params: _browser_search(url, params, "douyin_browser"),
    }
