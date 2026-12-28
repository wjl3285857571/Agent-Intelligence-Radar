"""S4 registry tests: _discover table dispatch, --source all aggregation, FETCH_ROUTES reuse."""

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from air.models import Candidate


def _candidate(platform, title, url, canonical=None):
    return Candidate(platform, title, url, canonical or url, "author",
                     "2026-11-29T00:00:00Z", {"view_count": 3}, "ok", "fixture",
                     datetime.now(timezone.utc).isoformat(), "AI agents", False)


def _fixture(rows, dropped=None):
    def discover(query, limit, **kwargs):
        assert query == "AI agents"
        assert limit >= 1
        return list(rows), dict(dropped or {}), "fixture_channel"
    return discover


# ---------------------------------------------------------------- _discover 表驱动

@pytest.mark.parametrize("source,attr", [
    ("youtube", "discover_youtube"),
    ("bilibili", "search_bilibili"),
    ("douyin", "discover_douyin"),
    ("xiaohongshu", "discover_xhs"),
    ("github", "search_github"),
    ("weibo", "discover_weibo"),
    ("rss", "discover_rss"),
])
def test_discover_registry_dispatches_seven_platforms(monkeypatch, source, attr):
    import air.pipeline as pipeline

    rows = [_candidate(source, f"{source} hit", f"https://example.com/{source}")]
    seen = {}
    def discover(query, limit, **kwargs):
        seen["args"] = (query, limit)
        return list(rows), {"fixture_short": 1}, "fixture_channel"
    monkeypatch.setattr(pipeline, attr, discover)
    candidates, dropped, channel = pipeline._discover(source=source, query="AI agents",
                                                      url=None, top=2)
    assert seen["args"] == ("AI agents", 2)
    assert [item.url for item in candidates] == [f"https://example.com/{source}"]
    assert dropped == {"fixture_short": 1}
    assert channel == "fixture_channel"


@pytest.mark.parametrize("source,url", [
    ("x", "https://x.com/user/status/123"),
    ("xiaoyuzhou", "https://www.xiaoyuzhoufm.com/episode/e123"),
])
def test_discover_registry_keeps_direct_url_candidates(source, url):
    import air.pipeline as pipeline

    candidates, dropped, channel = pipeline._discover(source=source, query=None, url=url, top=1)
    assert channel == "direct"
    assert dropped == {}
    assert len(candidates) == 1
    assert candidates[0].platform == source
    assert candidates[0].url == url
    assert candidates[0].canonical_url == url


def test_discover_registry_requires_url_for_direct_sources():
    import air.pipeline as pipeline

    with pytest.raises(ValueError, match="url is required for x source"):
        pipeline._discover(source="x", query=None, url=None, top=1)


def test_discover_registry_sends_x_with_a_keyword_to_the_topic_channel(monkeypatch):
    import air.pipeline as pipeline

    seen = {}

    def topic(query, limit, **kwargs):
        seen["args"] = (query, limit)
        return [_candidate("x", "topic hit", "https://x.com/a/status/1")], {}, "x_topic_ego"

    monkeypatch.setattr(pipeline, "discover_x_topic", topic)
    candidates, dropped, channel = pipeline._discover(source="x", query="AI agents",
                                                      url=None, top=3)

    assert seen["args"] == ("AI agents", 3)
    assert channel == "x_topic_ego"
    assert [item.url for item in candidates] == ["https://x.com/a/status/1"]
    assert dropped == {}


def test_discover_registry_rejects_unknown_source():
    import air.pipeline as pipeline

    with pytest.raises(ValueError, match="unsupported source: nosuchplatform"):
        pipeline._discover(source="nosuchplatform", query="q", url=None, top=1)


# ---------------------------------------------------------------- --source all

