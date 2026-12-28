"""知乎官方开放数据平台搜索通道（Access Secret 凭据门控，对齐 developer.zhihu.com/docs）。

路线口径：
* 走知乎官方开放平台站内搜索（``https://developer.zhihu.com/api/v1/content/zhihu_search``），
  不走游客爬取；
* 请求参数首字母大写（``Query`` / ``Count``，封顶 10），请求头必带
  ``Authorization: Bearer <secret>`` 与秒级 Unix 时间戳 ``X-Request-Timestamp``；
* 凭据仅经 ``air.config.resolve_credential("ZHIHU_OPEN_SECRET")`` 读取
  （环境变量 ``ZHIHU_OPEN_SECRET`` 或 ``~/.config/air/config.toml`` 的
  ``[credentials].zhihu_open_secret``），绝不硬编码、不打印、不落日志；
* 响应先校验业务 ``Code``（HTTP 200 下 ``Code != 0`` 仍为业务失败，按语义映射错误类，
  绝不误报空结果），``Code == 0`` 再解析 ``Data.Items[]`` 大写字段；
* 已知官方限制：单次搜索最多返回 10 条、不可翻页、内容多为摘要。
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from ..common import PlatformError, clamp_int, normalize_datetime, note_http_request
from ..config import config_path, resolve_credential
from ..errors import ErrorClass

CHANNEL_ID = "zhihu_open_api"
GLOBAL_CHANNEL_ID = "zhihu_global_search"
GLOBAL_ACTION_ID = "search_zhihu_global"
SECRET_ENV = "ZHIHU_OPEN_SECRET"
DEFAULT_BASE_URL = "https://developer.zhihu.com"
DEFAULT_SEARCH_PATH = "/api/v1/content/zhihu_search"
DEFAULT_GLOBAL_SEARCH_PATH = "/api/v1/content/global_search"
MAX_RESULTS = 10
MAX_GLOBAL_RESULTS = 20
USER_AGENT = "AIR/1.0 (Zhihu Open API read-only)"

_AUTH_BIZ_CODES = {401, 403, 20001}
_RATE_BIZ_CODES = {402, 429, 20002}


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


def _strip_utm(url):
    """剥除链接中的 utm_* 追踪参数，保持其余参数不变。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    if not parsed.query:
        return raw
    kept = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_")
    ]
    return urllib.parse.urlunsplit((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        urllib.parse.urlencode(kept),
        parsed.fragment,
    ))


def _resolve_item_url(item):
    """优先使用响应自带 Url（剥 utm）；缺失时按 ContentType 拼装，拼不出如实标注不编造。"""
    direct = _strip_utm(item.get("Url") or item.get("url") or item.get("Link") or "")
    if direct:
        return direct, ""

    ctype = str(item.get("ContentType") or item.get("content_type") or "").strip().lower()
    cid = str(item.get("ContentID") or item.get("content_id") or "").strip()
    qid = str(item.get("QuestionID") or item.get("question_id") or "").strip()

    if ctype == "article" and cid:
        return f"https://zhuanlan.zhihu.com/p/{cid}", ""
    if ctype == "answer":
        if qid and cid:
            return f"https://www.zhihu.com/question/{qid}/answer/{cid}", ""
        return "", "Answer 缺少 QuestionID，无法拼装知乎回答链接"
    if ctype == "question" and (qid or cid):
        return f"https://www.zhihu.com/question/{qid or cid}", ""
    return "", f"响应未提供 Url 且 ContentType={ctype or 'unknown'} 无法拼装链接"


def _check_business_code(payload):
    """官方接口 HTTP 200 时也可能返回 Code != 0 的业务失败，先判 Code 再解析。"""
    if not isinstance(payload, dict):
        raise ZhihuOpenError(ErrorClass.UPSTREAM_BROKEN, "zhihu_open_invalid_payload: expected JSON object")
    if "Code" not in payload and "code" not in payload:
        return
    raw_code = payload.get("Code") if "Code" in payload else payload.get("code")
    try:
        code = int(raw_code)
    except (TypeError, ValueError):
        raise ZhihuOpenError(
            ErrorClass.UPSTREAM_BROKEN,
            f"zhihu_open_invalid_code: Code={raw_code!r}",
        )
    if code == 0:
        return

    msg = str(
        payload.get("Message")
        or payload.get("message")
        or payload.get("Msg")
        or payload.get("error")
        or "unknown business error"
    ).strip()[:200]
    low = msg.lower()
    if (
        code in _AUTH_BIZ_CODES
        or any(tok in low for tok in (
            "auth", "token", "secret", "unauthorized", "signature", "timestamp",
            "认证", "鉴权", "权限", "签名", "时间戳",
        ))
    ):
        err_cls = ErrorClass.NEED_CREDENTIAL
    elif (
        code in _RATE_BIZ_CODES
        or any(tok in low for tok in (
            "quota", "rate", "limit", "frequency", "too many", "credit",
            "额度", "频次", "限流", "超限",
        ))
    ):
        err_cls = ErrorClass.RATE_LIMITED
    else:
        err_cls = ErrorClass.UPSTREAM_BROKEN
    raise ZhihuOpenError(err_cls, f"zhihu_open_biz_error (Code={code}): {msg}")


