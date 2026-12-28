"""猎聘：职位搜索 + 职位详情（游客态浏览器桥）。

2026-12-04 在本机实测（桥 = ``AIR_BRIDGE_BIN=ego-browser``）：

* 纯 HTTP ``GET /zhaopin/?key=<关键词>`` → 200，但只是 JS 外壳（35KB HTML，
  正文里一条职位都没有）；职位卡由页面自己的接口渲染出来。
* 纯 HTTP ``POST /api/com.liepin.searchfront4c.pc-search-job`` → 400 + WAF
  提示页（没有 ``x-fscp-*`` 之外的有效会话凭证）。
* **浏览器（游客态、不登录）**：搜索页渲染出职位卡（实测 21 条 ``/job/*.shtml``
  链接，标题 / 城市 / 薪资 / 经验 / 学历 / 公司齐备）；职位详情页正文
  （``dd[data-selector="job-intro-content"]``）完整可读。所以两条通道都不要求
  登录，**未做任何登录、未读 cookie、未解验证码**。
* **游客配额是有限的**（2026-12-04 实测）：连续读若干条 JD 之后，职位详情页
  统一 302 到 ``wow.liepin.com/t<id>/<hash>.html`` 的登录落地页，搜索页不受影响。
  这条重定向按**登录墙**处理（``NEED_CREDENTIAL`` + ``air login liepin``），
  不拿落地页的「热门职位」冒充正文，也不去重置 cookie 换一个「新游客」。
* 详情页有「该职位已暂停招聘」这种状态：如实报 ``EMPTY_RESULT`` 并说明原因，
  不拿推荐职位卡片冒充正文。

薪资字段只透传页面原样文本（如 ``13-24k·15薪``）；拿不到就 ``salary=None`` +
``salary_available=False``，绝不推算、不补区间。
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

CHANNEL_JOB = "liepin_job_browser"
CHANNEL_SEARCH = "liepin_search_browser"

SEARCH_BASE = "https://www.liepin.com/zhaopin/"
JOB_BASE = "https://www.liepin.com/job/"
_HOSTS = {"www.liepin.com", "liepin.com", "m.liepin.com"}

_JOB_PATH = re.compile(r"^/job/([0-9]+)\.shtml$")
# 薪资原样文本：13-24k / 15-25K·13薪 / 30-50万 / 8-9k
_SALARY = re.compile(r"\d+(?:\.\d+)?-\d+(?:\.\d+)?\s*[kK万](?:·\d+薪)?")
_EXPERIENCE = re.compile(r"(应届生|在校生|经验不限|\d+年以下|\d+-\d+年|\d+年以上|\d+年)")
_EDUCATION = re.compile(r"(博士后|博士|硕士|统招本科|本科|大专|中专|高中|学历不限)")


class LiepinError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _job_parts(value):
    if not isinstance(value, str) or not value.isprintable():
        return None
    try:
        parsed = urllib.parse.urlsplit(value.strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() not in _HOSTS:
        return None
    match = _JOB_PATH.match(parsed.path or "")
    return match.group(1) if match else None


def kind_for_liepin(value):
    """``/job/<id>.shtml`` → ``"job"``；其它返回 ``None``。"""
    return "job" if _job_parts(value) else None


def job_url(job_id):
    return f"{JOB_BASE}{job_id}.shtml"


def search_url(query, city=None):
    url = f"{SEARCH_BASE}?key={urllib.parse.quote(str(query), safe='')}"
    if city:
        url += f"&city={urllib.parse.quote(str(city), safe='')}"
    return url


def _run(url, params, channel):
    from ..discover.x_timeline import _limiter

    command = _command(params)
    limiter = _limiter(channel, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 90)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: LiepinError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise LiepinError(str(payload.get("reason") or "browser_driver_error"), category)
    if payload.get("challenge") or payload.get("blocked"):
        raise LiepinError(
            "猎聘返回人机验证 / 风控页（未做任何绕过尝试，按红线停手）",
            ErrorClass.PLATFORM_BLOCKED)
    if result.login_required:
        raise LiepinError("猎聘该页要求登录：air login liepin", ErrorClass.NEED_CREDENTIAL)
    return payload


def _salary_fields(payload):
    """薪资只透传原样文本；拿不到就明确标不可用，不猜数字。"""
    raw = str(payload.get("salary") or "").strip()
    if raw:
        return raw, True
    return None, False


def _clean(value):
    """公司名等文本的收尾：去掉页面装饰用的前导「·」与多余空白。"""
    return str(value or "").strip().lstrip("·").strip()


def _pick(pattern, text):
    match = pattern.search(str(text or ""))
    return match.group(1).strip() if match else ""


def fetch_liepin_job(url, params=None):
    """读一条职位详情（游客态浏览器），返回 ``{"kind": "job", "text": ...}``。"""
    params = dict(params or {})
    job_id = _job_parts(url)
    if job_id is None:
        raise LiepinError("not a Liepin job URL", ErrorClass.INPUT_ERROR)
    target = job_url(job_id)
    payload = _run(target, params, CHANNEL_JOB)
    if payload.get("job_status") in {"paused", "closed"}:
        raise LiepinError(
            f"猎聘职位 {job_id} 已暂停招聘 / 下线，页面没有 JD 正文"
            "（不拿推荐职位卡片冒充正文）", ErrorClass.EMPTY_RESULT)
    text = str(payload.get("description") or "").strip()
    if not text:
        raise LiepinError(f"猎聘职位页没有可读的 JD 正文：{job_id}", ErrorClass.EMPTY_RESULT)
    salary, salary_available = _salary_fields(payload)
    properties = str(payload.get("properties") or "").strip()
    parts = []
    title = str(payload.get("title") or "").strip()
    company = _clean(payload.get("company"))
    if title:
        parts.append(title)
    if salary_available:
        parts.append(f"薪资：{salary}")
    if properties:
        parts.append(f"职位信息：{properties}")
    if company:
        parts.append(f"公司：{company}")
    welfare = payload.get("welfare")
    if isinstance(welfare, list):
        cleaned = [str(item).strip() for item in welfare if str(item).strip()]
        if cleaned:
            parts.append("职位福利：" + " / ".join(cleaned))
    recruiter = str(payload.get("recruiter") or "").strip()
    if recruiter:
        parts.append(f"招聘者：{recruiter}")
    parts.append("职位介绍：\n" + text)
    return {
        "kind": "job",
        "job_id": job_id,
        "url": url,
        "final_url": payload.get("final_url") or target,
        "title": title,
        "company": company,
        "salary": salary,
        "salary_available": salary_available,
        "salary_source": "dom" if salary_available else "unavailable",
        "location": _pick(re.compile(r"^([\u4e00-\u9fa5A-Za-z]+-[\u4e00-\u9fa5A-Za-z]+|[\u4e00-\u9fa5]{2,})"), properties),
        "experience": _pick(_EXPERIENCE, properties),
        "education": _pick(_EDUCATION, properties),
        "properties": properties,
        "welfare": [str(item).strip() for item in welfare if str(item).strip()]
        if isinstance(welfare, list) else [],
        "recruiter": recruiter,
        "text": "\n\n".join(parts).strip(),
        "description": text,
        "text_source": "dom",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def _candidate_from_row(row, query, channel):
    url = str(row.get("url") or "").strip()
    job_id = _job_parts(url)
    if job_id is None:
        return None
    # 结果卡里的链接常带一长串搜索溯源参数；规范成不带参数的职位详情地址。
    url = job_url(job_id)
    salary, salary_available = _salary_fields(row)
    title = str(row.get("title") or "").strip()
    return Candidate(
        platform="liepin", title=title, url=url,
        canonical_url=canonicalize_url(url),
        author=_clean(row.get("company")),
        published_at=None,
        metrics={"salary": salary, "salary_available": salary_available,
                 "location": str(row.get("location") or "").strip(),
                 "experience": str(row.get("experience") or "").strip(),
                 "education": str(row.get("education") or "").strip()},
        fetchability=platform_fetchability("liepin"),
        source_channel=channel,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search(params, query, city):
    payload = _run(search_url(query, city), params, CHANNEL_SEARCH)
    rows = payload.get("results")
    if not isinstance(rows, list):
        raise LiepinError("bridge returned no results list", ErrorClass.UPSTREAM_BROKEN)
    if not rows:
        raise LiepinError(f"猎聘搜索没有返回职位卡：{query}", ErrorClass.EMPTY_RESULT)
    return rows


def search_liepin(query, limit=5, *, city=None, health=None):
    """游客态搜索 → 候选列表（薪资原样透传，拿不到就标不可用）。"""
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_liepin", {
        CHANNEL_SEARCH: lambda params: _search(params, query, city),
    }, health=health)
    candidates = [candidate for candidate in
                  (_candidate_from_row(row, query, outcome.used_channel)
                   for row in outcome.value if isinstance(row, dict))
                  if candidate is not None]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise LiepinError(f"No valid Liepin jobs for {query}", ErrorClass.EMPTY_RESULT)
    return kept[:limit], dropped, outcome.used_channel
