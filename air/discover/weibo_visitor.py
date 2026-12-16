"""微博游客搜索通道（crawl4weibo 路线：无头 Playwright 铸访客 cookie + m.weibo.cn JSON 接口）。

全程免登录、不读任何本地账号 cookie、访客 cookie 仅存进程内存并按 TTL 过期（绝不落盘、绝不打印）。

关键工程细节（对齐 2026-12-08 实测记录）：
1. ``page.goto("https://m.weibo.cn", wait_until="domcontentloaded")``：
   **严禁使用 ``networkidle``**——``m.weibo.cn`` 有长连接，``networkidle`` 永不触发，
   超时后会退化成零 cookie 静默全回 ``ok=-100``。
2. 代理与自签证书适配：读取 ``air.bridge.config.load_bridge_config().ignore_https_errors``
   （以及 ``AIR_WEIBO_PROXY`` / 标准代理环境变量），开启时同时配置 Playwright 与 urllib 的
   证书忽略开关，适配沙盒/企业 MITM 出口。
3. 错误映射与自愈：
   * ``ok == -100``：清缓存并**自动重铸一次 cookie** 重试；重铸后仍 ``-100`` → ``PLATFORM_BLOCKED``；
   * HTTP ``432`` / ``errno == 432`` → ``RATE_LIMITED``。
"""

import html
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from ..common import PlatformError, RateLimiter, clamp_int, note_http_request
from ..errors import ErrorClass

WEIBO_VISITOR_CHANNEL = "weibo_visitor_http"
WEIBO_MOBILE_HOME = "https://m.weibo.cn/"
WEIBO_INDEX_API = "https://m.weibo.cn/api/container/getIndex"
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
DEFAULT_COOKIE_TTL_S = 1800
LOCAL_RELAY_HOST = "127.0.0.1"
LOCAL_RELAY_PORT = 8888
LOCAL_RELAY_URL = f"http://{LOCAL_RELAY_HOST}:{LOCAL_RELAY_PORT}"
LOCAL_RELAY_PROBE_TIMEOUT_S = 0.2
_MAX_PAGES_CAP = 3
_HTML_TAG = re.compile(r"<[^>]+>")

_cache_lock = threading.Lock()
_cookie_cache = {"header": "", "expires_at": 0.0, "count": 0}

_limiter_lock = threading.Lock()
_limiter = None


class WeiboVisitorError(PlatformError):
    """微博游客通道失败，带 AIR 错误类与可读 detail。"""

    def __init__(self, error_class, detail):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _clock():
    return time.monotonic()


def _sleep(seconds):
    time.sleep(seconds)


class _RateLimiter(RateLimiter):
    def __init__(self, min_interval_ms=1500):
        super().__init__(min_interval_ms, clock=lambda: _clock(), sleep=lambda s: _sleep(s))


def _limiter_for(params):
    global _limiter
    minimum = int((params or {}).get("min_interval_ms", 1500))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = _RateLimiter(minimum)
        return _limiter


def clear_cookie_cache():
    """清空进程内访客 cookie 缓存（供 -100 重铸与离线单测使用）。"""
    with _cache_lock:
        _cookie_cache["header"] = ""
        _cookie_cache["expires_at"] = 0.0
        _cookie_cache["count"] = 0


def _ignore_https_errors(params):
    if params and "ignore_https_errors" in params:
        return bool(params["ignore_https_errors"])
    try:
        from ..bridge.config import resolve_ignore_https_errors
        return bool(resolve_ignore_https_errors())
    except Exception:
        return False


