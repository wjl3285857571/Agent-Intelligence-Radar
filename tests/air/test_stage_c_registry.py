"""阶段 C 上半（LinkedIn / Facebook / Instagram）：注册表与接线契约。

只读注册表 / 解析器，不触网。
"""

import pytest

from air.registry import load_registry


def test_the_five_actions_are_registered_with_real_probes():
    actions = load_registry()["actions"]
    expected = {
        "search_linkedin": ("linkedin", "discover", ["linkedin_jobs_http"]),
        "fetch_linkedin_job": ("linkedin", "fetch", ["linkedin_job_http"]),
        "search_facebook": ("facebook", "discover", ["facebook_search_browser"]),
        "fetch_facebook_page": ("facebook", "fetch", ["facebook_page_browser"]),
        "fetch_instagram_page": ("instagram", "fetch", ["instagram_page_browser"]),
    }
    for name, (platform, kind, channel_ids) in expected.items():
        action = actions[name]
        assert action["platform"] == platform
        assert action["kind"] == kind
        assert [channel["id"] for channel in action["channels"]] == channel_ids
        for channel in action["channels"]:
            # 每条通道都要有探针（air doctor 不允许 no_probe）。
            assert channel.get("probe") not in (None, "", "none")
            assert "needs" not in channel


def test_browser_channels_declare_their_command_env_and_fallback():
    actions = load_registry()["actions"]
    for name, env in (
        ("search_facebook", "AIR_BROWSER_CMD_FACEBOOK_SEARCH"),
        ("fetch_facebook_page", "AIR_BROWSER_CMD_FACEBOOK_PAGE"),
        ("fetch_instagram_page", "AIR_BROWSER_CMD_INSTAGRAM_PAGE"),
    ):
        params = actions[name]["channels"][0]["params"]
        assert params["command_env"] == env
        assert params["fallback_command_env"] == "AIR_BROWSER_CMD"
        # 游客态通道：不声明 login_platform，doctor 不会把它判成缺登录态。
        assert "login_platform" not in params


def test_instagram_has_no_search_action():
    """Instagram 没有公开搜索入口（tag 页 / topsearch 都是 404），不注册假通道。"""
    actions = load_registry()["actions"]
    assert "search_instagram" not in actions


def test_pipeline_wires_the_new_platforms_into_discovery_and_fetch():
    from air.pipeline import FETCH_ROUTES, _DISCOVER_ACTIONS, _DISCOVERY_REGISTRY

    assert "linkedin" in _DISCOVERY_REGISTRY
    assert "facebook" in _DISCOVERY_REGISTRY
    assert "instagram" not in _DISCOVERY_REGISTRY
    assert _DISCOVER_ACTIONS["linkedin"] == "search_linkedin"
    assert _DISCOVER_ACTIONS["facebook"] == "search_facebook"

    kinds = {route["kind"]: route["action"] for route in FETCH_ROUTES}
    assert kinds["linkedin"] == "fetch_linkedin_job"
    assert kinds["facebook"] == "fetch_facebook_page"
    assert kinds["instagram"] == "fetch_instagram_page"


@pytest.mark.parametrize("url,kind", [
    ("https://www.linkedin.com/jobs/view/4475356230", "linkedin"),
    ("https://www.facebook.com/facebook/", "facebook"),
    ("https://www.instagram.com/instagram/p/DgdB5BjNPp0/", "instagram"),
])
def test_fetch_routes_match_the_new_urls(url, kind):
    from air.pipeline import FETCH_ROUTES

    route = next(route for route in FETCH_ROUTES if route["matches"](url))
    assert route["kind"] == kind


def test_cli_exposes_discover_subcommands_for_linkedin_and_facebook():
    from air.__main__ import build_parser

    parser = build_parser()
    for platform in ("linkedin", "facebook"):
        args = parser.parse_args(["discover", platform, "--query", "python", "--limit", "3"])
        assert args.platform == platform


def test_browser_platform_table_covers_the_three_new_platforms():
    from air.browser import platforms

    for name in ("linkedin", "facebook", "instagram"):
        spec = platforms.PLATFORMS[name]
        assert spec.login_url.startswith("https://")
        assert spec.check_url.startswith("https://")
        assert spec.login_signals
        assert "return" in spec.detect_js
        # 判据不读 cookie：只读 DOM 标记。
        assert "document.cookie" not in spec.detect_js

    assert platforms.normalize_platform("fb") == "facebook"
    assert platforms.normalize_platform("ig") == "instagram"
    # 新增了检测判据，就不该再落到「确认模式」。
    assert "facebook" not in platforms.confirm_only_platforms()
    assert "instagram" not in platforms.confirm_only_platforms()
    assert "linkedin" not in platforms.confirm_only_platforms()


def test_login_targets_exist_for_the_three_new_platforms():
    from air.bridge.login import PLATFORM_URLS

    assert PLATFORM_URLS["linkedin"].startswith("https://www.linkedin.com/")
    assert PLATFORM_URLS["facebook"].startswith("https://www.facebook.com/")
    assert PLATFORM_URLS["instagram"].startswith("https://www.instagram.com/")
