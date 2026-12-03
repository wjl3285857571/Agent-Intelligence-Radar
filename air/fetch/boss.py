"""BOSS 直聘：登录态浏览器读单条 JD / 搜索职位列表。

2026-12-04 在本机实测（**游客态**，桥 = ``AIR_BRIDGE_BIN=ego-browser``）：

* 纯 HTTP ``GET /job_detail/<id>.html`` → **HTTP 302** 到
  ``/web/passport/zp/security.html?seed=...``（JS 挑战页，标题「请稍候 - BOSS直聘」）；
  跟随后回到 200，但正文只有「正在加载中」。
* 纯 HTTP ``GET /wapi/zpgeek/search/joblist.json?query=python`` →
  ``{"code":37,"message":"您的环境存在异常.","zpData":{"seed":...}}`` —— 搜索接口
  要求 ``__zp_stoken__``，没有就只回挑战种子。
* 浏览器（游客态，无登录）：JS 挑战页能自己过（桥只做正常导航，不碰验证码），
  但过完立刻 302 到 ``/web/user/``（「微信扫码 安全登录 / 验证码登录/注册」）。
  **职位详情页与搜索页对游客都是登录墙**，一条 JD 也读不到。

所以本平台的两条通道**都要求登录态**，登录态由持有会话的浏览器 profile 提供：
未登录一律 ``NEED_CREDENTIAL``（detail 里给 ``air login boss``），绝不用空结果
冒充「搜不到」。遇到滑块 / 人机验证由桥如实报 ``challenge``，AIR 直接判
``PLATFORM_BLOCKED`` 停手，不做任何绕过尝试。

薪资字段只透传页面/接口里**原样出现**的文本（如 ``15-25K·13薪``）。拿不到就
``salary=None`` + ``salary_available=False``，绝不推算、不补区间。
"""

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

CHANNEL_JOB = "boss_job_browser"
CHANNEL_SEARCH = "boss_search_browser"
SEARCH_BASE = "https://www.zhipin.com/web/geek/job"
JOB_BASE = "https://www.zhipin.com/job_detail/"
DEFAULT_CITY = "100010000"  # 全国
_HOSTS = {"zhipin.com", "www.zhipin.com", "m.zhipin.com"}


class BossError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def kind_for_boss(value):
    """``/job_detail/<security-id>.html`` → ``"job"``；其它 zhipin URL 返回 ``None``。"""
    try:
        parsed = urllib.parse.urlparse((value or "").strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in _HOSTS:
        return None
    path = parsed.path or ""
    if path.startswith("/job_detail/") and path.endswith(".html") and len(path) > len("/job_detail/.html"):
        return "job"
    return None


def job_url(security_id):
    return f"{JOB_BASE}{security_id}.html"


def search_url(query, city=None):
    return (f"{SEARCH_BASE}?query={urllib.parse.quote(str(query), safe='')}"
            f"&city={urllib.parse.quote(str(city or DEFAULT_CITY), safe='')}")


def _run(url, params, channel):
    """跑一次桥，返回 payload；登录墙 / 风控 / 缺桥按 AIR 错误类抛 ``BossError``。"""
    from ..discover.x_timeline import _limiter

    command = _command(params)
    limiter = _limiter(channel, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 90)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: BossError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise BossError(str(payload.get("reason") or "browser_driver_error"), category)
    # 人机验证 / 风控先于登录墙判：验证页本身也带「登录」字样，顺序错了会把
    # 「要你过滑块」误报成「请去登录」，让人白登一次。
    if payload.get("challenge") or payload.get("blocked"):
        raise BossError(
            "BOSS 直聘返回人机验证 / 风控页（未做任何绕过尝试，按红线停手）",
            ErrorClass.PLATFORM_BLOCKED)
    if result.login_required:
        raise BossError(
            "BOSS 直聘对未登录会话只给登录墙。登录入口：air login boss",
            ErrorClass.NEED_CREDENTIAL)
    return payload


def _salary_fields(payload):
    """薪资只透传原样文本；拿不到就明确标不可用，不猜数字。"""
    raw = str(payload.get("salary") or "").strip()
    if raw:
        return raw, True, "dom"
    return None, False, "unavailable"


def fetch_boss_job(url, params=None):
    """读一条 JD（登录态浏览器），返回 ``{"kind": "job", "text": ...}``。"""
    params = dict(params or {})
    if kind_for_boss(url) != "job":
        raise BossError(f"not a BOSS job URL: {url}", ErrorClass.INPUT_ERROR)
    payload = _run(url, params, CHANNEL_JOB)
    text = str(payload.get("text") or "").strip()
    if not text:
        raise BossError("BOSS 职位页没有可读的 JD 正文", ErrorClass.EMPTY_RESULT)
    salary, salary_available, salary_source = _salary_fields(payload)
    tags = payload.get("tags")
    return {
        "kind": "job",
        "url": url,
        "final_url": payload.get("final_url") or url,
        "title": str(payload.get("title") or "").strip(),
        "company": str(payload.get("company") or "").strip(),
        "salary": salary,
        "salary_available": salary_available,
        "salary_source": salary_source,
        "location": str(payload.get("location") or "").strip(),
        "tags": [str(item).strip() for item in tags if str(item).strip()]
        if isinstance(tags, list) else [],
        "text": text,
        "text_source": "dom",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def _search(params, query, city):
    payload = _run(search_url(query, city), params, CHANNEL_SEARCH)
    rows = payload.get("results")
    if not isinstance(rows, list):
        raise BossError("bridge returned no results list", ErrorClass.UPSTREAM_BROKEN)
    if not rows:
        raise BossError("BOSS 搜索页没有返回职位卡", ErrorClass.EMPTY_RESULT)
    return rows


def search_boss(query, limit=5, *, city=None, health=None):
    """登录态搜索 → 候选列表（薪资原样透传，拿不到就标不可用）。"""
    require_query_and_limit(query, limit, strip=True)
    city = city or DEFAULT_CITY
    outcome = run_chain("search_boss", {
        CHANNEL_SEARCH: lambda params: _search(params, query, city),
    }, health=health)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    candidates = []
    for row in outcome.value:
        url = str(row.get("url") or "").strip()
        salary, salary_available, _source = _salary_fields(row)
        candidates.append(Candidate(
            platform="boss", title=str(row.get("title") or "").strip(), url=url,
            canonical_url=canonicalize_url(url) if url else "",
            author=str(row.get("company") or "").strip(), published_at=None,
            # 薪资原样透传进 metrics（唯一能跟着候选序列化的自由字段）；
            # 拿不到就是 None + False，不补数字、不推算区间。
            metrics={"salary": salary, "salary_available": salary_available},
            fetchability=platform_fetchability("boss"),
            source_channel=outcome.used_channel, discovered_at=now, query=query,
        ))
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise BossError(f"No valid BOSS jobs for {query}", ErrorClass.EMPTY_RESULT)
    return kept[:limit], dropped, outcome.used_channel
