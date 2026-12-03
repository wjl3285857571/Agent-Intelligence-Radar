"""闲鱼（goofish.com）：商品搜索 + 商品详情（**登录态**浏览器桥）。

2026-12-04 在本机实测（桥 = ``AIR_BRIDGE_BIN=ego-browser``）：

* **游客态**：首页「猜你喜欢」能渲染商品卡，但 ``/search?q=...`` 只出筛选条 +
  「加载中...」（结果由登录态 XHR 取，游客一个商品卡都没有 `[class*="feeds-item-wrap"]`
  都拿不到）；商品详情页更直接 —— 页面显示「网络不见了 >ω<」，详情 XHR 失败。
* **登录态**（``air login xianyu`` 之后实测）：同一搜索 URL 渲染 30 张
  商品卡，标题 / 价格 / 想要人数 / 地区 + 信誉标签都在 DOM；详情页
  ``[class*="item-main-info"]`` / ``span[class*="desc--"]`` /
  ``[class*="item-user-info-nick"]`` 齐备。

所以两条通道**都要求登录态**；未登录一律 ``NEED_CREDENTIAL``（detail 里给
``air login xianyu``），不拿空结果冒充「搜不到」。遇到滑块 / 人机验证由桥如实报
``challenge``，AIR 直接判 ``PLATFORM_BLOCKED`` 停手，不做任何绕过尝试。

价格字段只透传页面**原样出现**的文本（搜索卡是 sign/number/decimal 三段拼接，
如 ``¥1.10``；详情页是 ``¥ 0.10`` 与 ``直接买 ￥1.00``）。拿不到就
``price=None`` + ``price_available=False``，绝不换算、不推算区间。
"""

import re
import urllib.parse
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..common import PlatformError, require_query_and_limit
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain
from .browser import _command

CHANNEL_SEARCH = "xianyu_search_browser"
CHANNEL_ITEM = "xianyu_item_browser"
SEARCH_BASE = "https://www.goofish.com/search"
ITEM_BASE = "https://www.goofish.com/item"
_HOUSES = {"www.goofish.com", "goofish.com", "m.goofish.com"}


