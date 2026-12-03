"""Facebook 公开页通道（阶段 C 上半）：离线契约。

桥命令换成临时 Python 驱动，不触网、不启动浏览器。
"""

import json
import sys

import pytest

from air.errors import ErrorClass
from air.fetch import facebook


def _command(tmp_path, payload, exit_code=0):
    driver = tmp_path / "facebook_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(json.dumps(payload, ensure_ascii=False))})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return {"command": [sys.executable, str(driver)]}


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


# --- URL 判定 ---------------------------------------------------------------


@pytest.mark.parametrize("value", [
    "https://www.facebook.com/facebook/",
    "https://web.facebook.com/facebook",
    "https://m.facebook.com/facebook",
    "https://www.facebook.com/public/python",
])
def test_facebook_urls_are_recognised(value):
    assert facebook.kind_for_facebook(value) == "page"


@pytest.mark.parametrize("value", [
    "https://www.instagram.com/instagram/",
    "https://example.com/facebook",
    "",
])
def test_non_facebook_urls_are_rejected(value):
    assert facebook.kind_for_facebook(value) is None


def test_public_directory_url_encodes_the_query():
    assert facebook.search_url("python developer") == \
        "https://www.facebook.com/public/python%20developer"


# --- 读页面 -----------------------------------------------------------------


def test_page_text_comes_back_with_metadata(tmp_path):
    payload = {"text": "Facebook\n1.5 亿位粉丝\n最新帖子正文",
               "title": "Facebook", "final_url": "https://www.facebook.com/facebook/",
               "login_required": False, "blocked": False,
               "truncated": False, "complete": True}
    result = facebook.fetch_facebook_page(
        "https://www.facebook.com/facebook/", _command(tmp_path, payload))
    assert result["kind"] == "page"
    assert result["title"] == "Facebook"
    assert "最新帖子正文" in result["text"]
    assert result["text_source"] == "dom"


def test_login_wall_is_need_credential(tmp_path):
    payload = {"text": "", "final_url": "https://www.facebook.com/login",
               "login_required": True, "blocked": False,
               "truncated": False, "complete": False}
    with pytest.raises(facebook.FacebookError) as caught:
        facebook.fetch_facebook_page(
            "https://www.facebook.com/facebook/posts/1", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "air login facebook" in str(caught.value)


def test_challenge_page_is_platform_blocked(tmp_path):
    payload = {"text": "", "login_required": False, "blocked": True,
               "truncated": False, "complete": False}
    with pytest.raises(facebook.FacebookError) as caught:
        facebook.fetch_facebook_page(
            "https://www.facebook.com/facebook/", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_incomplete_page_is_upstream_broken(tmp_path):
    payload = {"text": "partial", "login_required": False, "blocked": False,
               "truncated": True, "complete": False}
    with pytest.raises(facebook.FacebookError) as caught:
        facebook.fetch_facebook_page(
            "https://www.facebook.com/facebook/", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_empty_page_is_empty_result(tmp_path):
    payload = {"text": "", "login_required": False, "blocked": False,
               "truncated": False, "complete": True}
    with pytest.raises(facebook.FacebookError) as caught:
        facebook.fetch_facebook_page(
            "https://www.facebook.com/facebook/", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_a_bridge_error_payload_keeps_its_class(tmp_path):
    payload = {"error_class": "NEED_CONFIG", "reason": "bridge_unavailable"}
    with pytest.raises(facebook.FacebookError) as caught:
        facebook.fetch_facebook_page(
            "https://www.facebook.com/facebook/", _command(tmp_path, payload, exit_code=2))
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value


# --- 公开目录搜索 -----------------------------------------------------------


def _set_search_command(monkeypatch, tmp_path, payload, exit_code=0):
    import shlex
    command = _command(tmp_path, payload, exit_code=exit_code)["command"]
    monkeypatch.setenv("AIR_BROWSER_CMD_FACEBOOK_SEARCH", shlex.join(command))


def test_search_maps_directory_rows_to_candidates(tmp_path, monkeypatch):
    from air.discover.facebook import search_facebook

    payload = {"results": [
        {"title": "Python Developer", "url": "https://www.facebook.com/python.395663", "author": ""},
        {"title": "Shamsiddin Daminov (Dev Python Developer)",
         "url": "https://www.facebook.com/people/Shamsiddin-Daminov/pfbid123/", "author": ""},
    ], "final_url": "https://www.facebook.com/public/python-developer",
        "login_required": False, "blocked": False,
        "truncated": False, "complete": True}
    _set_search_command(monkeypatch, tmp_path, payload)
    candidates, dropped, channel = search_facebook("python developer", 5)
    assert channel == "facebook_search_browser"
    assert dropped == {}
    assert [c.title for c in candidates] == [
        "Python Developer", "Shamsiddin Daminov (Dev Python Developer)"]
    assert candidates[0].platform == "facebook"
    assert candidates[0].canonical_url == "https://www.facebook.com/python.395663"


def test_search_login_wall_is_need_credential(tmp_path, monkeypatch):
    from air.discover.facebook import search_facebook
    from air.registry import AllChannelsFailed

    payload = {"results": [], "login_required": True, "blocked": False,
               "truncated": False, "complete": True}
    _set_search_command(monkeypatch, tmp_path, payload)
    with pytest.raises(AllChannelsFailed) as caught:
        search_facebook("python developer", 5)
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_search_empty_directory_is_empty_result(tmp_path, monkeypatch):
    from air.discover.facebook import search_facebook
    from air.registry import AllChannelsFailed

    payload = {"results": [], "login_required": False, "blocked": False,
               "truncated": False, "complete": True}
    _set_search_command(monkeypatch, tmp_path, payload)
    with pytest.raises(AllChannelsFailed) as caught:
        search_facebook("python developer", 5)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value
