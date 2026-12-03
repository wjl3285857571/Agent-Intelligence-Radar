"""LinkedIn 公开职位通道（阶段 C 上半）：离线契约。

不触网：HTML 样本内联，``_open`` / ``urlopen`` 被替换。
"""

import urllib.error

import pytest

from air.errors import ErrorClass
from air.fetch import linkedin

SEARCH_HTML = """
<ul class="jobs-search__results-list">
  <li>
    <div class="base-card base-search-card job-search-card"
         data-entity-urn="urn:li:jobPosting:4471319619">
      <a class="base-card__full-link" href="https://in.linkedin.com/jobs/view/python-backend-engineer-at-hitachi-4471319619?position=1&amp;pageNum=0">
        <span class="sr-only">Python Backend Engineer</span>
      </a>
      <div class="base-search-card__info">
        <h3 class="base-search-card__title">
          Python Backend Engineer
        </h3>
        <h4 class="base-search-card__subtitle">
          <a class="hidden-nested-link" href="https://in.linkedin.com/company/hitachi">Hitachi Solutions India Pvt Ltd</a>
        </h4>
        <div class="base-search-card__metadata">
          <span class="job-search-card__location">
            Pune Division, Maharashtra, India
          </span>
          <time class="job-search-card__listdate" datetime="2026-09-28">
            2 months ago
          </time>
        </div>
      </div>
    </div>
  </li>
  <li>
    <div class="base-card base-search-card job-search-card"
         data-entity-urn="urn:li:jobPosting:4492573591">
      <a class="base-card__full-link" href="https://www.linkedin.com/jobs/view/4492573591?refId=x">
        <span class="sr-only">Python Developer</span>
      </a>
      <div class="base-search-card__info">
        <h3 class="base-search-card__title">Python Developer</h3>
        <h4 class="base-search-card__subtitle">V2 Retail Ltd</h4>
        <div class="base-search-card__metadata">
          <span class="job-search-card__location">Mumbai, Maharashtra, India</span>
          <time class="job-search-card__listdate" datetime="2026-11-20">1 week ago</time>
        </div>
      </div>
    </div>
  </li>
</ul>
"""

JOB_HTML = """
<h1 class="top-card-layout__title font-sans topcard__title">Python Software Engineer Level 2 or 3</h1>
<a class="topcard__org-name-link" href="https://www.linkedin.com/company/northrop">Northrop Grumman</a>
<span class="topcard__flavor topcard__flavor--bullet">Aurora, CO</span>
<span class="posted-time-ago__text topcard__flavor--metadata">2 months ago</span>
<div class="description__text description__text--rich">
  <section class="show-more-less-html">
    <div class="show-more-less-html__markup show-more-less-html__markup--clamp-after-20">
      RELOCATION ASSISTANCE: Relocation assistance may be available<br><br>
      <strong>Description</strong><br>
      Build backend services with Python &amp; Django.
      <ul><li>Own the API</li><li>Ship tests</li></ul>
    </div>
  </section>
</div>
"""


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


class _Response:
    def __init__(self, body, url):
        self._body = body.encode("utf-8")
        self._url = url

    def read(self):
        return self._body

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _patch_open(monkeypatch, html, final_url="https://www.linkedin.com/jobs/search"):
    monkeypatch.setattr(linkedin, "_open", lambda url, timeout, retries=1: (final_url, html))


# --- 解析 ------------------------------------------------------------------


def test_parse_search_cards_reads_every_field():
    rows = linkedin.parse_search_cards(SEARCH_HTML)
    assert [row["id"] for row in rows] == ["4471319619", "4492573591"]
    first = rows[0]
    assert first["title"] == "Python Backend Engineer"
    assert first["company"] == "Hitachi Solutions India Pvt Ltd"
    assert first["location"] == "Pune Division, Maharashtra, India"
    assert first["published_at"] == "2026-09-28"
    # 国家子域名的职位链接统一归一到 www，去掉追踪参数。
    assert first["url"] == "https://www.linkedin.com/jobs/view/4471319619"


def test_parse_search_cards_returns_empty_on_a_login_wall_shell():
    assert linkedin.parse_search_cards("<html><body>Sign in</body></html>") == []


