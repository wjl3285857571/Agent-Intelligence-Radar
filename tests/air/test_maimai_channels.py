"""阶段 I（2026-12-04）离线契约：脉脉职言（登录态浏览器桥）。

全部打桩在桥层：用临时 Python 驱动冒充桥命令，不触网、不启动浏览器。契约重点：
「搜索结果的详情地址只能来自页面自己的跳转结果」「详情缺 egid 就是结构化未取到」
「作者 / 时间 / 圈子 / 话题只透传页面原样文本」「风控 / 登录墙判对错误类」
「通道探针是 browser_login（登录态是这两条通道的前提）」。
"""

import json
import sys

import pytest

FAST = {"min_interval_ms": 0, "timeout_s": 15}


def _command(tmp_path, payload, exit_code=0, name="driver"):
    driver = tmp_path / f"{name}.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(json.dumps(payload, ensure_ascii=False))})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return {"command": [sys.executable, str(driver)], **FAST}


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


# ---------------------------------------------------------------- 脉脉：URL 判定


@pytest.mark.parametrize("value", [
    "https://maimai.cn/web/gossip_detail?gid=37424807&egid=2bc362c9bed540589cdc82d9831bf66d",
    "https://maimai.cn/community/gossip-detail/37424807?gid=37424807&egid=2bc362c9",
])
def test_maimai_detail_urls_are_recognised(value):
    from air.fetch import maimai

    assert maimai.kind_for_maimai(value) == "post"
    assert maimai.gossip_id(value) == "37424807"


@pytest.mark.parametrize("value", [
    "https://maimai.cn/web/search_center?type=gossip&query=x&highlight=true",
    "https://maimai.cn/",
    "https://maimai.cn/community/home/recommended",
    "https://example.com/web/gossip_detail?gid=1&egid=2",
    "",
])
def test_maimai_non_detail_urls_are_rejected(value):
    from air.fetch import maimai

    assert maimai.kind_for_maimai(value) is None


def test_maimai_search_url_uses_gossip_route_and_encodes_query():
    from air.fetch import maimai

    url = maimai.search_url("腾讯")
    assert url.startswith("https://maimai.cn/web/search_center?type=gossip")
    assert "query=%E8%85%BE%E8%AE%AF" in url
    assert "highlight=true" in url


# ---------------------------------------------------------------- 脉脉：详情读取


_MAIMAI_POST_PAYLOAD = {
    "found": True,
    "author": "锦秋家园2012",
    "published_at": "08-16",
    "circle": "来自 腾讯同事圈·前同事，作者已设置圈外可见",
    "topics": ["沟通互助区"],
    "body": "腾讯T12 一般rsu占比多少？听说腾讯rsu 三年后可能不增发，有过来人分享一下吗？",
    "body_len": 43,
    "metrics_raw": "6 2 32 7",
    "final_url": "https://maimai.cn/community/gossip-detail/37424807?gid=37424807&egid=2bc362c9",
    "login_required": False,
    "challenge": False,
    "blocked": False,
    "complete": True,
}

_DETAIL_URL = ("https://maimai.cn/web/gossip_detail?gid=37424807"
               "&egid=2bc362c9bed540589cdc82d9831bf66d")


def test_maimai_post_reads_dom_fields_verbatim(tmp_path):
    from air.fetch import maimai

    result = maimai.fetch_maimai_post(_DETAIL_URL, _command(tmp_path, _MAIMAI_POST_PAYLOAD))

    assert result["kind"] == "post"
    assert result["gid"] == "37424807"
    assert result["author"] == "锦秋家园2012"
    # 页面只给 MM-DD：原样保留，不补年份
    assert result["published_at"] == "08-16"
    assert result["circle"].startswith("来自 腾讯同事圈")
    assert result["topics"] == ["沟通互助区"]
    assert result["metrics_raw"] == "6 2 32 7"
    assert result["text_source"] == "dom"
    assert result["title"] == "腾讯T12 一般rsu占比多少？听说腾讯rsu 三年后可能不增发，有过来人分享一下吗？"
    for needle in ("作者：锦秋家园2012", "时间：08-16", "圈子：来自 腾讯同事圈",
                   "话题：沟通互助区", "正文：", "rsu占比多少"):
        assert needle in result["text"]
    # 互动数字映射不出来：只透传原文，不编「赞 / 评论」字段
    assert "赞" not in result["text"]
    assert "互动（页面原样数字，未映射）：6 2 32 7" in result["text"]


def test_maimai_post_without_egid_is_structured_input_error():
    """实测只有带 egid 的地址渲染正文；缺 egid 就如实报未取到，不手拼地址。"""
    from air.errors import ErrorClass
    from air.fetch import maimai

    with pytest.raises(maimai.MaimaiError) as excinfo:
        maimai.fetch_maimai_post("https://maimai.cn/community/gossip-detail/37424807", {})
    assert excinfo.value.error_class == ErrorClass.INPUT_ERROR.value
    assert "egid" in str(excinfo.value)


