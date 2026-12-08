import json
import urllib.error
from email.message import Message

import pytest


def _row(index, relevant=True):
    suffix = " AI 智能体" if relevant else " unrelated"
    return {
        "bvid": f"BV{index:08d}",
        "title": f"标题{suffix}",
        "author": "作者",
        "pubdate": 1795900800,
        "play": index,
        "tag": "AI",
        "description": "智能体介绍" if relevant else "其他内容",
    }


def test_bilibili_relevance_matches_gold_counts():
    from air.discover.bilibili import filter_relevant_rows

    hot = [_row(i, relevant=i < 18) for i in range(20)]
    cold = [_row(i, relevant=False) for i in range(20)]

    assert len(filter_relevant_rows("AI智能体", hot)) == 18
    assert len(filter_relevant_rows("zzzqqqxx不存在的词", cold)) == 0


def test_bilibili_tokens_split_cjk_runs_into_2grams():
    from air.discover.bilibili import _tokens

    assert _tokens("AI智能体记忆系统") == ["ai", "智能", "能体", "体记", "记忆", "忆系", "系统"]
    assert _tokens("zzzqqqxx不存在的词") == ["zzzqqqxx", "不存", "存在", "在的", "的词"]


def test_bilibili_relevance_accepts_non_contiguous_match():
    """回归：整句精确匹配不再是前提——成分词都在、整句原样不出现也要放行。"""
    from air.discover.bilibili import filter_relevant_rows

    query = "AI智能体记忆系统"
    row = {
        "bvid": "BV00000009",
        "title": "智能体记忆系统详解：AI 时代的记忆管理",
        "author": "作者",
        "tag": "",
        "description": "",
    }
    assert query not in row["title"]
    assert filter_relevant_rows(query, [row]) == [row]


def test_bilibili_relevance_rejects_noise_query_but_accepts_topic():
    from air.discover.bilibili import filter_relevant_rows

    topic = {"bvid": "BV00000001", "title": "AI 智能体记忆系统入门", "author": "a", "tag": "", "description": ""}
    noise = {"bvid": "BV00000002", "title": "日常vlog：逛吃逛吃的一天", "author": "b", "tag": "生活", "description": "美食"}
    # 复刻线上模糊搜索的垃圾行：正文里撞上 2-3 个高频 2-gram（存在/在的/的词），
    # 首版阈值（≥2）放行了这类行，收紧到 ≥4 后必须被拒。
    fuzzy = {
        "bvid": "BV00000003",
        "title": "并不存在失业危机……只有一个过时系统正在消亡",
        "author": "c", "tag": "杂谈",
        "description": "现在的年轻人根本不缺词汇量",
    }
    # 不存/存在（标题「并不存在」）+ 在的（描述「现在的」）= 3 命中 < 4 → 拒
    assert filter_relevant_rows("zzzqqqxx不存在的词", [topic, noise, fuzzy]) == []
    # 命中全部词袋（ai/智能/能体/体记/记忆/忆系/系统 7/7）→ 正例出候选
    assert filter_relevant_rows("AI智能体记忆系统", [topic, noise]) == [topic]


def test_bilibili_relevance_orders_by_hit_count_keeps_source_order_on_ties():
    from air.discover.bilibili import filter_relevant_rows

    query = "AI智能体记忆系统"
    strong = {"bvid": "BV00000001", "title": "AI智能体记忆系统实战", "author": "a", "tag": "", "description": ""}
    weak = {"bvid": "BV00000002", "title": "聊聊智能体与记忆系统", "author": "b", "tag": "", "description": ""}
    first_tie = {"bvid": "BV00000003", "title": "智能体记忆系统概览", "author": "c", "tag": "", "description": ""}
    second_tie = {"bvid": "BV00000004", "title": "智能体记忆系统落地", "author": "d", "tag": "", "description": ""}

    kept = filter_relevant_rows(query, [weak, first_tie, strong, second_tie])
    # 命中多的排前：strong 7 > first_tie 6 = second_tie 6（平手保持 B 站原顺序）> weak 4
    assert [row["bvid"] for row in kept] == ["BV00000001", "BV00000003", "BV00000004", "BV00000002"]


