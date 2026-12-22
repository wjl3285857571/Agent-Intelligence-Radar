"""Offline contract tests for AIR's native pure-Python X public channels (x_public)."""

from __future__ import annotations

import pytest

from air.adapters import PROBES, ProbeError
from air.discover import x_public
from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import load_registry


@pytest.fixture(autouse=True)
def _hermetic_x_public_legs(monkeypatch):
    """Ensure x_public tests never touch live Keenable/Tavily even under --noconftest."""
    monkeypatch.setenv("AIR_KEENABLE_SEARCH", "0")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY_2", raising=False)


DDG_HTML_SAMPLE = """
<html><body>
  <div class="result">
    <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fx.com%2Falice%2Fstatus%2F1001">
      Alice on X: Building reliable AI agent pipelines in Python
    </a>
  </div>
  <div class="result">
    <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fx.com%2Falice%2Fstatus%2F1001">
      Duplicate Alice status link should be deduplicated
    </a>
  </div>
  <div class="result">
    <a class="result__a" href="https://x.com/bob/article/2002">
      Bob long-form article preview about agent routing
    </a>
  </div>
</body></html>
"""

BING_HTML_SAMPLE = """
<html><body>
  <li class="b_algo">
    <a href="https://x.com/charlie/status/3003">Charlie discusses open source agents</a>
  </li>
</body></html>
"""

NITTER_PAGE_1 = """
<html><body>
  <div class="timeline-item main-tweet">
    <a class="tweet-link" href="/alice/status/9000#m"></a>
    <a class="username">@alice</a>
    <div class="tweet-content">Root post announcing v0.4.4</div>
    <span class="tweet-date"><a title="Dec 20, 2026 · 10:00 AM UTC">Dec 20</a></span>
    <span class="icon-comment"></span> 5
    <span class="icon-heart"></span> 42
  </div>
  <div class="timeline-item">
    <a class="tweet-link" href="/bob/status/9001#m"></a>
    <a class="username">@bob</a>
    <div class="tweet-content">First reply to root</div>
    <span class="tweet-date"><a title="Dec 20, 2026 · 10:05 AM UTC">Dec 20</a></span>
    <span class="icon-heart"></span> 3
  </div>
  <div class="timeline-item">
    <a class="tweet-link" href="/carol/status/9002#m"></a>
    <a class="username">@carol</a>
    <div class="tweet-content">Second reply to root</div>
    <span class="icon-heart"></span> 1
  </div>
  <div class="show-more"><a href="?cursor=NEXT_CURSOR_2">Load more</a></div>
</body></html>
"""

NITTER_PAGE_2 = """
<html><body>
  <div class="timeline-item">
    <a class="tweet-link" href="/bob/status/9001#m"></a>
    <a class="username">@bob</a>
    <div class="tweet-content">Duplicate reply across page boundary</div>
  </div>
  <div class="timeline-item">
    <a class="tweet-link" href="/dave/status/9003#m"></a>
    <a class="username">@dave</a>
    <div class="tweet-content">Third reply on page 2</div>
  </div>
  <div class="show-more"><a href="?cursor=NEXT_CURSOR_3">Load more</a></div>
</body></html>
"""


def test_registry_wires_native_x_public_channels_with_no_xkit():
    registry = load_registry()
    topic_channels = registry["actions"]["search_x_topic"]["channels"]
    assert [c["id"] for c in topic_channels] == ["x_topic_ego", "x_public_search"]
    assert topic_channels[1]["probe"] == "x_public_search"
    assert topic_channels[1]["cooldown_hours"] == 0.5

    comment_channels = registry["actions"]["fetch_x_comments"]["channels"]
    assert [c["id"] for c in comment_channels] == ["x_public_comments"]
    assert comment_channels[0]["probe"] == "x_public_comments"
    assert "x_public_search" in PROBES
    assert "x_public_comments" in PROBES
    assert "xkit_status" not in PROBES


def test_search_x_public_parses_ddg_dedupes_and_tags_article_preview(monkeypatch):
    monkeypatch.delenv("AIR_X_PUBLIC_SEARCH", raising=False)
    calls = []

    def fake_get(url, *, timeout=15.0, headers=None):
        calls.append(url)
        if "duckduckgo.com" in url:
            return 200, DDG_HTML_SAMPLE
        return 200, BING_HTML_SAMPLE

    monkeypatch.setattr(x_public, "_http_get", fake_get)

    rows, diag = x_public.search_x_public("AI agent", limit=10)
    assert len(rows) == 3
    assert [r["url"] for r in rows] == [
        "https://x.com/alice/status/1001",
        "https://x.com/bob/article/2002",
        "https://x.com/charlie/status/3003",
    ]
    assert rows[0]["author"] == "@alice"
    assert rows[0]["index_only"] is True
    assert rows[0]["article_preview_only"] is False
    assert rows[1]["article_preview_only"] is True
    assert "x_browser" in rows[1]["preview_note"]
    assert diag["index_only"] is True
    assert diag["article_preview_count"] == 1
    assert "duckduckgo" in diag["via"]


