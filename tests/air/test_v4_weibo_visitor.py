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

    monkeypatch.setattr(wv, "_resolve_proxy", lambda params=None: None)
    monkeypatch.setattr(wv, "_ignore_https_errors", lambda params=None: False)
    monkeypatch.setattr(wv.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(wv.WeiboVisitorError) as exc_info:
        wv._fetch_page_json("https://m.weibo.cn/api/container/getIndex", "SUB=ok", {"timeout_s": 5})
    assert exc_info.value.error_class == "RATE_LIMITED"


def test_http_432_via_proxy_opener_maps_to_rate_limited(monkeypatch):
    class FakeOpener:
        def open(self, req, timeout=20):
            raise urllib.error.HTTPError(req.full_url, 432, "Rate Limited", {}, io.BytesIO(b""))

    monkeypatch.setattr(wv, "_resolve_proxy", lambda params=None: wv.LOCAL_RELAY_URL)
    monkeypatch.setattr(wv, "_ignore_https_errors", lambda params=None: False)
    monkeypatch.setattr(wv.urllib.request, "build_opener", lambda *handlers: FakeOpener())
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


def test_resolve_proxy_prefers_local_relay_over_sandbox_https_proxy(monkeypatch, tmp_path):
    """v0.4.1 第 3 项：无显式代理但本地中继监听时，优先用本地中继而非环境变量 HTTPS_PROXY。"""
    monkeypatch.delenv("AIR_WEIBO_PROXY", raising=False)
    monkeypatch.delenv("AIR_BROWSER_PROXY", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))
    monkeypatch.setenv("HTTPS_PROXY", "http://sandbox-egress.invalid:3128")
    monkeypatch.setattr(wv, "_probe_local_relay", lambda: True)

    assert wv._resolve_proxy({}) == wv.LOCAL_RELAY_URL


def test_resolve_proxy_uses_browser_config_proxy_and_falls_back_to_env(monkeypatch, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[browser]\nproxy = "http://127.0.0.1:9999"\nignore_https_errors = true\n', encoding="utf-8")
    monkeypatch.delenv("AIR_WEIBO_PROXY", raising=False)
    monkeypatch.delenv("AIR_BROWSER_PROXY", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(cfg))
    monkeypatch.setattr(wv, "_probe_local_relay", lambda: True)

    assert wv._resolve_proxy({}) == "http://127.0.0.1:9999"
    assert wv._ignore_https_errors({}) is True

    # AIR_WEIBO_PROXY 优先级高于 [browser].proxy
    monkeypatch.setenv("AIR_WEIBO_PROXY", "http://127.0.0.1:7777")
    assert wv._resolve_proxy({}) == "http://127.0.0.1:7777"

    # 无配置且本地中继未监听时回落 HTTPS_PROXY
    monkeypatch.delenv("AIR_WEIBO_PROXY", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "missing.toml"))
    monkeypatch.setattr(wv, "_probe_local_relay", lambda: False)
    monkeypatch.setenv("HTTPS_PROXY", "http://env-proxy.example:8080")
    assert wv._resolve_proxy({}) == "http://env-proxy.example:8080"
