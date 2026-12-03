"""阶段 H（v0.3.0 卡 3-C）离线契约：闲鱼（登录态浏览器桥）。

全部打桩在桥层：用临时 Python 驱动冒充桥命令，不触网、不启动浏览器。契约重点是
「价格只透传原样文本」「登录墙 / 风控判对错误类」「搜索卡的溯源参数不进候选地址」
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


# ---------------------------------------------------------------- 闲鱼：URL 判定


@pytest.mark.parametrize("value", [
    "https://www.goofish.com/item?id=1094421516481",
    "https://www.goofish.com/item?id=1094421516481&categoryId=202036301",
    "https://goofish.com/item?id=123",
])
def test_xianyu_item_urls_are_recognised(value):
    from air.fetch import xianyu

    assert xianyu.kind_for_xianyu(value) == "item"
    assert xianyu.item_id_for_xianyu(value) is not None


@pytest.mark.parametrize("value", [
    "https://www.goofish.com/search?q=虚拟资料",
    "https://www.goofish.com/",
    "https://www.goofish.com/personal",
    "https://example.com/item?id=1",
    "https://www.goofish.com/item",
    "",
])
def test_xianyu_non_item_urls_are_rejected(value):
    from air.fetch import xianyu

    assert xianyu.kind_for_xianyu(value) is None


def test_xianyu_item_url_is_built_from_id():
    from air.fetch import xianyu

    assert xianyu.item_url("1094421516481") == "https://www.goofish.com/item?id=1094421516481"


def test_xianyu_search_url_encodes_query():
    from air.fetch import xianyu

    assert xianyu.search_url("虚拟资料").endswith("q=%E8%99%9A%E6%8B%9F%E8%B5%84%E6%96%99")


# ---------------------------------------------------------------- 闲鱼：商品详情


_XIANYU_ITEM_PAYLOAD = {
    "title": "【拍下秒发】26年12月闲鱼卖虚拟资料打法",
    "price": "0.10",
    "price_text": "¥ 0.10",
    "direct_buy_text": "直接买 ￥1.00",
    "description": "在闲鱼上卖虚拟产品有很多优势：种类多，需求广；成本低。",
    "seller": {"nick": "左海风趣爱",
               "labels": ["广州", "来闲鱼7年", "卖出7656件宝贝", "好评率98%"]},
    "wanted": "686",
    "views": "7949",
    "services": ["服务:包更新 包售后 放心用"],
    "final_url": "https://www.goofish.com/item?id=1094421516481",
    "on_item_page": True,
    "login_required": False,
    "challenge": False,
    "blocked": False,
    "truncated": False,
    "complete": True,
}


def test_xianyu_item_reads_raw_price_and_text(tmp_path):
    from air.fetch import xianyu

    result = xianyu.fetch_xianyu_item(
        "https://www.goofish.com/item?id=1094421516481",
        _command(tmp_path, _XIANYU_ITEM_PAYLOAD))

    assert result["kind"] == "item"
    assert result["item_id"] == "1094421516481"
    # 价格必须是页面原样文本：不换算成元、不四舍五入、不猜区间
    assert result["price"] == "0.10"
    assert result["price_text"] == "¥ 0.10"
    assert result["price_available"] is True
    assert result["price_source"] == "dom"
    assert result["direct_buy_text"] == "直接买 ￥1.00"
    assert result["seller"] == _XIANYU_ITEM_PAYLOAD["seller"]
    assert result["wanted"] == "686"
    assert result["views"] == "7949"
    assert result["services"] == ["服务:包更新 包售后 放心用"]
    assert result["text_source"] == "dom"
    for needle in ("闲鱼卖虚拟资料打法", "价格：¥ 0.10", "直接买 ￥1.00", "卖家：左海风趣爱",
                   "686人想要", "商品描述：", "种类多，需求广"):
        assert needle in result["text"]
    assert result["text"].startswith("【拍下秒发】")


def test_xianyu_item_without_price_reports_unavailable(tmp_path):
    from air.fetch import xianyu

    payload = dict(_XIANYU_ITEM_PAYLOAD, price="", price_text="", direct_buy_text="")
    result = xianyu.fetch_xianyu_item(
        "https://www.goofish.com/item?id=1", _command(tmp_path, payload))

    assert result["price"] is None
    assert result["price_available"] is False
    assert result["price_source"] == "unavailable"
    assert "价格：" not in result["text"]


def test_xianyu_item_without_content_is_empty_result(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import xianyu

    payload = dict(_XIANYU_ITEM_PAYLOAD, title="", description="")
    with pytest.raises(xianyu.XianyuError) as excinfo:
        xianyu.fetch_xianyu_item(
            "https://www.goofish.com/item?id=1", _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_xianyu_challenge_page_is_platform_blocked(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import xianyu

    payload = dict(_XIANYU_ITEM_PAYLOAD, challenge=True)
    with pytest.raises(xianyu.XianyuError) as excinfo:
        xianyu.fetch_xianyu_item(
            "https://www.goofish.com/item?id=1", _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value
    assert "未做任何绕过尝试" in str(excinfo.value)


def test_xianyu_login_wall_is_need_credential(tmp_path):
    """游客态详情页「网络不见了」——按登录墙处理，不拿空正文冒充「下架」。"""
    from air.errors import ErrorClass
    from air.fetch import xianyu

    payload = dict(_XIANYU_ITEM_PAYLOAD, title="", description="", login_required=True)
    with pytest.raises(xianyu.XianyuError) as excinfo:
        xianyu.fetch_xianyu_item(
            "https://www.goofish.com/item?id=1", _command(tmp_path, payload))
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "air login xianyu" in str(excinfo.value)


def test_xianyu_bridge_error_class_passes_through(tmp_path):
    from air.errors import ErrorClass
    from air.fetch import xianyu

    payload = {"error_class": "NEED_CONFIG", "reason": "bridge_unavailable"}
    with pytest.raises(xianyu.XianyuError) as excinfo:
        xianyu.fetch_xianyu_item(
            "https://www.goofish.com/item?id=1",
            _command(tmp_path, payload, exit_code=2))
    assert excinfo.value.error_class == ErrorClass.NEED_CONFIG.value


def test_xianyu_bad_url_is_input_error():
    from air.errors import ErrorClass
    from air.fetch import xianyu

    with pytest.raises(xianyu.XianyuError) as excinfo:
        xianyu.fetch_xianyu_item("https://www.goofish.com/search?q=x", {})
    assert excinfo.value.error_class == ErrorClass.INPUT_ERROR.value


# ---------------------------------------------------------------- 闲鱼：搜索


_XIANYU_SEARCH_PAYLOAD = {
    "results": [
        {"url": "https://www.goofish.com/item?id=1070044997946&categoryId=202036301",
         "title": "2025秋沪教牛津版八上英语资料包【秒发】",
         "price": "¥1.10", "price_block": "¥ 1 .10 566人想要",
         "wanted": "566", "seller_block": "辽宁 发货极快"},
        {"url": "https://www.goofish.com/item?id=1069989582649",
         "title": "2027最新党史考点+刷题740题",
         "price": "¥1", "price_block": "¥ 1 159人想要",
         "wanted": "159", "seller_block": "广东 卖家信用极好"},
        # 没有可用 id 的卡片：绝不拼一个猜的详情地址
        {"url": "https://www.goofish.com/search?q=x", "title": "某条非商品链接",
         "price": "", "wanted": "", "seller_block": ""},
    ],
    "final_url": "https://www.goofish.com/search?q=虚拟资料",
    "card_count": 30,
    "login_required": False,
    "challenge": False,
    "blocked": False,
    "truncated": False,
    "complete": True,
}


def test_xianyu_search_maps_cards_and_keeps_raw_price(monkeypatch):
    from air.fetch import xianyu

    monkeypatch.setattr(xianyu, "run_bridge", _fake_bridge(_XIANYU_SEARCH_PAYLOAD))
    monkeypatch.setattr(xianyu, "_command", lambda params: ["fake-bridge"])
    from air.discover import x_timeline
    x_timeline._limiters.clear()

    kept, dropped, channel = xianyu.search_xianyu("虚拟资料", 5)

    assert channel == xianyu.CHANNEL_SEARCH
    assert len(kept) == 2
    # 结果卡里的溯源参数（categoryId）不进候选地址
    assert kept[0].url == "https://www.goofish.com/item?id=1070044997946"
    assert kept[0].platform == "xianyu"
    assert kept[0].metrics["price"] == "¥1.10"
    assert kept[0].metrics["price_available"] is True
    assert kept[0].metrics["wanted"] == "566"
    assert kept[0].author == "辽宁 发货极快"
    assert kept[0].fetchability == "ok"
    assert dropped == {}


def test_xianyu_search_empty_results_is_empty_result(monkeypatch):
    from air.errors import ErrorClass
    from air.fetch import xianyu
    from air.registry import AllChannelsFailed

    payload = dict(_XIANYU_SEARCH_PAYLOAD, results=[], card_count=0)
    monkeypatch.setattr(xianyu, "run_bridge", _fake_bridge(payload))
    monkeypatch.setattr(xianyu, "_command", lambda params: ["fake-bridge"])
    from air.discover import x_timeline
    x_timeline._limiters.clear()

    with pytest.raises(AllChannelsFailed) as excinfo:
        xianyu.search_xianyu("zqzqzq", 3)
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


# ---------------------------------------------------------------- 注册表 / 接线

H_CHANNELS = {
    "search_xianyu": ("xianyu_search_browser", "browser_login"),
    "fetch_xianyu_item": ("xianyu_item_browser", "browser_login"),
}


def test_h_registry_channels_probe_the_login_state():
    """两条通道的探针是 browser_login：登录态才是它们的前提，不能只验桥。"""
    from air.adapters import PROBES
    from air.registry import load_registry

    registry = load_registry()
    for action, (channel_id, probe) in H_CHANNELS.items():
        entry = registry["actions"][action]
        assert entry["kind"] in {"discover", "fetch"}
        channel = entry["channels"][0]
        assert channel["id"] == channel_id
        assert channel["probe"] == probe
        assert probe != "none"
        assert probe in PROBES
        params = channel["params"]
        assert params["command_env"].startswith("AIR_BROWSER_CMD_XIANYU_")
        assert params["fallback_command_env"] == "AIR_BROWSER_CMD"
        assert params["login_platform"] == "xianyu"


def test_h_platform_fetch_marks_xianyu_fetchable():
    from air.fetchability import platform_fetchability
    from air.registry import load_registry

    registry = load_registry()["platform_fetch"]
    assert registry["xianyu"]["fetchable"] is True
    assert registry["xianyu"]["channel"] == "xianyu_item_browser"
    assert platform_fetchability("xianyu") == "ok"


def test_h_pipeline_routes_and_discovery_registry():
    from air.pipeline import FETCH_ROUTES, _DISCOVERY_REGISTRY, _DISCOVER_ACTIONS

    routes = {route["kind"]: route for route in FETCH_ROUTES}
    assert "xianyu" in routes
    assert routes["xianyu"]["raw_value"] is True
    assert "xianyu" in _DISCOVERY_REGISTRY
    assert _DISCOVER_ACTIONS["xianyu"] == "search_xianyu"


def test_h_fetch_routes_match_real_urls():
    from air.pipeline import FETCH_ROUTES

    url = "https://www.goofish.com/item?id=1094421516481&categoryId=202036301"
    assert next(route["kind"] for route in FETCH_ROUTES if route["matches"](url)) == "xianyu"
    # 搜索页不落进商品详情路由
    assert "xianyu" != next(
        route["kind"] for route in FETCH_ROUTES
        if route["matches"]("https://www.goofish.com/search?q=x"))


def test_h_cli_exposes_discover_and_pipeline_platforms():
    from air.__main__ import build_parser

    parser = build_parser()
    args = parser.parse_args(["discover", "xianyu", "--query", "x", "--limit", "2"])
    assert args.platform == "xianyu"
    args = parser.parse_args(["pipeline", "--source", "xianyu", "--query", "x"])
    assert args.source == "xianyu"


def test_h_fetch_candidate_dispatches_xianyu(monkeypatch):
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
        platform="xianyu", title="t", url="https://www.goofish.com/item?id=1",
        canonical_url="https://www.goofish.com/item?id=1", author="", published_at=None,
        metrics=None, fetchability="ok", source_channel="c",
        discovered_at="2026-12-04", query="q")

    result = pipeline.fetch_candidate(candidate)

    assert seen == ["fetch_xianyu_item"]
    assert result["channel"] == "xianyu_item_browser"
    assert result["text_source"] == "dom"
    assert result["title"] == "标题"


# ---------------------------------------------------------------- 登录判据


def test_xianyu_and_maimai_have_login_adapters():
    from air.browser.platforms import has_login_adapter, platform_spec

    for platform in ("xianyu", "maimai"):
        assert has_login_adapter(platform) is True
        spec = platform_spec(platform)
        # 正信号必须是非空的组合；负信号（login_form）不能进 login_signals，
        # 否则游客态页面永远「已登录」。
        assert spec.login_signals
        assert "login_form" not in spec.login_signals
        assert "login_form" in spec.detect_js


def test_xianyu_aliases_normalise():
    from air.browser.platforms import normalize_platform

    assert normalize_platform("goofish") == "xianyu"
    assert normalize_platform("闲鱼") is None  # 中文名不认，别猜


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