def test_source_all_aggregates_dedupes_and_isolates_failures(monkeypatch, tmp_path):
    import air.pipeline as pipeline

    shared = "https://example.com/shared"
    monkeypatch.setattr(pipeline, "discover_youtube",
                        _fixture([_candidate("youtube", "shared content", shared,
                                             canonical=shared),
                                  _candidate("youtube", "yt only", "https://example.com/yt")],
                                 dropped={"fixture_short": 1}))
    monkeypatch.setattr(pipeline, "search_bilibili", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_douyin",
                        _fixture([_candidate("douyin", "shared content mirror", shared + "?utm=d",
                                             canonical=shared),
                                  _candidate("douyin", "douyin only", "https://example.com/dy")]))
    monkeypatch.setattr(pipeline, "discover_xhs", _fixture([]))
    def broken_github(query, limit, **kwargs):
        raise pipeline.PipelineError("github offline", "UPSTREAM_BROKEN")
    monkeypatch.setattr(pipeline, "search_github", broken_github)
    monkeypatch.setattr(pipeline, "discover_weibo", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_rss", _fixture([]))
    monkeypatch.setattr(pipeline, "search_news", _fixture([]))
    # 阶段 C 上半新增：LinkedIn / Facebook 的公开发现通道在 all 轮次里离线。
    monkeypatch.setattr(pipeline, "search_linkedin_jobs", _fixture([]))
    monkeypatch.setattr(pipeline, "search_facebook", _fixture([]))
    # 阶段 F：四个公开 API 平台在 all 轮次里离线（不联网）。
    monkeypatch.setattr(pipeline, "search_hackernews", _fixture([]))
    monkeypatch.setattr(pipeline, "search_arxiv", _fixture([]))
    monkeypatch.setattr(pipeline, "search_semantic_scholar", _fixture([]))
    monkeypatch.setattr(pipeline, "search_bluesky", _fixture([]))
    # X 在 all 模式下走话题搜索通道（不再要求 url）。
    monkeypatch.setattr(pipeline, "discover_x_topic",
                        _fixture([_candidate("x", "x topic hit", "https://x.com/a/status/1")]))
    # 卡F：贴吧（游客 JSON）与 Reddit（登录态/游客桥）在 all 轮次里离线。
    monkeypatch.setattr(pipeline, "search_tieba", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_account_search",
                        lambda platform, query, limit=5, **kwargs: ([], {}, "fixture_channel"))

    report = pipeline.run_pipeline(source="all", query="AI agents", output_dir=str(tmp_path),
                                   run_id="air-all-test")
    # xiaoyuzhou 只接受 url：all 模式下如实记「跳过」，不再记假 INPUT_ERROR。
    error_platforms = {entry["platform"]: entry["error_class"] for entry in report["errors"]}
    assert "x" not in error_platforms
    assert "xiaoyuzhou" not in error_platforms
    assert report["platforms"]["xiaoyuzhou"] == {"skipped": "url_only"}
    assert error_platforms["github"] == "UPSTREAM_BROKEN"

    assert report["source"] == "all"
    assert report["selected"] == 4
    platforms = {entry["platform"] for entry in report["selected_candidates"]}
    assert platforms == {"youtube", "douyin", "x"}
    assert report["quality_dropped"]["youtube"] == {"fixture_short": 1}
    assert report["quality_dropped"]["douyin"] == {}
    assert report["platforms"]["youtube"]["kept"] == 2
    assert report["platforms"]["douyin"]["kept"] == 1
    assert report["platforms"]["x"]["kept"] == 1
    assert report["counters"]["discover_actions"]["search_x_topic"] == 1

    assert len(report["duplicates"]) == 1
    duplicate = report["duplicates"][0]
    assert duplicate["platform"] == "douyin"
    assert duplicate["canonical_url"] == shared
    assert duplicate["duplicate_of"] == shared

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["source"] == "all"
    assert manifest["selected"] == 4
    assert manifest["duplicates"] == report["duplicates"]
    assert "manifest" in report


def test_source_all_runs_discovery_only_without_distill_or_fetch(monkeypatch, tmp_path):
    import air.pipeline as pipeline

    monkeypatch.setattr(pipeline, "discover_youtube",
                        _fixture([_candidate("youtube", "yt only", "https://example.com/yt")]))
    monkeypatch.setattr(pipeline, "search_bilibili", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_douyin", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_xhs", _fixture([]))
    monkeypatch.setattr(pipeline, "search_github", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_weibo", _fixture([]))
    monkeypatch.setattr(pipeline, "discover_rss", _fixture([]))
    monkeypatch.setattr(pipeline, "search_news", _fixture([]))
    monkeypatch.setattr(pipeline, "fetch_candidate",
                        lambda *args, **kwargs: pytest.fail("all mode must not fetch"))
    monkeypatch.setattr(pipeline, "_distill",
                        lambda *args, **kwargs: pytest.fail("all mode must not distill"))

    report = pipeline.run_pipeline(source="all", query="AI agents", output_dir=str(tmp_path),
                                   run_id="air-all-test")
    assert report["fetches"] == []
    assert report["archived"] == []
    assert report["counters"]["ed_subprocesses"] == 0
    assert report["counters"]["discover_actions"]["search_youtube"] == 1


# ---------------------------------------------------------------- CLI fetch 分支复用

@pytest.mark.parametrize("url,kind,action", [
    ("https://www.zhihu.com/question/12345", "zhihu", "fetch_zhihu"),
    ("https://www.v2ex.com/t/123456", "v2ex", "fetch_v2ex"),
    ("https://www.xiaoyuzhoufm.com/episode/e123", "xiaoyuzhou", "fetch_podcast"),
    ("https://x.com/user/status/123", "x", "fetch_x_post"),
])
def test_fetch_routes_cover_cli_dispatch(url, kind, action):
    from air.pipeline import FETCH_ROUTES

    route = next(route for route in FETCH_ROUTES if route["matches"](url))
    assert route["kind"] == kind
    assert route["action"] == action


def test_cli_and_fetch_candidate_share_x_channel_mapping(monkeypatch):
    import air.pipeline as pipeline
    from air.models import Candidate, FetchOutcome
    from air.pipeline import FETCH_ROUTES

    seen = {}

    def fake_run_chain(action, callables, **kwargs):
        seen["action"] = action
        seen["keys"] = list(callables)
        return FetchOutcome(action, {"text": "body", "complete": True}, [], "fake")

    monkeypatch.setattr(pipeline, "run_chain", fake_run_chain)
    candidate = Candidate("x", "title", "https://x.com/u/status/1", "https://x.com/u/status/1",
                          "author", None, None, "ok", "direct",
                          "2026-11-29T00:00:00Z", "q", needs_browser=False)
    pipeline.fetch_candidate(candidate)

    route = next(route for route in FETCH_ROUTES if route["kind"] == "x")
    cli_callables = route["callables"]("https://x.com/u/status/1", None)
    assert seen["action"] == route["action"]
    assert seen["keys"] == list(cli_callables)
    assert seen["keys"] == ["x_thread", "x_fxtwitter", "x_vxtwitter", "x_syndication", "x_browser"]


def test_cli_injects_its_own_mirror_reference(monkeypatch):
    from air.pipeline import FETCH_ROUTES

    calls = []
    def sentinel(url, params):
        calls.append((url, params))
        return {"url": url, "text": "mirror", "complete": True}
    route = next(route for route in FETCH_ROUTES if route["kind"] == "x")
    callables = route["callables"]("https://x.com/u/status/1", None, sentinel)
    callables["x_fxtwitter"]({"timeout_s": 60})
    assert calls == [("https://x.com/u/status/1", {"timeout_s": 60})]


def test_pipeline_help_advertises_source_all():
    result = subprocess.run([sys.executable, "-m", "air", "pipeline", "--source", "all", "--help"],
                            cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True)
    assert result.returncode == 0
    assert "all" in result.stdout


# ---------------------------------------------------------------- C6 全平台发现噪声

def _silent(*args, **kwargs):
    return [], {}, "fixture_channel"


_PATCHED_DISCOVERIES = (
    "discover_youtube", "search_bilibili", "discover_douyin", "discover_xhs",
    "search_github", "discover_weibo", "discover_rss", "discover_x_topic",
    # 阶段 C 新增的三条发现通道：all 轮次不许真的去网上搜。
    "search_linkedin_jobs", "search_facebook", "search_boss",
    # 阶段 F：四个公开 API 平台同样打桩，测试不联网。
    "search_hackernews", "search_arxiv", "search_semantic_scholar", "search_bluesky",
    # 阶段 G：豆瓣 / 猎聘（浏览器桥）同样打桩，测试不联网、不开浏览器。
    "search_douban", "search_liepin",
    # 阶段 H：闲鱼（登录态浏览器桥）同样打桩。
    "search_xianyu",
    # 阶段 I：脉脉职言（登录态浏览器桥）同样打桩。
    "search_maimai",
    # 卡F：贴吧（游客 JSON）与 Reddit（登录态/游客桥）同样打桩，测试不联网。
    "search_tieba", "discover_account_search", "search_news",
)


def test_source_all_marks_url_only_platforms_as_skipped_not_errors(tmp_path, monkeypatch):
    """C6：只吃 URL 的平台在纯关键词轮次里没有输入，记「跳过」而不是假错误。"""
    import air.pipeline as pipeline

    for attr in _PATCHED_DISCOVERIES:
        monkeypatch.setattr(pipeline, attr, _silent)

    report = pipeline.run_pipeline(source="all", query="AI agents", output_dir=str(tmp_path),
                                   run_id="noise")

    assert report["platforms"]["xiaoyuzhou"] == {"skipped": "url_only"}
    assert report["errors"] == []
    assert report["selected"] == 0
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["platforms"]["xiaoyuzhou"] == {"skipped": "url_only"}


def test_source_all_runs_a_url_only_platform_when_a_url_is_given(tmp_path, monkeypatch):
    """有 URL 时它不是「跳过」，而是正常发现一条候选。"""
    import air.pipeline as pipeline

    for attr in _PATCHED_DISCOVERIES:
        monkeypatch.setattr(pipeline, attr, _silent)

    report = pipeline.run_pipeline(source="all", query=None,
                                   url="https://www.xiaoyuzhoufm.com/episode/e123",
                                   output_dir=str(tmp_path), run_id="noise-url")

    entry = report["platforms"]["xiaoyuzhou"]
    assert "skipped" not in entry
    assert entry["discovered"] == 1
    # 这条 URL 同时被排在前面的 x 直链候选吃掉了（x 路由对任何 URL 都成立），
    # 所以 xiaoyuzhou 这一份按重复记 —— 关键是它这次真的跑了，不是被跳过。
    seen = entry["kept"] + len([item for item in report["duplicates"]
                                if item["platform"] == "xiaoyuzhou"])
    assert seen == 1