def _extract_items(payload):
    if not isinstance(payload, dict):
        return []
    data = payload.get("Data")
    if isinstance(data, dict) and isinstance(data.get("Items"), list):
        return data["Items"]
    if isinstance(data, list):
        return data
    if isinstance(payload.get("Items"), list):
        return payload["Items"]
    return []


def _int_or_none(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def parse_open_results(payload, *, max_results=MAX_RESULTS, search_scope="zhihu"):
    """校验官方业务 Code 并将 Data.Items[] 归一为 AIR 候选行（不可翻页、摘要级）。"""
    _check_business_code(payload)
    rows = []
    for item in _extract_items(payload)[:max_results]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("Title") or item.get("title") or "").strip()
        if not title:
            continue
        url, url_note = _resolve_item_url(item)
        author = str(item.get("AuthorName") or item.get("author") or "").strip()
        summary = str(
            item.get("ContentText")
            or item.get("Summary")
            or item.get("Excerpt")
            or ""
        ).strip()
        published_raw = (
            item.get("PublishTime")
            or item.get("UpdateTime")
            or item.get("CreateTime")
            or item.get("PublishedAt")
            or item.get("EditTime")
        )
        metrics = {}
        vote_up = _int_or_none(item.get("VoteUpCount"))
        if vote_up is not None:
            metrics["vote_up_count"] = vote_up
        comment_cnt = _int_or_none(item.get("CommentCount"))
        if comment_cnt is not None:
            metrics["comment_count"] = comment_cnt
        row = {
            "title": title[:200],
            "url": url,
            "author": author[:100],
            "published_at": normalize_datetime(published_raw, "auto") if published_raw else None,
            "summary": summary,
            "content_type": str(item.get("ContentType") or "").strip(),
            "content_id": str(item.get("ContentID") or "").strip(),
            "metrics": metrics or None,
            "paginated": False,
            "max_results": max_results,
            "content_scope": "summary",
            "search_scope": search_scope,
        }
        if url_note:
            row["url_missing"] = True
            row["url_note"] = url_note
        rows.append(row)
    return rows


def _search_open_endpoint(query, *, default_path, max_results, search_scope, params=None):
    params = dict(params or {})
    secret = resolve_credential(SECRET_ENV)
    if not secret:
        raise ZhihuOpenError(ErrorClass.NEED_CREDENTIAL, missing_secret_detail())

    base = str(params.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
    path = str(params.get("search_path") or default_path)
    limit = clamp_int(params.get("limit", max_results), max_results, 1, max_results)
    timeout = float(params.get("timeout_s", 15))

    qs = urllib.parse.urlencode({"Query": str(query), "Count": str(limit)})
    url = f"{base}{path}?{qs}"
    timestamp = str(int(time.time()))
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Authorization": f"Bearer {secret}",
            "X-Request-Timestamp": timestamp,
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

    rows = parse_open_results(payload, max_results=max_results, search_scope=search_scope)
    if not rows:
        raise ZhihuOpenError(ErrorClass.EMPTY_RESULT, "no_results (知乎开放平台无匹配)")
    return rows


def search_zhihu_open(query, params=None):
    """通过知乎开放平台站内搜索接口查询（每次最多 10 条、不可翻页）。"""
    return _search_open_endpoint(
        query,
        default_path=DEFAULT_SEARCH_PATH,
        max_results=MAX_RESULTS,
        search_scope="zhihu",
        params=params,
    )


def search_zhihu_global(query, params=None):
    """通过知乎开放平台全网搜索接口查询（每次最多 20 条、不可翻页，作中文全网发现补充）。"""
    return _search_open_endpoint(
        query,
        default_path=DEFAULT_GLOBAL_SEARCH_PATH,
        max_results=MAX_GLOBAL_RESULTS,
        search_scope="global",
        params=params,
    )


def discover_zhihu_global(query, limit=10, *, health=None, watch=False,
                          source_id=None, watermark_store=None):
    """Discovery 链入口：走注册动作 ``search_zhihu_global`` 返回 ``(kept, dropped, channel)``。"""
    from datetime import datetime, timezone
    from ..common import require_query_and_limit, watch_tail
    from ..fetchability import platform_fetchability
    from ..models import Candidate
    from ..quality import canonicalize_url, filter_candidates
    from ..registry import run_chain

    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain(
        GLOBAL_ACTION_ID,
        {GLOBAL_CHANNEL_ID: lambda params: search_zhihu_global(query, {**params, "limit": min(int(limit), MAX_GLOBAL_RESULTS)})},
        health=health,
    )
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    candidates = []
    for row in outcome.value:
        url = row.get("url") or ""
        if not url:
            continue
        candidates.append(Candidate(
            platform="web",
            title=row["title"],
            url=url,
            canonical_url=canonicalize_url(url),
            author=row.get("author") or "",
            published_at=row.get("published_at"),
            metrics=row.get("metrics"),
            fetchability=platform_fetchability("web"),
            source_channel=outcome.used_channel,
            discovered_at=now_iso,
            query=query,
        ))
    kept, dropped = filter_candidates(candidates)
    final = watch_tail(watermark_store, source_id, kept, limit, watch=watch)
    return final, dropped, outcome.used_channel
