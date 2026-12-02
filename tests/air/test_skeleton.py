from pathlib import Path

import yaml


def test_air_exposes_version():
    import air

    assert air.__version__


def test_registry_declares_phase_one_actions():
    registry_path = Path(__file__).parents[2] / "air" / "registry.yaml"
    data = yaml.safe_load(registry_path.read_text(encoding="utf-8"))

    assert set(data["actions"]) == {
        "fetch_x_post", "fetch_subtitle", "transcribe_video", "read_web",
        "search_youtube", "search_bilibili", "fetch_feed", "search_x_timeline",
        "search_douyin", "search_xhs", "search_github",
        "fetch_podcast", "fetch_v2ex", "fetch_zhihu", "search_weibo",
        "search_x_topic", "fetch_douyin_detail", "check_x_credential",
        "fetch_weibo", "search_zhihu", "search_xueqiu", "search_reddit",
    }
    assert [channel["id"] for channel in data["actions"]["fetch_x_post"]["channels"]] == [
        "x_thread", "x_fxtwitter", "x_vxtwitter", "x_syndication", "x_browser",
    ]
