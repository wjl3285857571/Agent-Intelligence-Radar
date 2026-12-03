"""LinkedIn 公开职位页：匿名 HTTP 读职位搜索列表与单条职位详情。

2026-12-04 在本机（无登录态、不读 cookie）实测：

* ``GET https://www.linkedin.com/jobs/search?keywords=python`` → HTTP 200，
  服务端渲染的 ``job-search-card`` 列表（页面里 420 个 ``base-card`` 标记）；
* ``GET https://www.linkedin.com/jobs/view/4475356230/`` → HTTP 200，
  ``top-card-layout__title`` / ``topcard__org-name-link`` /
  ``description__text`` 都在，职位正文可读；
* 同一个搜索 URL 用浏览器会话打开会被 302 到 ``/authwall``（登录墙）。

所以本通道只走纯 HTTP：不带 cookie、不带 Authorization、不借浏览器登录态。
被送到 authwall 报 ``NEED_CREDENTIAL``，被风控挡（999 / 403）报
``PLATFORM_BLOCKED``，页面结构变了（解析不到职位卡 / 正文）报
``UPSTREAM_BROKEN`` —— 绝不用空结果冒充「搜不到」。
"""

import html
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import PlatformError, normalize_datetime, require_query_and_limit
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain

CHANNEL_SEARCH = "linkedin_jobs_http"
CHANNEL_JOB = "linkedin_job_http"
SEARCH_BASE = "https://www.linkedin.com/jobs/search"
DEFAULT_LOCATION = "Worldwide"
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_JOB_ID = re.compile(r"^/jobs/view/(?:[^/]*-)?(\d+)/?$")
_AUTHWALL = re.compile(r"/authwall|/login|/checkpoint", re.I)
_CARD_SPLIT = 'data-entity-urn="urn:li:jobPosting:'
_HREF = re.compile(r'href="(https://[^"]*linkedin\.com/jobs/view/[^"?]+)')
_TITLE = re.compile(r'<h3 class="base-search-card__title">(.*?)</h3>', re.S)
_SUBTITLE = re.compile(r'<h4 class="base-search-card__subtitle">(.*?)</h4>', re.S)
_LOCATION = re.compile(r'<span class="job-search-card__location">(.*?)</span>', re.S)
_LISTDATE = re.compile(r'<time[^>]*class="job-search-card__listdate[^"]*"[^>]*datetime="([^"]+)"', re.S)

_PAGE_TITLE = re.compile(r'<h1[^>]*class="[^"]*top-card-layout__title[^"]*"[^>]*>(.*?)</h1>', re.S)
_PAGE_COMPANY = re.compile(r'<a[^>]*class="[^"]*topcard__org-name-link[^"]*"[^>]*>(.*?)</a>', re.S)
_PAGE_LOCATION = re.compile(r'<span[^>]*class="[^"]*topcard__flavor--bullet[^"]*"[^>]*>(.*?)</span>', re.S)
_PAGE_POSTED = re.compile(r'<span[^>]*class="[^"]*posted-time-ago__text[^"]*"[^>]*>(.*?)</span>', re.S)
_PAGE_DESC = re.compile(
    r'<div class="show-more-less-html__markup[^"]*">(.*?)</div>', re.S)