class XianyuError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def item_id_for_xianyu(value):
    """``/item?id=<id>`` → id；其它 URL 返回 ``None``。"""
    try:
        parsed = urllib.parse.urlparse((value or "").strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in _HOUSES:
        return None
    if (parsed.path or "") not in {"/item", "/item/"}:
        return None
    item_id = (urllib.parse.parse_qs(parsed.query).get("id") or [""])[0].strip()
    return item_id or None


def kind_for_xianyu(value):
    """``/item?id=<id>`` → ``"item"``；其它返回 ``None``。"""
    return "item" if item_id_for_xianyu(value) else None


def item_url(item_id):
    return f"{ITEM_BASE}?id={item_id}"


def search_url(query):
    return f"{SEARCH_BASE}?q={urllib.parse.quote(str(query), safe='')}"


def _run(url, params, channel):
    """跑一次桥，返回 payload；登录墙 / 风控 / 缺桥按 AIR 错误类抛 ``XianyuError``。"""
    from ..discover.x_timeline import _limiter

    command = _command(params)
    limiter = _limiter(channel, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 90)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: XianyuError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise XianyuError(str(payload.get("reason") or "browser_driver_error"), category)
    # 人机验证 / 风控先于登录墙判：验证页本身也可能带「登录」字样。
    if payload.get("challenge") or payload.get("blocked"):
        raise XianyuError(
            "闲鱼返回人机验证 / 风控页（未做任何绕过尝试，按红线停手）",
            ErrorClass.PLATFORM_BLOCKED)
    if result.login_required:
        raise XianyuError(
            "闲鱼对未登录会话不渲染商品结果 / 详情。登录入口：air login xianyu",
            ErrorClass.NEED_CREDENTIAL)
    return payload


def _price_fields(payload):
    """价格只透传原样文本；拿不到就明确标不可用，不猜数字。"""
    raw = str(payload.get("price") or "").strip()
    text = str(payload.get("price_text") or "").strip()
    if raw or text:
        return (raw or None), True, "dom"
    return None, False, "unavailable"


def _seller(payload):
    seller = payload.get("seller")
    if not isinstance(seller, dict):
        return {"nick": "", "labels": []}
    labels = seller.get("labels")
    return {
        "nick": str(seller.get("nick") or "").strip(),
        "labels": [str(item).strip() for item in labels if str(item).strip()]
        if isinstance(labels, list) else [],
    }


def fetch_xianyu_item(url, params=None):
    """读一条商品详情（登录态浏览器），返回 ``{"kind": "item", "text": ...}``。"""
    params = dict(params or {})
    item_id = item_id_for_xianyu(url)
    if item_id is None:
        raise XianyuError(f"not a Xianyu item URL: {url}", ErrorClass.INPUT_ERROR)
    payload = _run(url, params, CHANNEL_ITEM)
    description = str(payload.get("description") or "").strip()
    title = str(payload.get("title") or "").strip()
    if not description and not title:
        raise XianyuError(
            f"闲鱼商品页 {item_id} 没有可读的标题 / 描述（不拿推荐卡片冒充正文）",
            ErrorClass.EMPTY_RESULT)
    price, price_available, price_source = _price_fields(payload)
    seller = _seller(payload)
    services = payload.get("services")
    parts = []
    if title:
        parts.append(title)
    if price_available:
        parts.append(f"价格：{str(payload.get('price_text') or price).strip()}")
    direct = str(payload.get("direct_buy_text") or "").strip()
    if direct:
        parts.append(direct)
    if seller["nick"]:
        parts.append(f"卖家：{seller['nick']}" + (
            f"（{' / '.join(seller['labels'])}）" if seller["labels"] else ""))
    wanted = str(payload.get("wanted") or "").strip()
    views = str(payload.get("views") or "").strip()
    if wanted or views:
        parts.append(" / ".join(value for value in (
            f"{wanted}人想要" if wanted else "", f"{views}浏览" if views else "") if value))
    if isinstance(services, list) and services:
        parts.append(" / ".join(str(item).strip() for item in services if str(item).strip()))
    if description:
        parts.append("商品描述：\n" + description)
    return {
        "kind": "item",
        "item_id": item_id,
        "url": url,
        "final_url": payload.get("final_url") or url,
        "title": title,
        "price": price,
        "price_available": price_available,
        "price_source": price_source,
        "price_text": str(payload.get("price_text") or "").strip(),
        "direct_buy_text": direct,
        "wanted": wanted,
        "views": views,
        "seller": seller,
        "services": [str(item).strip() for item in services if str(item).strip()]
        if isinstance(services, list) else [],
        "description": description,
        "text": "\n\n".join(parts).strip(),
        "text_source": "dom",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def _candidate_from_row(row, query, channel):
    url = str(row.get("url") or "").strip()
    item_id = item_id_for_xianyu(url)
    if item_id is None:
        return None
    # 结果卡的链接带搜索溯源参数（categoryId、spm…），规范成不带参数的详情地址。
    url = item_url(item_id)
    price, price_available, _source = _price_fields(row)
    title = str(row.get("title") or "").strip()
    seller_block = str(row.get("seller_block") or "").strip()
    return Candidate(
        platform="xianyu", title=title, url=url,
        canonical_url=canonicalize_url(url),
        author=seller_block,
        published_at=None,
        metrics={"price": price, "price_available": price_available,
                 # 卡片上价格块原文（如「¥ 1 .10 566人想要」）；详情页另算。
                 "price_text": str(row.get("price_text") or row.get("price_block") or "").strip(),
                 "wanted": str(row.get("wanted") or "").strip(),
                 "seller_block": seller_block},
        fetchability=platform_fetchability("xianyu"),
        source_channel=channel,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search(params, query):
    payload = _run(search_url(query), params, CHANNEL_SEARCH)
    rows = payload.get("results")
    if not isinstance(rows, list):
        raise XianyuError("bridge returned no results list", ErrorClass.UPSTREAM_BROKEN)
    if not rows:
        raise XianyuError(f"闲鱼搜索页没有返回商品卡：{query}", ErrorClass.EMPTY_RESULT)
    return rows


def search_xianyu(query, limit=5, *, health=None):
    """登录态搜索 → 候选列表（价格原样透传，拿不到就标不可用）。"""
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_xianyu", {
        CHANNEL_SEARCH: lambda params: _search(params, query),
    }, health=health)
    candidates = [candidate for candidate in
                  (_candidate_from_row(row, query, outcome.used_channel)
                   for row in outcome.value if isinstance(row, dict))
                  if candidate is not None]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise XianyuError(f"No valid Xianyu items for {query}", ErrorClass.EMPTY_RESULT)
    return kept[:limit], dropped, outcome.used_channel