def test_parse_job_page_reads_title_company_and_description():
    parsed = linkedin.parse_job_page(JOB_HTML)
    assert parsed["title"] == "Python Software Engineer Level 2 or 3"
    assert parsed["company"] == "Northrop Grumman"
    assert parsed["location"] == "Aurora, CO"
    assert parsed["posted_at"] == "2 months ago"
    assert "Build backend services with Python & Django." in parsed["text"]
    assert "- Own the API" in parsed["text"]
    assert "<strong>" not in parsed["text"]


def test_parse_job_page_returns_none_without_title_or_description():
    assert linkedin.parse_job_page("<html>Sign in to LinkedIn</html>") is None


# --- URL 判定 ---------------------------------------------------------------


@pytest.mark.parametrize("value", [
    "https://www.linkedin.com/jobs/view/4475356230",
    "https://www.linkedin.com/jobs/view/4475356230/",
    "https://in.linkedin.com/jobs/view/python-engineer-at-acme-4475356230",
    "https://uk.linkedin.com/jobs/view/4475356230?trk=public",
])
def test_job_urls_are_recognised(value):
    assert linkedin.kind_for_linkedin(value) == "job"


@pytest.mark.parametrize("value", [
    "https://www.linkedin.com/feed/",
    "https://www.linkedin.com/jobs/search?keywords=python",
    "https://example.com/jobs/view/1",
    "",
])
def test_non_job_urls_are_rejected(value):
    assert linkedin.kind_for_linkedin(value) is None


# --- 上游行为：登录墙 / 限流 / 风控 -----------------------------------------


def test_authwall_redirect_is_need_credential(monkeypatch):
    def fake_urlopen(request, timeout):
        return _Response("<html>join now</html>",
                         "https://www.linkedin.com/authwall?trk=bf")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(linkedin.LinkedInError) as caught:
        linkedin._open("https://www.linkedin.com/jobs/view/1", 10)
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_http_999_is_platform_blocked(monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 999, "blocked", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(linkedin.LinkedInError) as caught:
        linkedin._open("https://www.linkedin.com/jobs/view/1", 10)
    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_429_is_retried_once_then_reported(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 429, "slow down", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    with pytest.raises(linkedin.LinkedInError) as caught:
        linkedin._open("https://www.linkedin.com/jobs/view/1", 10)
    assert caught.value.error_class == ErrorClass.RATE_LIMITED.value
    assert len(calls) == 2


def test_429_then_success_recovers(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            raise urllib.error.HTTPError(request.full_url, 429, "slow down", {}, None)
        return _Response("<html>ok</html>", request.full_url)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    final_url, body = linkedin._open("https://www.linkedin.com/jobs/view/1", 10)
    assert final_url == "https://www.linkedin.com/jobs/view/1"
    assert body == "<html>ok</html>"
    assert len(calls) == 2


# --- 端到端（离线）----------------------------------------------------------


def test_search_maps_cards_to_candidates(monkeypatch):
    _patch_open(monkeypatch, SEARCH_HTML)
    candidates, dropped, channel = linkedin.search_linkedin_jobs("python", 5)
    assert channel == "linkedin_jobs_http"
    assert dropped == {}
    assert [c.title for c in candidates] == ["Python Backend Engineer", "Python Developer"]
    assert candidates[0].platform == "linkedin"
    assert candidates[0].author == "Hitachi Solutions India Pvt Ltd"
    assert candidates[0].published_at == "2026-09-28T00:00:00Z"


def test_fetch_reads_the_job_page(monkeypatch):
    _patch_open(monkeypatch, JOB_HTML)
    result = linkedin.fetch_linkedin_job("https://www.linkedin.com/jobs/view/4475356230")
    assert result["kind"] == "job"
    assert result["title"] == "Python Software Engineer Level 2 or 3"
    assert result["company"] == "Northrop Grumman"
    assert "Build backend services" in result["text"]
    assert result["text_source"] == "description"


def test_fetch_rejects_non_job_urls():
    with pytest.raises(linkedin.LinkedInError) as caught:
        linkedin.fetch_linkedin_job("https://www.linkedin.com/feed/")
    assert caught.value.error_class == ErrorClass.INPUT_ERROR.value


def test_empty_search_page_is_upstream_broken(monkeypatch):
    _patch_open(monkeypatch, "<html>nothing here</html>")
    from air.registry import AllChannelsFailed

    with pytest.raises(AllChannelsFailed) as caught:
        linkedin.search_linkedin_jobs("python", 5)
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