class LinkedInError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _headers():
    # 匿名读：只有 UA 与语言，没有 Cookie、没有 Authorization。
    return {"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}


def _open(url, timeout, retries=1):
    """GET ``url``，返回 ``(final_url, html_text)``；HTTP 错误按平台口径分类。

    LinkedIn 对匿名请求限得很紧（2026-12-04 实测：连续两次搜索请求，第二次
    直接 429）。所以遇到 429 先退避 3 秒重试一次，仍失败才把 ``RATE_LIMITED``
    抛给上层。
    """
    import time

    from ..common import note_http_request

    request = urllib.request.Request(url, headers=_headers())
    note_http_request(url)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = response.geturl()
            body = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 429 and retries > 0:
            time.sleep(3)
            return _open(url, timeout, retries=retries - 1)
        if exc.code in (401, 403, 999):
            raise LinkedInError(f"LinkedIn blocked the anonymous request (HTTP {exc.code})",
                                ErrorClass.PLATFORM_BLOCKED) from None
        if exc.code == 429:
            raise LinkedInError("LinkedIn rate limited the anonymous request (HTTP 429)",
                                ErrorClass.RATE_LIMITED) from None
        raise LinkedInError(f"LinkedIn answered HTTP {exc.code}",
                            ErrorClass.UPSTREAM_BROKEN) from None
    except TimeoutError:
        raise LinkedInError("LinkedIn request timed out", ErrorClass.TIMEOUT) from None
    except urllib.error.URLError as exc:
        raise LinkedInError(f"LinkedIn request failed: {exc.reason}",
                            ErrorClass.UPSTREAM_BROKEN) from None
    if _AUTHWALL.search(final_url or ""):
        raise LinkedInError(f"LinkedIn redirected the anonymous request to a login wall ({final_url})",
                            ErrorClass.NEED_CREDENTIAL)
    return final_url, body.decode("utf-8", errors="replace")


def _text(fragment):
    """HTML 片段 → 纯文本（实体解码 + 去标签 + 折叠空行）。"""
    value = re.sub(r"<br\s*/?>", "\n", fragment or "", flags=re.I)
    value = re.sub(r"</(p|li|div|h\d)>", "\n", value, flags=re.I)
    value = re.sub(r"<li[^>]*>", "- ", value, flags=re.I)
    value = re.sub(r"<[^>]+>", "", value)
    value = html.unescape(value)
    lines = [line.strip() for line in value.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def kind_for_linkedin(value):
    """``/jobs/view/<id>`` → ``"job"``；其它 LinkedIn URL 返回 ``None``。"""
    try:
        parsed = urllib.parse.urlparse((value or "").strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not (host == "linkedin.com" or host.endswith(".linkedin.com")):
        return None
    if _JOB_ID.match(parsed.path or ""):
        return "job"
    return None


def parse_search_cards(page):
    """从公开搜索页 HTML 里抽出职位卡；解析不到任何卡返回 ``[]``。"""
    rows = []
    chunks = page.split(_CARD_SPLIT)[1:]
    for chunk in chunks:
        job_id = re.match(r"(\d+)", chunk)
        href = _HREF.search(chunk)
        title = _TITLE.search(chunk)
        if not (job_id and href and title):
            continue
        company = _SUBTITLE.search(chunk)
        location = _LOCATION.search(chunk)
        listed = _LISTDATE.search(chunk)
        rows.append({
            "id": job_id.group(1),
            "title": _text(title.group(1)),
            "company": _text(company.group(1)) if company else "",
            "location": _text(location.group(1)) if location else "",
            "published_at": listed.group(1) if listed else "",
            "url": f"https://www.linkedin.com/jobs/view/{job_id.group(1)}",
        })
    return rows


def parse_job_page(page):
    """从公开职位详情页 HTML 里抽出标题 / 公司 / 地点 / 发布时间 / 正文。"""
    title = _PAGE_TITLE.search(page)
    description = _PAGE_DESC.search(page)
    if not title or not description:
        return None
    company = _PAGE_COMPANY.search(page)
    location = _PAGE_LOCATION.search(page)
    posted = _PAGE_POSTED.search(page)
    return {
        "title": _text(title.group(1)),
        "company": _text(company.group(1)) if company else "",
        "location": _text(location.group(1)) if location else "",
        "posted_at": _text(posted.group(1)) if posted else "",
        "text": _text(description.group(1)),
    }


def _limiter(params):
    from ..discover.x_timeline import _limiter as limiter_for

    return limiter_for(CHANNEL_SEARCH, params)


def _search(params, query):
    """跑一次公开职位搜索，返回职位卡行（不含候选映射）。"""
    from ..discover.x_timeline import _limiter as limiter_for

    location = str(params.get("location") or DEFAULT_LOCATION)
    url = (f"{SEARCH_BASE}?keywords={urllib.parse.quote(str(query))}"
           f"&location={urllib.parse.quote(location)}")
    limiter = limiter_for(CHANNEL_SEARCH, params)
    with limiter.lock:
        limiter.reserve()
        _final_url, page = _open(url, float(params.get("timeout_s", 30)))
    rows = parse_search_cards(page)
    if not rows:
        raise LinkedInError(
            "LinkedIn search page returned no job cards (page structure changed or a "
            "login wall without redirect)", ErrorClass.UPSTREAM_BROKEN)
    return rows


def search_linkedin_jobs(query, limit=5, *, health=None, params=None):
    """公开职位搜索 → 候选列表（不登录、不读 cookie）。"""
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_linkedin", {
        CHANNEL_SEARCH: lambda channel_params: _search(channel_params, query),
    }, health=health)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    candidates = []
    for row in outcome.value:
        url = row["url"]
        candidates.append(Candidate(
            platform="linkedin", title=row["title"], url=url,
            canonical_url=canonicalize_url(url), author=row["company"],
            published_at=normalize_datetime(row.get("published_at"), "auto"),
            metrics=None, fetchability=platform_fetchability("linkedin"),
            source_channel=outcome.used_channel, discovered_at=now, query=query,
        ))
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise LinkedInError(f"No valid LinkedIn jobs for {query}", ErrorClass.EMPTY_RESULT)
    return kept[:limit], dropped, outcome.used_channel


def fetch_linkedin_job(url, params=None):
    """读一条公开职位详情，返回 ``{"kind": "job", "text": ...}``。"""
    params = dict(params or {})
    if kind_for_linkedin(url) != "job":
        raise LinkedInError(f"not a LinkedIn job URL: {url}", ErrorClass.INPUT_ERROR)
    limiter = _limiter(params)
    with limiter.lock:
        limiter.reserve()
        final_url, page = _open(url, float(params.get("timeout_s", 30)))
    parsed = parse_job_page(page)
    if parsed is None:
        raise LinkedInError(
            "LinkedIn job page carried no title/description (login wall without redirect "
            "or changed page structure)", ErrorClass.UPSTREAM_BROKEN)
    if not parsed["text"]:
        raise LinkedInError("LinkedIn job page description was empty", ErrorClass.EMPTY_RESULT)
    return {
        "kind": "job",
        "url": url,
        "final_url": final_url,
        "title": parsed["title"],
        "company": parsed["company"],
        "location": parsed["location"],
        "posted_at": parsed["posted_at"],
        "text": parsed["text"],
        "text_source": "description",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