def test_maimai_post_without_rendered_content_is_empty_result(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import maimai

    payload = dict(_MAIMAI_POST_PAYLOAD, found=False)
    with pytest.raises(maimai.MaimaiError) as excinfo:
        maimai.fetch_maimai_post(_DETAIL_URL, _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_maimai_post_without_body_is_empty_result(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import maimai

    payload = dict(_MAIMAI_POST_PAYLOAD, body="", body_len=0)
    with pytest.raises(maimai.MaimaiError) as excinfo:
        maimai.fetch_maimai_post(_DETAIL_URL, _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_maimai_challenge_page_is_platform_blocked(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import maimai

    payload = dict(_MAIMAI_POST_PAYLOAD, challenge=True)
    with pytest.raises(maimai.MaimaiError) as excinfo:
        maimai.fetch_maimai_post(_DETAIL_URL, _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value
    assert "未做任何绕过尝试" in str(excinfo.value)


def test_maimai_login_wall_is_need_credential(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import maimai

    payload = dict(_MAIMAI_POST_PAYLOAD, found=False, login_required=True)
    with pytest.raises(maimai.MaimaiError) as excinfo:
        maimai.fetch_maimai_post(_DETAIL_URL, _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "air login maimai" in str(excinfo.value)


def test_maimai_bridge_error_class_passes_through(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import maimai

    payload = {"error_class": "NEED_CONFIG", "reason": "bridge_unavailable"}
    with pytest.raises(maimai.MaimaiError) as excinfo:
        maimai.fetch_maimai_post(_DETAIL_URL, _command(tmp_path, payload, exit_code=2))
    assert excinfo.value.error_class == ErrorClass.NEED_CONFIG.value


# ---------------------------------------------------------------- 脉脉：搜索


_MAIMAI_SEARCH_PAYLOAD = {
    "results": [
        {"url": "/web/gossip_detail?gid=37424807&egid=abc",
         "author": "锦秋家园2012", "preview": "腾讯T12 一般rsu占比多少？听说腾讯rsu 三年后可能不增发",
         "likes": "7", "comments": "32", "counts_raw": "7 赞 32 评论"},
        # 页面没给出详情地址的条目（桥会丢弃）：这里不该出现；出现也不拼地址
        {"url": "", "author": "某人", "preview": "没有地址的卡", "likes": "", "comments": ""},
    ],
    "final_url": "https://maimai.cn/web/search_center?type=gossip&query=x",
    "item_count": 19,
    "login_required": False,
    "challenge": False,
    "blocked": False,
    "truncated": True,
    "complete": True,
}


def test_maimai_search_maps_cards_and_keeps_page_url(monkeypatch):
    from air.fetch import maimai

    monkeypatch.setattr(maimai, "run_bridge", _fake_bridge(_MAIMAI_SEARCH_PAYLOAD))
    monkeypatch.setattr(maimai, "_command", lambda params: ["fake-bridge"])

    kept, dropped, channel = maimai.search_maimai("腾讯", 5)

    assert channel == maimai.CHANNEL_SEARCH
    assert len(kept) == 1  # 没地址的卡被丢弃
    assert kept[0].platform == "maimai"
    # 页面给的是站内相对路径：候选里补成绝对地址（不手拼参数，只补 host）
    assert kept[0].url == "https://maimai.cn/web/gossip_detail?gid=37424807&egid=abc"
    # 「发布者:」前缀是页面文案，候选作者去掉它
    assert kept[0].author == "锦秋家园2012"
    assert kept[0].title.startswith("腾讯T12")
    assert kept[0].metrics["likes"] == "7"
    assert kept[0].metrics["comments"] == "32"
    assert kept[0].metrics["counts_text"] == "7 赞 32 评论"
    # 搜索卡不显示时间：不编发布时间
    assert kept[0].published_at is None


def test_maimai_search_login_wall_stops_before_returning_any_rows(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch import maimai
    from air.registry import AllChannelsFailed

    payload = dict(_MAIMAI_SEARCH_PAYLOAD, login_required=True)
    monkeypatch.setattr(maimai, "run_bridge", _fake_bridge(payload))
    monkeypatch.setattr(maimai, "_command", lambda params: ["fake-bridge"])
    with pytest.raises(AllChannelsFailed) as excinfo:
        maimai.search_maimai("离线测试", 1)
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert len(excinfo.value.attempts) == 1


def test_maimai_search_empty_results_is_empty_result(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch import maimai
    from air.registry import AllChannelsFailed

    payload = dict(_MAIMAI_SEARCH_PAYLOAD, results=[], item_count=0)
    monkeypatch.setattr(maimai, "run_bridge", _fake_bridge(payload))
    monkeypatch.setattr(maimai, "_command", lambda params: ["fake-bridge"])

    with pytest.raises(AllChannelsFailed) as excinfo:
        maimai.search_maimai("zqzqzq", 3)
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


# ---------------------------------------------------------------- 注册表 / 接线

I_CHANNELS = {
    "search_maimai": ("maimai_search_browser", "browser_login"),
    "fetch_maimai_post": ("maimai_post_browser", "browser_login"),
}


def test_i_registry_channels_probe_the_login_state():
    """两条通道的探针是 browser_login：登录态才是它们的前提，不能只验桥。"""
    from air.adapters import PROBES
    from air.registry import load_registry

    registry = load_registry()
    for action, (channel_id, probe) in I_CHANNELS.items():
        entry = registry["actions"][action]
        assert entry["kind"] in {"discover", "fetch"}
        channel = entry["channels"][0]
        assert channel["id"] == channel_id
        assert channel["probe"] == probe
        assert probe != "none"
        assert probe in PROBES
        params = channel["params"]
        assert params["command_env"].startswith("AIR_BROWSER_CMD_MAIMAI_")
        assert params["fallback_command_env"] == "AIR_BROWSER_CMD"
        assert params["login_platform"] == "maimai"


def test_i_platform_fetch_marks_maimai_fetchable():
    from air.fetchability import platform_fetchability
    from air.registry import load_registry

    registry = load_registry()["platform_fetch"]
    assert registry["maimai"]["fetchable"] is True
    assert registry["maimai"]["channel"] == "maimai_post_browser"
    assert platform_fetchability("maimai") == "ok"


def test_i_pipeline_routes_and_discovery_registry():
    from air.pipeline import FETCH_ROUTES, _DISCOVERY_REGISTRY, _DISCOVER_ACTIONS

    routes = {route["kind"]: route for route in FETCH_ROUTES}
    assert "maimai" in routes
    assert routes["maimai"]["raw_value"] is True
    assert "maimai" in _DISCOVERY_REGISTRY
    assert _DISCOVER_ACTIONS["maimai"] == "search_maimai"


def test_i_fetch_routes_match_real_urls():
    from air.pipeline import FETCH_ROUTES

    assert next(route["kind"] for route in FETCH_ROUTES
                if route["matches"](_DETAIL_URL)) == "maimai"
    # 搜索页不落进详情路由
    assert "maimai" != next(
        route["kind"] for route in FETCH_ROUTES
        if route["matches"]("https://maimai.cn/web/search_center?type=gossip&query=x"))


def test_i_cli_exposes_discover_and_pipeline_platforms():
    from air.__main__ import build_parser

    parser = build_parser()
    args = parser.parse_args(["discover", "maimai", "--query", "x", "--limit", "2"])
    assert args.platform == "maimai"
    args = parser.parse_args(["pipeline", "--source", "maimai", "--query", "x"])
    assert args.source == "maimai"


def test_i_fetch_candidate_dispatches_maimai(monkeypatch):
    from air import pipeline
    from air.models import Candidate, FetchOutcome

    seen = []

    def fake_run_chain(action, callables, *, health=None, now=None, channel_ids=None):
        seen.append(action)
        channel_id = next(iter(callables))
        value = {"text": "正文", "complete": True, "title": "标题", "text_source": "dom"}
        return FetchOutcome(action, value, [], channel_id)

    monkeypatch.setattr(pipeline, "run_chain", fake_run_chain)
    candidate = Candidate(
        platform="maimai", title="t", url=_DETAIL_URL,
        canonical_url=_DETAIL_URL, author="", published_at=None,
        metrics=None, fetchability="ok", source_channel="c",
        discovered_at="2026-12-04", query="q")

    result = pipeline.fetch_candidate(candidate)

    assert seen == ["fetch_maimai_post"]
    assert result["channel"] == "maimai_post_browser"
    assert result["text_source"] == "dom"
    assert result["title"] == "标题"


# ---------------------------------------------------------------- 登录判据


def test_maimai_login_spec_uses_viewer_name_marker():
    """登录态在营销首页靠账号名 span[class*=viewerName] 判定（2026-12-04 实测）。"""
    from air.browser.platforms import platform_spec

    spec = platform_spec("maimai")
    assert "viewerName" in spec.detect_js
    assert "login_form" in spec.detect_js
    assert "login_form" not in spec.login_signals
    # 登录后 app 页面顶部才有「打开用户菜单 / 发动态」
    assert "打开用户菜单" in spec.detect_js


# ---------------------------------------------------------------- 打桩工具


class _FakeResult:
    def __init__(self, payload):
        self.returncode = 0
        self.payload = payload
        self.login_required = bool(payload.get("login_required"))
        self.truncated = bool(payload.get("truncated"))
        self.complete = bool(payload.get("complete", True))
        self.elapsed_ms = 0


def _fake_bridge(payload):
    def run_bridge(command, url, *, timeout, timeout_reason, error):
        return _FakeResult(payload)

    return run_bridge