def test_bilibili_search_builds_candidates_and_uses_visitor_cookie(monkeypatch):
    from air.discover import bilibili

    bilibili._visitor_cache = None
    calls = []
    payloads = [
        {"code": 0, "data": {"b_3": "visitor3", "b_4": "visitor4"}},
        {"code": 0, "data": {"result": [_row(1)]}},
    ]

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(self.payload).encode()

    def fake_urlopen(request, timeout):
        calls.append(request)
        return Response(payloads.pop(0))

    monkeypatch.setattr(bilibili.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(bilibili, "_clock", lambda: 100.0)
    rows, dropped, channel = bilibili.search_bilibili("AI智能体", limit=1)

    assert channel == "bilibili_search"
    assert dropped == {}
    assert rows[0].platform == "bilibili"
    assert rows[0].url == "https://www.bilibili.com/video/BV00000001"
    assert rows[0].author == "作者"
    assert rows[0].published_at == "2026-11-28T21:20:00Z"
    assert rows[0].metrics == {"play": 1}
    assert calls[1].headers["Referer"] == "https://search.bilibili.com/"
    assert calls[1].headers["Cookie"] == "buvid3=visitor3; buvid4=visitor4"


def test_bilibili_search_waits_for_minimum_interval(monkeypatch):
    from air.discover import bilibili

    limiter = bilibili._RateLimiter(min_interval_ms=1000, max_per_minute=20)
    now = [10.0]
    sleeps = []
    monkeypatch.setattr(bilibili, "_clock", lambda: now[0])
    monkeypatch.setattr(bilibili, "_sleep", lambda seconds: sleeps.append(seconds))

    limiter.reserve()
    limiter.reserve()

    assert sleeps == [1.0]


def test_bilibili_rate_limit_rejects_before_search_request(monkeypatch):
    from air.discover import bilibili
    from air.errors import ErrorClass

    limiter = bilibili._RateLimiter(min_interval_ms=0, max_per_minute=2)
    monkeypatch.setattr(bilibili, "_clock", lambda: 10.0)
    limiter.reserve()
    limiter.reserve()
    with pytest.raises(bilibili.BilibiliError) as caught:
        limiter.reserve()
    assert caught.value.error_class == ErrorClass.RATE_LIMITED.value


def test_bilibili_http_412_is_platform_blocked(monkeypatch):
    from air.discover import bilibili

    error = urllib.error.HTTPError("https://api.bilibili.com", 412, "blocked", Message(), None)

    def blocked(request, timeout):
        raise error

    monkeypatch.setattr(bilibili.urllib.request, "urlopen", blocked)
    with pytest.raises(bilibili.BilibiliError) as caught:
        bilibili._request_json(object())
    assert caught.value.error_class == "PLATFORM_BLOCKED"


def test_youtube_with_dates_updates_final_candidates_and_keeps_failures(monkeypatch):
    from air.discover import youtube

    monkeypatch.setattr(youtube, "_run_ytdlp", lambda query, limit: [
        {"id": "first", "title": "First"},
        {"id": "second", "title": "Second"},
    ])
    detail_calls = []

    def details(url, timeout=30):
        detail_calls.append((url, timeout))
        if "first" in url:
            return {"upload_date": "20261013"}
        raise RuntimeError("details unavailable")

    monkeypatch.setattr(youtube, "_run_ytdlp_details", details)
    warnings = []
    rows, dropped, channel = youtube.discover_youtube(
        "q", limit=2, with_dates=True, warnings=warnings
    )

    assert [row.published_at for row in rows] == [
        "2026-10-13T00:00:00Z", None
    ]
    assert len(detail_calls) == 2
    assert detail_calls[0][1] == 30
    assert len(warnings) == 1
    assert "second" in warnings[0]
    assert dropped == {}
    assert channel == "ytdlp_search"


def test_ytdlp_executable_does_not_fallback_to_homebrew_on_non_macos(monkeypatch):
    from air.discover import youtube

    monkeypatch.setattr(youtube.shutil, "which", lambda name: None)
    monkeypatch.setattr(youtube.sys, "platform", "linux")
    with pytest.raises(FileNotFoundError, match="yt-dlp not found in PATH"):
        youtube._ytdlp_executable()
