"""``--sources all`` 的搜索口径：贴吧 / Reddit 接入，两件套不进。

三条口径，各自一条用例：

* ``_DISCOVERY_REGISTRY`` 里有 ``tieba`` / ``reddit``，且排在既有平台之后；
* 两件套（``fetch_*_comments`` / ``fetch_*_creator``）不在发现注册表里 ——
  它们是 fetch 不是 discover；
* 快手搜索**不**进 all（等登录态验过再接），代码里留了 TODO。

全部离线：注册表用例只读结构；``discover_all_candidates`` 用例把每个平台的
发现函数换成假实现，0 真实请求。
"""

from air.errors import ErrorClass
from air.models import Candidate


def _candidate(platform, title, url, channel):
    return Candidate(platform, title, url, "", "", None, None,
                     "unknown", channel, "2026-12-07T00:00:00Z", "AI agent",
                     needs_browser=False)


# ---------------------------------------------------------------- 注册表口径


def test_registry_has_tieba_and_reddit():
    from air.pipeline import _DISCOVERY_REGISTRY

    assert "tieba" in _DISCOVERY_REGISTRY
    assert "reddit" in _DISCOVERY_REGISTRY


def test_tieba_and_reddit_do_not_jump_the_existing_platforms():
    """新平台排在既有平台之后：canonical URL 撞车时由既有平台先占。"""
    from air.pipeline import _DISCOVERY_REGISTRY

    order = list(_DISCOVERY_REGISTRY)
    assert order[-2:] == ["tieba", "reddit"]
    for existing in ("youtube", "bilibili", "x", "douyin", "xiaohongshu", "github",
                     "weibo", "rss", "linkedin", "hackernews", "douban", "maimai"):
        assert order.index(existing) < order.index("tieba")


def test_discover_actions_cover_the_two_new_platforms():
    from air.pipeline import _DISCOVER_ACTIONS

    assert _DISCOVER_ACTIONS["tieba"] == "search_tieba"
    assert _DISCOVER_ACTIONS["reddit"] == "search_reddit"


def test_two_piece_actions_are_not_in_the_discovery_registry():
    """评论 / 创作者主页是 fetch 动作，不是发现源：注册表里一条都不许有。"""
    from air.pipeline import _DISCOVERY_REGISTRY

    for key in _DISCOVERY_REGISTRY:
        assert not key.startswith("fetch_"), f"fetch 动作不该进发现注册表: {key}"
        assert "_comments" not in key and "_creator" not in key
    for entry in _DISCOVERY_REGISTRY.values():
        name = getattr(entry, "__name__", "")
        assert "_comments" not in name and "_creator" not in name


def test_kuaishou_search_stays_out_of_all():
    """快手搜索等登录态验过再接（另一张卡在做），本轮不注册。"""
    from air.pipeline import _DISCOVERY_REGISTRY, _DISCOVER_ACTIONS

    assert "kuaishou" not in _DISCOVERY_REGISTRY
    assert "kuaishou" not in _DISCOVER_ACTIONS


# ------------------------------------------------------- discover_all_candidates


def _fake_every_platform(monkeypatch, pipeline):
    """把注册表里每个平台的发现函数换成空结果假实现（0 真实请求）。"""
    calls = []

    def fake(source, query, url, top, diagnostics=None, **kwargs):
        calls.append(source)
        return [], {}, f"fake_{source}"

    for key in list(pipeline._DISCOVERY_REGISTRY):
        monkeypatch.setitem(pipeline._DISCOVERY_REGISTRY, key, fake)
    return calls


def test_discover_all_reports_tieba_and_reddit(monkeypatch):
    from air import pipeline

    calls = _fake_every_platform(monkeypatch, pipeline)
    result = pipeline.discover_all_candidates(query="AI agent", top=1)

    assert "tieba" in result["platforms"]
    assert "reddit" in result["platforms"]
    assert "tieba" in calls and "reddit" in calls
    # 发现动作计数按 action 名记（registry 口径），两个新平台都在。
    assert result["counters"]["discover_actions"]["search_tieba"] == 1
    assert result["counters"]["discover_actions"]["search_reddit"] == 1


def test_discover_all_has_no_two_piece_or_kuaishou_platforms(monkeypatch):
    from air import pipeline

    _fake_every_platform(monkeypatch, pipeline)
    result = pipeline.discover_all_candidates(query="AI agent", top=1)

    for platform in result["platforms"]:
        assert not platform.startswith("fetch_"), platform
        assert "_comments" not in platform and "_creator" not in platform
        assert platform != "kuaishou"


def test_tieba_discovery_runs_search_tieba(monkeypatch):
    from air import pipeline

    seen = []

    def fake_search_tieba(query, limit, *, page=0, health=None):
        seen.append((query, limit))
        return [_candidate("tieba", "贴吧帖", "https://tieba.baidu.com/p/1",
                           "tieba_search")], {}, "tieba_search"

    monkeypatch.setattr(pipeline, "search_tieba", fake_search_tieba)
    result = pipeline.discover_all_candidates(query="AI agent", top=1, sources=["tieba"])

    assert seen == [("AI agent", 1)]
    assert [item.platform for item in result["candidates"]] == ["tieba"]
    assert result["errors"] == []


def test_reddit_discovery_goes_through_account_search(monkeypatch):
    from air import pipeline

    seen = []

    def fake_account_search(platform, query, limit=5, **kwargs):
        seen.append((platform, query, limit))
        return [_candidate("reddit", "Reddit 帖",
                           "https://www.reddit.com/r/test/comments/abc/",
                           "reddit_search")], {}, "reddit_search"

    monkeypatch.setattr(pipeline, "discover_account_search", fake_account_search)
    result = pipeline.discover_all_candidates(query="AI agent", top=2, sources=["reddit"])

    assert seen == [("reddit", "AI agent", 2)]
    assert [item.platform for item in result["candidates"]] == ["reddit"]


def test_reddit_blocked_is_recorded_as_need_credential(monkeypatch):
    """Reddit 被拦不中断整轮：如实记 NEED_CREDENTIAL，别的平台照跑。"""
    from air import pipeline
    from air.discover.account_search import AccountSearchError

    def blocked(platform, query, limit=5, **kwargs):
        raise AccountSearchError(ErrorClass.NEED_CREDENTIAL, "缺少 reddit 的登录态")

    def ok_tieba(query, limit, *, page=0, health=None):
        return [_candidate("tieba", "贴吧帖", "https://tieba.baidu.com/p/1",
                           "tieba_search")], {}, "tieba_search"

    monkeypatch.setattr(pipeline, "discover_account_search", blocked)
    monkeypatch.setattr(pipeline, "search_tieba", ok_tieba)
    result = pipeline.discover_all_candidates(query="AI agent", top=1,
                                              sources=["tieba", "reddit"])

    assert [item.platform for item in result["candidates"]] == ["tieba"]
    assert result["errors"] == [{"platform": "reddit",
                                 "error_class": "NEED_CREDENTIAL",
                                 "detail": "缺少 reddit 的登录态"}]
