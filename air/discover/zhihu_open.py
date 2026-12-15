"""知乎官方开放数据平台搜索通道骨架（Access Secret 凭据门控）。

路线口径（v0.4.0）：
* 走知乎官方开放平台（``developer.zhihu.com``），不走游客爬取；
* 凭据仅经 ``air.config.resolve_credential("ZHIHU_OPEN_SECRET")`` 读取
  （环境变量 ``ZHIHU_OPEN_SECRET`` 或 ``~/.config/air/config.toml`` 的
  ``[credentials].zhihu_open_secret``），绝不硬编码、不打印、不落日志；
* Secret 到位前如实报 ``NEED_CREDENTIAL`` 并回落浏览器桥通道；
* 已知官方限制：单次搜索最多返回 10 条、不可翻页、内容多为摘要（字段是否足够蒸馏待 Secret 到位后实测）。
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from ..common import PlatformError, clamp_int, normalize_datetime, note_http_request
from ..config import config_path, resolve_credential
from ..errors import ErrorClass

CHANNEL_ID = "zhihu_open_api"
SECRET_ENV = "ZHIHU_OPEN_SECRET"
DEFAULT_BASE_URL = "https://openapi.zhihu.com"
DEFAULT_SEARCH_PATH = "/openapi/search/global"
MAX_RESULTS = 10
USER_AGENT = "AIR/1.0 (Zhihu Open API read-only)"


class ZhihuOpenError(PlatformError):
    """知乎开放平台通道失败，带 AIR 错误类与可读 detail。"""

    def __init__(self, error_class, detail):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def missing_secret_detail():
    return (
        f"缺少 {SECRET_ENV}（知乎官方开放平台 Access Secret）。"
        f"请前往 https://developer.zhihu.com 个人中心创建 Access Secret，"
        f"并写入 {config_path()} 的 [credentials] 段（zhihu_open_secret = \"...\"）"
        f"或设置环境变量 {SECRET_ENV}。"
    )


def _extract_items(payload):
    if not isinstance(payload, dict):
        return []
    for key in ("data", "items", "results"):
        val = payload.get(key)
        if isinstance(val, list):
            return val
        if isinstance(val, dict):
            for sub in ("items", "list", "results"):
                if isinstance(val.get(sub), list):
                    return val[sub]
    return []


def parse_open_results(payload):
    """将知乎开放平台搜索响应归一为 AIR 候选行（单次最多 10 条、不可翻页、多为摘要）。"""
    rows = []
    for item in _extract_items(payload)[:MAX_RESULTS]:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or item.get("link") or "").strip()
        title = str(item.get("title") or item.get("name") or "").strip()
        if not url or not title:
            continue
        author = item.get("author")
        if isinstance(author, dict):
            author = author.get("name") or author.get("nickname") or ""
        rows.append({
            "title": title[:200],
            "url": url,
            "author": str(author or "").strip()[:100],
            "published_at": normalize_datetime(
                item.get("published_at") or item.get("updated_time") or item.get("created_time"),
                "auto",
            ),
            "summary": str(item.get("excerpt") or item.get("summary") or item.get("content") or "").strip(),
            "paginated": False,
            "max_results": MAX_RESULTS,
            "content_scope": "summary",
        })
    return rows


def search_zhihu_open(query, params=None):
    """通过知乎开放平台搜索接口查询（每次最多 10 条、不可翻页）。"""
    params = dict(params or {})
    secret = resolve_credential(SECRET_ENV)
    if not secret:
        raise ZhihuOpenError(ErrorClass.NEED_CREDENTIAL, missing_secret_detail())

    base = str(params.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
    path = str(params.get("search_path") or DEFAULT_SEARCH_PATH)
    limit = clamp_int(params.get("limit", MAX_RESULTS), MAX_RESULTS, 1, MAX_RESULTS)
    timeout = float(params.get("timeout_s", 15))

    qs = urllib.parse.urlencode({"query": str(query), "count": str(limit)})
    url = f"{base}{path}?{qs}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Authorization": f"Bearer {secret}",
        },
    )
    note_http_request(request.full_url)

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ZhihuOpenError(
                ErrorClass.NEED_CREDENTIAL,
                f"zhihu_open_auth_failed (HTTP {exc.code}): Access Secret 无效或权限不足",
            ) from exc
        if exc.code == 429:
            raise ZhihuOpenError(
                ErrorClass.RATE_LIMITED,
                "zhihu_open_rate_limited (HTTP 429): 知乎开放平台调用额度或频次受限",
            ) from exc
        raise ZhihuOpenError(
            ErrorClass.UPSTREAM_BROKEN,
            f"zhihu_open_http_{exc.code}: {exc.reason}",
        ) from exc
    except TimeoutError as exc:
        raise ZhihuOpenError(ErrorClass.TIMEOUT, f"zhihu_open_timeout ({timeout}s)") from exc
    except Exception as exc:
        if "timed out" in str(exc).lower():
            raise ZhihuOpenError(ErrorClass.TIMEOUT, f"zhihu_open_timeout ({timeout}s)") from exc
        raise ZhihuOpenError(ErrorClass.UPSTREAM_BROKEN, f"zhihu_open_request_failed: {exc}") from exc

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ZhihuOpenError(ErrorClass.UPSTREAM_BROKEN, f"zhihu_open_invalid_json: {exc}") from exc

    rows = parse_open_results(payload)
    if not rows:
        raise ZhihuOpenError(ErrorClass.EMPTY_RESULT, "no_results (知乎开放平台无匹配)")
    return rows
