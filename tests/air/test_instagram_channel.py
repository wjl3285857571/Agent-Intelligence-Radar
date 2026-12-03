"""Instagram 公开页通道（阶段 C 上半）：离线契约。

桥命令换成临时 Python 驱动，不触网、不启动浏览器。
"""

import json
import sys

import pytest

from air.errors import ErrorClass
from air.fetch import instagram


def _command(tmp_path, payload, exit_code=0):
    driver = tmp_path / "instagram_driver.py"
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


@pytest.mark.parametrize("value,kind", [
    ("https://www.instagram.com/p/DgdB5BjNPp0/", "post"),
    ("https://www.instagram.com/instagram/p/DgdB5BjNPp0/", "post"),
    ("https://www.instagram.com/reel/C8xQ1abcdeF/", "post"),
    ("https://www.instagram.com/instagram/", "profile"),
    ("https://instagram.com/instagram", "profile"),
])
def test_instagram_urls_are_classified(value, kind):
    assert instagram.kind_for_instagram(value) == kind


@pytest.mark.parametrize("value", [
    "https://www.facebook.com/facebook/",
    "https://www.instagram.com/",
    "",
])
def test_non_page_urls_are_rejected(value):
    assert instagram.kind_for_instagram(value) is None


# --- 读帖子 / 主页 -----------------------------------------------------------


def test_post_payload_comes_back_with_metrics(tmp_path):
    payload = {"kind": "post", "text": "instagram\n1 天\nthe receipts are here…",
               "title": "Instagram",
               "description": "259K likes, 7,259 comments - instagram，December 2, 2026",
               "final_url": "https://www.instagram.com/instagram/p/DgdB5BjNPp0/",
               "login_required": False, "unavailable": False, "blocked": False,
               "truncated": False, "complete": True}
    result = instagram.fetch_instagram_page(
        "https://www.instagram.com/instagram/p/DgdB5BjNPp0/", _command(tmp_path, payload))
    assert result["kind"] == "post"
    assert "259K likes" in result["description"]
    assert result["text_source"] == "dom"


def test_profile_payload_is_classified_as_profile(tmp_path):
    payload = {"kind": "profile", "text": "instagram\n6.8亿粉丝\n简介",
               "title": "Instagram (@instagram)", "description": "684M 位粉丝",
               "final_url": "https://www.instagram.com/instagram/",
               "login_required": False, "unavailable": False, "blocked": False,
               "truncated": False, "complete": True}
    result = instagram.fetch_instagram_page(
        "https://www.instagram.com/instagram/", _command(tmp_path, payload))
    assert result["kind"] == "profile"


def test_login_wall_is_need_credential(tmp_path):
    payload = {"kind": "post", "text": "", "login_required": True,
               "unavailable": False, "blocked": False,
               "truncated": False, "complete": False}
    with pytest.raises(instagram.InstagramError) as caught:
        instagram.fetch_instagram_page(
            "https://www.instagram.com/instagram/p/1/", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "air login instagram" in str(caught.value)


def test_an_unavailable_post_is_not_reported_as_a_login_wall(tmp_path):
    payload = {"kind": "post", "text": "登录\nPost无法访问", "login_required": False,
               "unavailable": True, "blocked": False,
               "truncated": False, "complete": False}
    with pytest.raises(instagram.InstagramError) as caught:
        instagram.fetch_instagram_page(
            "https://www.instagram.com/p/C8xQ1abcdeF/", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_challenge_page_is_platform_blocked(tmp_path):
    payload = {"text": "", "login_required": False, "unavailable": False,
               "blocked": True, "truncated": False, "complete": False}
    with pytest.raises(instagram.InstagramError) as caught:
        instagram.fetch_instagram_page(
            "https://www.instagram.com/instagram/", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_incomplete_page_is_upstream_broken(tmp_path):
    payload = {"text": "partial", "login_required": False, "unavailable": False,
               "blocked": False, "truncated": True, "complete": False}
    with pytest.raises(instagram.InstagramError) as caught:
        instagram.fetch_instagram_page(
            "https://www.instagram.com/instagram/", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_empty_page_is_empty_result(tmp_path):
    payload = {"text": "", "login_required": False, "unavailable": False,
               "blocked": False, "truncated": False, "complete": True}
    with pytest.raises(instagram.InstagramError) as caught:
        instagram.fetch_instagram_page(
            "https://www.instagram.com/instagram/", _command(tmp_path, payload))
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_a_bridge_error_payload_keeps_its_class(tmp_path):
    payload = {"error_class": "NEED_CONFIG", "reason": "bridge_unavailable"}
    with pytest.raises(instagram.InstagramError) as caught:
        instagram.fetch_instagram_page(
            "https://www.instagram.com/instagram/", _command(tmp_path, payload, exit_code=2))
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value
