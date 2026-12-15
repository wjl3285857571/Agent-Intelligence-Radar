"""v0.4.0 A2：微博游客搜索通道（crawl4weibo 路线）离线单元测试。"""

import io
import json
import urllib.error

import pytest

from air.discover import site_search, weibo_visitor as wv
from air.health import HealthStore


SAMPLE_PAYLOAD = {
    "ok": 1,
    "data": {
        "cards": [
            {
                "card_type": 9,
                "mblog": {
                    "mid": "5100000001",
                    "text": "测试 <b>Orca</b> 教程 <a href='#'>#AI#</a>",
                    "created_at": "Tue Dec 15 12:00:00 +0800 2026",
                    "user": {"screen_name": "测试博主"},
                    "reposts_count": 3,
                    "comments_count": 5,
                    "attitudes_count": 12,
                },
            },
            {
                "card_type": 11,
                "card_group": [
                    {
                        "card_type": 9,
                        "mblog": {
                            "mid": "5100000002",
                            "raw_text": "第二条嵌套卡片正文",
                            "created_at": "Tue Dec 15 13:00:00 +0800 2026",
                            "user": {"screen_name": "博主B"},
                            "reposts_count": 1,
                            "comments_count": 2,
                            "attitudes_count": 4,
                        },
                    }
                ],
            },
        ]
    },
}


@pytest.fixture(autouse=True)
def _reset_cache(monkeypatch):
    wv.clear_cookie_cache()
    monkeypatch.setattr(wv, "_sleep", lambda s: None)
    yield
    wv.clear_cookie_cache()


def test_parse_search_payload_extracts_top_and_nested_cards():
    rows = wv.parse_search_payload(SAMPLE_PAYLOAD)
    assert len(rows) == 2
    assert rows[0]["url"] == "https://m.weibo.cn/detail/5100000001"
    assert rows[0]["title"] == "测试 Orca 教程 #AI#"
    assert rows[0]["author"] == "测试博主"
    assert rows[0]["published_at"] == "2026-12-15T04:00:00Z"
    assert rows[0]["attitudes_count"] == 12
    assert rows[1]["url"] == "https://m.weibo.cn/detail/5100000002"


def test_minus_100_remints_once_and_recovers(monkeypatch):
    mints = []
    calls = []

    def fake_mint(params=None):
        mints.append(len(mints) + 1)
        return f"SUB=guest_{len(mints)}; SUBP=p", 2

    def fake_fetch(url, cookie_header, params):
        calls.append(cookie_header)
        if len(calls) == 1:
            return {"ok": -100, "msg": "visitor expired"}
        return SAMPLE_PAYLOAD

    monkeypatch.setattr(wv, "mint_visitor_cookies", fake_mint)
    monkeypatch.setattr(wv, "_fetch_page_json", fake_fetch)

    rows = wv.search_weibo_visitor("Orca", {"min_interval_ms": 0, "max_pages": 1})
    assert len(mints) == 2
    assert len(calls) == 2
    assert len(rows) == 2


def test_minus_100_twice_raises_platform_blocked(monkeypatch):
    mints = []

    def fake_mint(params=None):
        mints.append(1)
        return "SUB=bad", 1

    monkeypatch.setattr(wv, "mint_visitor_cookies", fake_mint)
    monkeypatch.setattr(wv, "_fetch_page_json", lambda u, c, p: {"ok": -100})

    with pytest.raises(wv.WeiboVisitorError) as exc_info:
        wv.search_weibo_visitor("Orca", {"min_interval_ms": 0})
    assert exc_info.value.error_class == "PLATFORM_BLOCKED"
    assert len(mints) == 2  # 初次铸造 + 重铸一次，不无限循环


def test_http_432_maps_to_rate_limited(monkeypatch):
    def fake_urlopen(req, timeout=20):
        raise urllib.error.HTTPError(req.full_url, 432, "Rate Limited", {}, io.BytesIO(b""))

    monkeypatch.setattr(wv.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(wv.WeiboVisitorError) as exc_info:
        wv._fetch_page_json("https://m.weibo.cn/api/container/getIndex", "SUB=ok", {"timeout_s": 5})
    assert exc_info.value.error_class == "RATE_LIMITED"


def test_errno_432_maps_to_rate_limited(monkeypatch):
    monkeypatch.setattr(wv, "mint_visitor_cookies", lambda params=None: ("SUB=ok", 1))
    monkeypatch.setattr(wv, "_fetch_page_json", lambda u, c, p: {"ok": 0, "errno": 432})

    with pytest.raises(wv.WeiboVisitorError) as exc_info:
        wv.search_weibo_visitor("Orca", {"min_interval_ms": 0})
    assert exc_info.value.error_class == "RATE_LIMITED"


def test_discover_weibo_uses_visitor_http_first(monkeypatch, tmp_path):
    monkeypatch.setattr(wv, "mint_visitor_cookies", lambda params=None: ("SUB=ok", 1))
    monkeypatch.setattr(wv, "_fetch_page_json", lambda u, c, p: SAMPLE_PAYLOAD)

    candidates, _, channel = site_search.discover_weibo(
        "Orca", limit=5, health=HealthStore(tmp_path / "h.json")
    )
    assert channel == "weibo_visitor_http"
    assert len(candidates) == 2
    assert candidates[0].metrics == {"reposts_count": 3, "comments_count": 5, "attitudes_count": 12}