def test_search_x_public_falls_back_to_bing_when_ddg_rate_limited(monkeypatch):
    monkeypatch.delenv("AIR_X_PUBLIC_SEARCH", raising=False)

    def fake_get(url, *, timeout=15.0, headers=None):
        if "duckduckgo.com" in url:
            raise x_public.XPublicError("http_429_rate_limited", ErrorClass.RATE_LIMITED)
        return 200, BING_HTML_SAMPLE

    monkeypatch.setattr(x_public, "_http_get", fake_get)

    rows, diag = x_public.search_x_public("AI agent", limit=5)
    assert len(rows) == 1
    assert rows[0]["url"] == "https://x.com/charlie/status/3003"
    assert diag["via"] == "bing"


def test_search_x_public_disabled_raises_need_config(monkeypatch):
    monkeypatch.setenv("AIR_X_PUBLIC_SEARCH", "0")
    with pytest.raises(x_public.XPublicError) as excinfo:
        x_public.search_x_public("AI agent")
    assert excinfo.value.error_class == ErrorClass.NEED_CONFIG.value


def test_discover_x_topic_falls_back_to_native_x_public_search(monkeypatch, tmp_path):
    monkeypatch.delenv("AIR_X_PUBLIC_SEARCH", raising=False)
    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    monkeypatch.delenv("AIR_BROWSER_CMD_X_TOPIC", raising=False)
    monkeypatch.setattr(
        x_public,
        "_http_get",
        lambda url, *, timeout=15.0, headers=None: (200, DDG_HTML_SAMPLE),
    )

    from air.discover.x_topic import discover_x_topic

    kept, _dropped, channel = discover_x_topic(
        "AI agent",
        limit=5,
        health=HealthStore(tmp_path / "health.json"),
    )
    assert channel == "x_public_search"
    assert len(kept) == 2
    article_cand = next(c for c in kept if "/article/" in c.url)
    assert article_cand.title.startswith("[长文仅预览]")
    assert article_cand.needs_browser is True
    assert article_cand.metrics["index_only"] is True


def test_fetch_x_comments_paginates_dedupes_root_and_marks_incomplete(monkeypatch):
    monkeypatch.setenv("AIR_X_NITTER_INSTANCES", "https://nitter.one,https://nitter.two")
    seen_urls = []

    def fake_get(url, *, timeout=15.0, headers=None):
        seen_urls.append(url)
        if url.startswith("https://nitter.one"):
            raise x_public.XPublicError("http_429_rate_limited", ErrorClass.RATE_LIMITED)
        if "NEXT_CURSOR_2" in url:
            return 200, NITTER_PAGE_2
        return 200, NITTER_PAGE_1

    monkeypatch.setattr(x_public, "_http_get", fake_get)

    res = x_public.fetch_x_comments("https://x.com/alice/status/9000", pages=2, count=50)
    assert res["channel"] == "x_public_comments"
    assert res["via"] == "https://nitter.two"
    assert res["root_post_id"] == "9000"
    assert res["root_post"]["author"] == "@alice"
    assert [c["id"] for c in res["comments"]] == ["9001", "9002", "9003"]
    assert "9000" not in {c["id"] for c in res["comments"]}
    assert res["pages_fetched"] == 2
    assert res["possibly_incomplete"] is True
    assert "pages=2" in res["completeness_note"]
    assert any("NEXT_CURSOR_2" in u for u in seen_urls)


def test_fetch_x_comments_rejects_invalid_target():
    with pytest.raises(x_public.XPublicError) as excinfo:
        x_public.fetch_x_comments("https://example.com/not-a-tweet")
    assert excinfo.value.error_class == ErrorClass.INPUT_ERROR.value


def test_fetch_x_comments_all_instances_failed_propagates_rate_limited(monkeypatch):
    monkeypatch.setenv("AIR_X_NITTER_INSTANCES", "https://n1.test,https://n2.test")

    def fake_get(url, *, timeout=15.0, headers=None):
        if "n1.test" in url:
            raise x_public.XPublicError("http_429_rate_limited", ErrorClass.RATE_LIMITED)
        raise x_public.XPublicError("http_503_error", ErrorClass.UPSTREAM_BROKEN)

    monkeypatch.setattr(x_public, "_http_get", fake_get)
    with pytest.raises(x_public.XPublicError) as excinfo:
        x_public.fetch_x_comments("9000")
    assert excinfo.value.error_class == ErrorClass.RATE_LIMITED.value


def test_probes_surface_ok_and_error_classes(monkeypatch):
    monkeypatch.delenv("AIR_X_PUBLIC_SEARCH", raising=False)
    monkeypatch.setattr(
        x_public,
        "_http_get",
        lambda url, *, timeout=15.0, headers=None: (200, "x" * 300),
    )
    ok_s, detail_s = PROBES["x_public_search"](5.0, {"params": {}})
    assert ok_s is True
    assert "x_public_search ok" in detail_s

    ok_c, detail_c = PROBES["x_public_comments"](5.0, {"params": {"instances": ["https://n.test"]}})
    assert ok_c is True
    assert "https://n.test" in detail_c

    monkeypatch.setenv("AIR_X_PUBLIC_SEARCH", "0")
    with pytest.raises(ProbeError) as excinfo:
        PROBES["x_public_search"](5.0, {"params": {}})
    assert excinfo.value.error_class == ErrorClass.NEED_CONFIG.value
