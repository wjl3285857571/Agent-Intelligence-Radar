"""Offline contract tests for Keenable discovery, X Tavily+Keenable legs, and zero-quota Zhihu doctor."""

from __future__ import annotations

import pytest

from air.adapters import PROBES, ProbeError
from air.discover import keenable, x_public, zhihu_open
from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import load_registry


KEENABLE_SAMPLE_PAYLOAD = {
    "id": "req_123",
    "query": "site:zhihu.com 人工智能",
    "mode": "fast",
    "results": [
        {
            "id": "r1",
            "title": "如何看待人工智能的发展趋势？",
            "url": "https://www.zhihu.com/question/123456",
            "description": "知乎讨论摘录",
            "snippet": "人工智能正在进入智能体时代。",
            "published_at": "2026-12-20T08:00:00Z",
        },
        {
            "id": "r2",
            "title": "重复链接应去重",
            "url": "https://www.zhihu.com/question/123456",
            "snippet": "重复摘录",
        },
    ],
}


def test_registry_wires_keenable_search_on_seven_platforms_with_short_cooldown():
    registry = load_registry()
    expected_actions = (
        "search_xhs",
        "search_douyin",
        "search_weibo",
        "search_zhihu",
        "search_douban",
        "search_tieba",
        "search_bilibili",
    )
    for action in expected_actions:
        channels = registry["actions"][action]["channels"]
        assert channels[-1]["id"] == "keenable_search", action
        assert channels[-1]["probe"] == "keenable_search", action
        assert channels[-1]["cooldown_hours"] == 0.5, action
    assert "keenable_search" in PROBES


def test_keenable_rotates_dual_keys_and_fails_over_on_429(monkeypatch):
    monkeypatch.delenv("AIR_KEENABLE_SEARCH", raising=False)
    monkeypatch.setenv("KEENABLE_API_KEY", "k_key_1")
    monkeypatch.setenv("KEENABLE_API_KEY_2", "k_key_2")
    monkeypatch.setattr(keenable, "_rr_index", 0)

    seen = []

    def fake_post(url, body, *, headers, timeout=15.0):
        seen.append((url, headers.get("X-API-Key"), body["query"]))
        if headers.get("X-API-Key") == "k_key_1":
            raise keenable.KeenableError("keenable_rate_limited", ErrorClass.RATE_LIMITED)
        return 200, KEENABLE_SAMPLE_PAYLOAD

    monkeypatch.setattr(keenable, "_http_post_json", fake_post)

    rows = keenable.search_keenable("zhihu", "人工智能", limit=5)
    assert len(rows) == 1
    assert rows[0]["url"] == "https://www.zhihu.com/question/123456"
    assert rows[0]["metrics"]["index_only"] is True
    assert rows[0]["metrics"]["source"] == "keenable"
    assert rows[0]["metrics"]["snippet"] == "人工智能正在进入智能体时代。"
    assert [s[1] for s in seen] == ["k_key_1", "k_key_2"]
    assert seen[0][0] == keenable.SEARCH_ENDPOINT
    assert seen[0][2] == "site:zhihu.com 人工智能"


def test_keenable_falls_back_to_keyless_public_pool_and_tags_xhs_excerpt(monkeypatch, tmp_path):
    monkeypatch.delenv("AIR_KEENABLE_SEARCH", raising=False)
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    monkeypatch.delenv("KEENABLE_API_KEY_2", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "empty.toml"))

    seen = []

    def fake_post(url, body, *, headers, timeout=15.0):
        seen.append((url, headers))
        return 200, {
            "results": [
                {
                    "id": "x1",
                    "title": "小红书 AI 笔记",
                    "url": "https://www.xiaohongshu.com/explore/abc123",
                    "snippet": "这是一条小红书发现层摘录。",
                }
            ]
        }

    monkeypatch.setattr(keenable, "_http_post_json", fake_post)

    rows = keenable.search_keenable("xiaohongshu", "AI", limit=5)
    assert seen[0][0] == keenable.PUBLIC_ENDPOINT
    assert seen[0][1]["X-Keenable-Title"] == keenable.PUBLIC_TITLE
    assert rows[0]["metrics"]["excerpt_only"] is True
    assert "登录态" in rows[0]["metrics"]["note"]
    assert rows[0]["metrics"]["keenable_mode"] == "public"


def test_keenable_doctor_probe_is_zero_quota(monkeypatch, tmp_path):
    monkeypatch.delenv("AIR_KEENABLE_SEARCH", raising=False)
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "empty.toml"))
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    monkeypatch.delenv("KEENABLE_API_KEY_2", raising=False)

    def boom(*args, **kwargs):
        raise AssertionError("doctor probe must not make live network requests")

    monkeypatch.setattr(keenable, "_http_post_json", boom)

    ok_pub, detail_pub = PROBES["keenable_search"](5.0, {"params": {}})
    assert ok_pub is True
    assert "public pool" in detail_pub

    monkeypatch.setenv("KEENABLE_API_KEY", "k1")
    monkeypatch.setenv("KEENABLE_API_KEY_2", "k2")
    ok_key, detail_key = PROBES["keenable_search"](5.0, {"params": {}})
    assert ok_key is True
    assert "keys=2" in detail_key


