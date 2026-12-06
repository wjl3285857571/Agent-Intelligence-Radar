"""快手发现类通道（search / hot）的离线用例。

全部离线：桥命令用假 driver 顶替，不发任何真实请求。真实样本实跑记录见
``docs/evidence/kuaishou-*.json`` 与 ``docs/channel-status.md`` §J。
"""

import json

import pytest

from air.errors import ErrorClass
from air.registry import AllChannelsFailed, load_registry

VIDEO_URL = "https://www.kuaishou.com/short-video/3xrw95rkncnshkg"
PROFILE_URL = "https://www.kuaishou.com/profile/3x5dun6q86m358s"


def _driver(tmp_path, payload, exit_code=0):
    driver = tmp_path / "kuaishou_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(payload)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def _use(monkeypatch, driver):
    monkeypatch.setenv("AIR_BROWSER_CMD_KUAISHOU", f"{__import__('sys').executable} {driver}")


# ---------------------------------------------------------------- 注册表


def test_registry_declares_the_five_kuaishou_actions():
    registry = load_registry()
    expected = {
        "search_kuaishou": ("discover", "kuaishou_search"),
        "search_kuaishou_hot": ("discover", "kuaishou_hot"),
        "fetch_kuaishou_detail": ("fetch", "kuaishou_detail"),
        "fetch_kuaishou_comments": ("fetch", "kuaishou_comments"),
        "fetch_kuaishou_creator": ("fetch", "kuaishou_creator"),
    }
    for action, (kind, channel) in expected.items():
        declared = registry["actions"][action]
        assert declared["platform"] == "kuaishou"
        assert declared["kind"] == kind
        assert [item["id"] for item in declared["channels"]] == [channel]
        assert declared["channels"][0]["params"]["command_env"] == "AIR_BROWSER_CMD_KUAISHOU"


def test_kuaishou_is_a_fetchable_platform_in_the_registry():
    from air.fetchability import platform_fetchability

    assert platform_fetchability("kuaishou") == "ok"


# ---------------------------------------------------------------- URL 判定


def test_kind_for_input_recognises_kuaishou_video_urls_only():
    from air.fetch.kuaishou import kind_for_input, video_id

    assert kind_for_input(VIDEO_URL) == "detail"
    assert video_id(VIDEO_URL) == "3xrw95rkncnshkg"
    assert kind_for_input(PROFILE_URL) is None
    assert kind_for_input("https://www.kuaishou.com/brilliant") is None
    assert kind_for_input("") is None


# ---------------------------------------------------------------- 搜索


def test_search_raises_need_credential_on_the_guest_login_wall(monkeypatch, tmp_path):
    """游客态搜索页是登录墙：必须报 NEED_CREDENTIAL，不能返回空列表。"""
    from air.discover.kuaishou import search_kuaishou

    payload = {"results": [], "captured": 0, "login_required": True,
               "blocked": False, "complete": True, "truncated": False,
               "final_url": "https://www.kuaishou.com/search/video?searchKey=AI"}
    _use(monkeypatch, _driver(tmp_path, payload))
    # discover 类动作走 run_chain：通道错误统一包成 AllChannelsFailed，
    # 错误类挂在 .error_class 上（与 __main__ 的错误分支同一口径）。
    with pytest.raises(AllChannelsFailed) as excinfo:
        search_kuaishou("AI", 3)
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_search_returns_structured_candidates_when_the_bridge_has_rows(monkeypatch, tmp_path):
    from air.discover.kuaishou import search_kuaishou

    payload = {
        "results": [{"title": "AI 智能体实战", "url": VIDEO_URL, "author": "某作者",
                     "photo_id": "3xrw95rkncnshkg",
                     "cover": "https://p1.a.yximgs.com/cover.jpg",
                     "like_count": 1200, "view_count": 34000,
                     "published_at": "2026-12-01T00:00:00.000Z"}],
        "captured": 2, "login_required": False, "blocked": False,
        "complete": True, "truncated": False, "final_url": VIDEO_URL,
    }
    _use(monkeypatch, _driver(tmp_path, payload))
    candidates, dropped, channel = search_kuaishou("AI", 3)
    assert channel == "kuaishou_search"
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.platform == "kuaishou"
    assert candidate.title == "AI 智能体实战"
    assert candidate.author == "某作者"
    assert candidate.url == VIDEO_URL
    assert candidate.metrics == {"like_count": 1200, "view_count": 34000}
    assert candidate.fetchability == "ok"
    assert dropped == {}


def test_search_maps_a_risk_page_to_platform_blocked(monkeypatch, tmp_path):
    from air.discover.kuaishou import search_kuaishou

    payload = {"results": [], "captured": 0, "login_required": False, "blocked": True,
               "complete": True, "truncated": False, "final_url": ""}
    _use(monkeypatch, _driver(tmp_path, payload))
    with pytest.raises(AllChannelsFailed) as excinfo:
        search_kuaishou("AI", 3)
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


# ---------------------------------------------------------------- 热榜


def test_hot_returns_guest_reachable_rows(monkeypatch, tmp_path):
    from air.discover.kuaishou import discover_kuaishou_hot

    payload = {
        "results": [{"title": "北京下雪啦", "url": VIDEO_URL, "author": "义沉沉",
                     "photo_id": "3xrw95rkncnshkg", "cover": "https://p2.a.yximgs.com/c.jpg",
                     "like_count": 9782, "view_count": 149816, "published_at": None}],
        "captured": 8, "login_required": False, "blocked": False,
        "complete": True, "truncated": False,
        "final_url": "https://www.kuaishou.com/brilliant",
    }
    _use(monkeypatch, _driver(tmp_path, payload))
    candidates, _, channel = discover_kuaishou_hot(5)
    assert channel == "kuaishou_hot"
    assert candidates[0].title == "北京下雪啦"
    assert candidates[0].source_channel == "kuaishou_hot"

# ---------------------------------------------------------------- 缺配置


def test_missing_bridge_config_reports_need_config(monkeypatch):
    from air.discover.kuaishou import search_kuaishou

    for name in ("AIR_BROWSER_CMD_KUAISHOU", "AIR_BROWSER_CMD"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(AllChannelsFailed) as excinfo:
        search_kuaishou("AI", 3)
    assert excinfo.value.error_class == ErrorClass.NEED_CONFIG.value