def _probe_local_relay(host=LOCAL_RELAY_HOST, port=LOCAL_RELAY_PORT, timeout=LOCAL_RELAY_PROBE_TIMEOUT_S):
    """快速探测本地 HTTP 中继端口是否在监听（未监听约 <1ms 返回 False）。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _resolve_proxy(params):
    """解析微博游客通道代理（优先级从高到低）：
    1. ``params["proxy"]``
    2. ``AIR_WEIBO_PROXY`` 环境变量
    3. ``AIR_BROWSER_PROXY`` / ``[browser].proxy``（``config.toml``）
    4. 本地 HTTP 中继 ``127.0.0.1:8888``（仅在端口处于监听状态时优先采用，
       适配沙箱/无头 VM 默认 ``HTTPS_PROXY`` 对 Chromium 隧道不通的场景）
    5. ``HTTPS_PROXY`` / ``https_proxy`` / ``HTTP_PROXY`` / ``http_proxy``
    6. 均无则返回 ``None``（直连）
    """
    explicit = ((params or {}).get("proxy") or os.environ.get("AIR_WEIBO_PROXY") or "").strip()
    if explicit:
        return explicit
    try:
        from ..bridge.config import resolve_browser_proxy
        configured = (resolve_browser_proxy() or "").strip()
        if configured:
            return configured
    except Exception:
        pass
    if _probe_local_relay():
        return LOCAL_RELAY_URL
    env_proxy = (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
        or ""
    ).strip()
    return env_proxy or None


def mint_visitor_cookies(params=None):
    """用无头 Playwright 打开 ``m.weibo.cn``（``wait_until="domcontentloaded"``）铸造访客 cookie。"""
    params = dict(params or {})
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise WeiboVisitorError(
            ErrorClass.NEED_CONFIG,
            "playwright_not_installed: 微博游客通道需要 playwright（pip install playwright && playwright install chromium）",
        ) from exc

    timeout_ms = int(float(params.get("mint_timeout_s", 30)) * 1000)
    ignore_https = _ignore_https_errors(params)
    proxy_url = _resolve_proxy(params)

    launch_kwargs = {"headless": True}
    args = ["--disable-blink-features=AutomationControlled"]
    if ignore_https:
        args.append("--ignore-certificate-errors")
    launch_kwargs["args"] = args
    if proxy_url:
        launch_kwargs["proxy"] = {"server": proxy_url}

    context_kwargs = {
        "user_agent": MOBILE_UA,
        "viewport": {"width": 390, "height": 844},
        "ignore_https_errors": ignore_https,
    }

    cookies = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            try:
                context = browser.new_context(**context_kwargs)
                page = context.new_page()
                # 关键修复：m.weibo.cn 存在长连接，必须用 domcontentloaded，不能用 networkidle。
                page.goto(WEIBO_MOBILE_HOME, wait_until="domcontentloaded", timeout=timeout_ms)
                deadline = time.monotonic() + float(params.get("cookie_wait_s", 10))
                while time.monotonic() < deadline:
                    cookies = context.cookies(WEIBO_MOBILE_HOME)
                    names = {c.get("name") for c in cookies if isinstance(c, dict)}
                    if "SUB" in names or len(names) >= 3:
                        break
                    page.wait_for_timeout(400)
                if not cookies:
                    cookies = context.cookies()
            finally:
                browser.close()
    except WeiboVisitorError:
        raise
    except Exception as exc:
        msg = str(exc)
        if "timed out" in msg.lower() or "timeout" in msg.lower():
            raise WeiboVisitorError(ErrorClass.TIMEOUT, f"weibo_cookie_mint_timeout: {msg[:200]}") from exc
        raise WeiboVisitorError(ErrorClass.UPSTREAM_BROKEN, f"weibo_cookie_mint_failed: {msg[:200]}") from exc

    pairs = [
        f"{c['name']}={c['value']}"
        for c in cookies
        if isinstance(c, dict) and c.get("name") and c.get("value") is not None
    ]
    if not pairs:
        raise WeiboVisitorError(
            ErrorClass.PLATFORM_BLOCKED,
            "weibo_cookie_mint_empty: Playwright 打开 m.weibo.cn 未获得任何访客 cookie",
        )
    return "; ".join(pairs), len(pairs)


def _get_cookie_header(params, *, force_refresh=False):
    ttl = float((params or {}).get("cookie_ttl_seconds", DEFAULT_COOKIE_TTL_S))
    now = _clock()
    with _cache_lock:
        if not force_refresh and _cookie_cache["header"] and now < _cookie_cache["expires_at"]:
            return _cookie_cache["header"]
    header, count = mint_visitor_cookies(params)
    with _cache_lock:
        _cookie_cache["header"] = header
        _cookie_cache["expires_at"] = _clock() + max(ttl, 60.0)
        _cookie_cache["count"] = count
    return header


def _build_api_url(query, page=1):
    containerid = f"100103type=1&q={query}"
    qs = urllib.parse.urlencode({
        "containerid": containerid,
        "page_type": "searchall",
        "page": str(page),
    })
    return f"{WEIBO_INDEX_API}?{qs}"


def _fetch_page_json(url, cookie_header, params):
    timeout = float((params or {}).get("timeout_s", 20))
    ignore_https = _ignore_https_errors(params)
    proxy_url = _resolve_proxy(params)

    headers = {
        "User-Agent": MOBILE_UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": WEIBO_MOBILE_HOME,
        "X-Requested-With": "XMLHttpRequest",
        "MWeibo-Pwa": "1",
        "Cookie": cookie_header,
    }
    request = urllib.request.Request(url, headers=headers)
    note_http_request(request.full_url)

    handlers = []
    if proxy_url:
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    if ignore_https:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
    opener = urllib.request.build_opener(*handlers) if handlers else None

    try:
        resp = opener.open(request, timeout=timeout) if opener else urllib.request.urlopen(request, timeout=timeout)
        with resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 432:
            raise WeiboVisitorError(
                ErrorClass.RATE_LIMITED,
                "weibo_visitor_rate_limited (HTTP 432): 微博移动端接口触发限流，请退避后重试",
            ) from exc
        if exc.code == 429:
            raise WeiboVisitorError(
                ErrorClass.RATE_LIMITED,
                "weibo_visitor_rate_limited (HTTP 429): 请求过于频繁",
            ) from exc
        if exc.code in (403, 418):
            raise WeiboVisitorError(
                ErrorClass.PLATFORM_BLOCKED,
                f"weibo_visitor_blocked (HTTP {exc.code})",
            ) from exc
        raise WeiboVisitorError(
            ErrorClass.UPSTREAM_BROKEN,
            f"weibo_visitor_http_{exc.code}: {exc.reason}",
        ) from exc
    except TimeoutError as exc:
        raise WeiboVisitorError(ErrorClass.TIMEOUT, f"weibo_visitor_timeout ({timeout}s)") from exc
    except Exception as exc:
        if "timed out" in str(exc).lower():
            raise WeiboVisitorError(ErrorClass.TIMEOUT, f"weibo_visitor_timeout ({timeout}s)") from exc
        raise WeiboVisitorError(ErrorClass.UPSTREAM_BROKEN, f"weibo_visitor_request_failed: {exc}") from exc

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WeiboVisitorError(ErrorClass.UPSTREAM_BROKEN, f"weibo_visitor_invalid_json: {exc}") from exc
    if not isinstance(payload, dict):
        raise WeiboVisitorError(ErrorClass.UPSTREAM_BROKEN, "weibo_visitor_invalid_payload")
    return payload


def _clean_text(raw_html):
    text = _HTML_TAG.sub(" ", str(raw_html or ""))
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_created_at(raw):
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(str(raw))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OverflowError):
        return None


def _extract_mblogs(cards):
    mblogs = []
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        if card.get("card_type") == 9 and isinstance(card.get("mblog"), dict):
            mblogs.append(card["mblog"])
        elif isinstance(card.get("card_group"), list):
            for sub in card["card_group"]:
                if isinstance(sub, dict) and sub.get("card_type") == 9 and isinstance(sub.get("mblog"), dict):
                    mblogs.append(sub["mblog"])
    return mblogs


def parse_search_payload(payload):
    """解析 ``m.weibo.cn/api/container/getIndex`` 搜索响应为 AIR 候选行。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    cards = data.get("cards") if isinstance(data, dict) else None
    rows = []
    seen = set()
    for mblog in _extract_mblogs(cards):
        mid = str(mblog.get("mid") or mblog.get("id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        text = _clean_text(mblog.get("raw_text") or mblog.get("text") or "")
        if not text:
            continue
        user = mblog.get("user") if isinstance(mblog.get("user"), dict) else {}
        row = {
            "title": text[:200],
            "url": f"https://m.weibo.cn/detail/{mid}",
            "author": str(user.get("screen_name") or "").strip(),
            "published_at": _parse_created_at(mblog.get("created_at")),
        }
        for key in ("reposts_count", "comments_count", "attitudes_count"):
            val = mblog.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                row[key] = int(val)
        rows.append(row)
    return rows


def search_weibo_visitor(query, params=None):
    """微博游客搜索（crawl4weibo 路线）：自动铸 cookie、-100 重铸一次、432 映射 RATE_LIMITED。"""
    params = dict(params or {})
    max_pages = clamp_int(params.get("max_pages", 1), 1, 1, _MAX_PAGES_CAP)
    limiter = _limiter_for(params)

    rows = []
    seen_urls = set()
    reminted = False
    cookie_header = _get_cookie_header(params, force_refresh=False)

    for page in range(1, max_pages + 1):
        api_url = _build_api_url(query, page=page)
        limiter.reserve()
        payload = _fetch_page_json(api_url, cookie_header, params)

        errno = payload.get("errno")
        ok_val = payload.get("ok")
        if errno == 432 or str(errno) == "432":
            raise WeiboVisitorError(
                ErrorClass.RATE_LIMITED,
                "weibo_visitor_rate_limited (errno=432): 触发微博限流，请退避后重试",
            )
        if ok_val == -100:
            if not reminted:
                reminted = True
                clear_cookie_cache()
                cookie_header = _get_cookie_header(params, force_refresh=True)
                limiter.reserve()
                payload = _fetch_page_json(api_url, cookie_header, params)
                ok_val = payload.get("ok")
                errno = payload.get("errno")
                if errno == 432 or str(errno) == "432":
                    raise WeiboVisitorError(
                        ErrorClass.RATE_LIMITED,
                        "weibo_visitor_rate_limited (errno=432): 触发微博限流，请退避后重试",
                    )
            if ok_val == -100:
                raise WeiboVisitorError(
                    ErrorClass.PLATFORM_BLOCKED,
                    "weibo_visitor_rejected (ok=-100): 微博游客态被拒或需验证（重铸 cookie 后仍返回 -100）",
                )

        if ok_val == 0 and page > 1 and rows:
            break

        page_rows = parse_search_payload(payload)
        for row in page_rows:
            if row["url"] not in seen_urls:
                seen_urls.add(row["url"])
                rows.append(row)
        if not page_rows:
            break

    if not rows:
        raise WeiboVisitorError(ErrorClass.EMPTY_RESULT, "no_results (微博游客搜索无匹配)")
    return rows