def test_x_public_search_order_tavily_then_keenable_then_ddg_no_exa(monkeypatch):
    monkeypatch.delenv("AIR_X_PUBLIC_SEARCH", raising=False)
    monkeypatch.delenv("AIR_KEENABLE_SEARCH", raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "tvly_test_1")
    monkeypatch.setenv("TAVILY_API_KEY_2", "tvly_test_2")
    monkeypatch.setattr(x_public, "_tavily_rr_index", 0)

    assert x_public.DEFAULT_SEARCH_ENGINES == ("tavily", "keenable", "duckduckgo", "bing")
    assert "exa" not in x_public.DEFAULT_SEARCH_ENGINES

    tavily_calls = []

    def fake_tavily_post(url, body, *, timeout=15.0, headers=None):
        tavily_calls.append(body["api_key"])
        return 200, {
            "results": [
                {
                    "url": "https://x.com/alice/status/55501",
                    "title": "Alice AI post",
                    "content": "Tavily primary leg hit",
                }
            ]
        }

    monkeypatch.setattr(x_public, "_http_post_json", fake_tavily_post)
    rows, diag = x_public.search_x_public("AI", limit=1)
    assert len(rows) == 1
    assert rows[0]["engine"] == "tavily"
    assert diag["via"] == "tavily"
    assert tavily_calls == ["tvly_test_1"]

    # When Tavily fails on both keys, falls back to Keenable second leg.
    monkeypatch.setattr(
        x_public,
        "_http_post_json",
        lambda *a, **k: (_ for _ in ()).throw(x_public.XPublicError("429", ErrorClass.RATE_LIMITED)),
    )
    monkeypatch.setattr(
        keenable,
        "search_keenable",
        lambda platform, query, params=None, limit=10: [
            {
                "url": "https://x.com/bob/status/55502",
                "title": "Bob via Keenable",
                "snippet": "Keenable second leg hit",
                "published_at": None,
            }
        ],
    )
    rows2, diag2 = x_public.search_x_public("AI", limit=1)
    assert len(rows2) == 1
    assert rows2[0]["engine"] == "keenable"
    assert diag2["via"] == "keenable"


def test_zhihu_doctor_probes_do_not_burn_quota(monkeypatch, tmp_path):
    monkeypatch.setenv("AIR_CONFIG", str(tmp_path / "empty.toml"))
    monkeypatch.delenv("ZHIHU_OPEN_SECRET", raising=False)

    def boom(*args, **kwargs):
        raise AssertionError("zhihu doctor probe must not send live search requests")

    monkeypatch.setattr(zhihu_open, "search_zhihu_open", boom)
    monkeypatch.setattr(zhihu_open, "search_zhihu_global", boom)

    with pytest.raises(ProbeError) as exc1:
        PROBES["zhihu_open_api"](5.0, {"params": {}})
    assert exc1.value.error_class == "NEED_CREDENTIAL"

    with pytest.raises(ProbeError) as exc2:
        PROBES["zhihu_global_search"](5.0, {"params": {}})
    assert exc2.value.error_class == "NEED_CREDENTIAL"

    monkeypatch.setenv("ZHIHU_OPEN_SECRET", "dummy_secret_value")
    ok1, detail1 = PROBES["zhihu_open_api"](5.0, {"params": {}})
    ok2, detail2 = PROBES["zhihu_global_search"](5.0, {"params": {}})
    assert ok1 is True and "zero-quota" in detail1
    assert ok2 is True and "zero-quota" in detail2
    assert "dummy_secret_value" not in detail1
    assert "dummy_secret_value" not in detail2


def test_xhs_search_falls_back_to_keenable_when_bridge_missing(monkeypatch, tmp_path):
    monkeypatch.delenv("AIR_KEENABLE_SEARCH", raising=False)
    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    monkeypatch.delenv("AIR_BROWSER_CMD_XHS", raising=False)
    monkeypatch.setattr(
        keenable,
        "_http_post_json",
        lambda url, body, *, headers, timeout=15.0: (
            200,
            {
                "results": [
                    {
                        "id": "k1",
                        "title": "人工智能入门指南",
                        "url": "https://www.xiaohongshu.com/explore/67890abcdef",
                        "snippet": "小红书笔记摘录内容",
                    }
                ]
            },
        ),
    )

    from air.discover.site_search import discover_xhs

    kept, _dropped, channel = discover_xhs("人工智能", limit=3, health=HealthStore(tmp_path / "h.json"))
    assert channel == "keenable_search"
    assert len(kept) == 1
    assert kept[0].metrics["index_only"] is True
    assert kept[0].metrics["source"] == "keenable"
    assert kept[0].metrics["excerpt_only"] is True


def test_keenable_normalizes_mobile_douban_and_static_tieba_urls():
    assert (
        keenable._normalize_platform_url("douban", "https://m.douban.com/book/subject/25796281")
        == "https://book.douban.com/subject/25796281/"
    )
    assert (
        keenable._normalize_platform_url("tieba", "http://static.tieba.baidu.com/p/10750964400")
        == "https://tieba.baidu.com/p/10750964400"
    )
