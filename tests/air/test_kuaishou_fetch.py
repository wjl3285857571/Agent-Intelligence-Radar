"""快手抓取类通道（detail / comments / creator）的离线用例。

全部离线：桥命令用假 driver 顶替，不发任何真实请求。
"""

import json

import pytest

from air.errors import ErrorClass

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


# ---------------------------------------------------------------- 详情


def test_detail_returns_caption_and_media_direct_link(monkeypatch, tmp_path):
    from air.fetch.kuaishou import fetch_kuaishou_detail

    payload = {
        "text": "依旧花式大跳加猎奇玩法 #光遇物品动作玩法",
        "title": "依旧花式大跳加猎奇玩法 #光遇物品动作玩法",
        "author": "义沉沉", "photo_id": "3xrw95rkncnshkg",
        "media": {"video_urls": ["https://v1.kwaicdn.com/x.mp4"], "cover_urls": []},
        "statistics": {"like_count": 9782},
        "login_required": False, "blocked": False, "complete": True,
        "truncated": False, "captured": 5, "final_url": VIDEO_URL,
    }
    _use(monkeypatch, _driver(tmp_path, payload))
    result = fetch_kuaishou_detail(VIDEO_URL, {"timeout_s": 30})
    assert result["text_source"] == "detail_caption"
    assert result["author"] == "义沉沉"
    assert result["media"]["video_urls"] == ["https://v1.kwaicdn.com/x.mp4"]
    assert result["statistics"] == {"like_count": 9782}
    assert result["photo_id"] == "3xrw95rkncnshkg"
    assert result["meta"]["text_len"] == len(payload["text"])


def test_detail_empty_text_is_empty_result_not_a_blank_success(monkeypatch, tmp_path):
    from air.fetch.kuaishou import KuaishouFetchError, fetch_kuaishou_detail

    payload = {"text": "", "title": "", "author": "", "media": {}, "statistics": {},
               "login_required": False, "blocked": False, "complete": True,
               "truncated": False, "captured": 0, "final_url": VIDEO_URL}
    _use(monkeypatch, _driver(tmp_path, payload))
    with pytest.raises(KuaishouFetchError) as excinfo:
        fetch_kuaishou_detail(VIDEO_URL, {})
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_detail_login_wall_maps_to_need_credential(monkeypatch, tmp_path):
    from air.fetch.kuaishou import KuaishouFetchError, fetch_kuaishou_detail

    payload = {"text": "", "media": {}, "login_required": True, "blocked": False,
               "complete": True, "truncated": False, "captured": 0, "final_url": VIDEO_URL}
    _use(monkeypatch, _driver(tmp_path, payload))
    with pytest.raises(KuaishouFetchError) as excinfo:
        fetch_kuaishou_detail(VIDEO_URL, {})
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_detail_rejects_a_non_kuaishou_url_before_touching_the_bridge():
    from air.fetch.kuaishou import KuaishouFetchError, fetch_kuaishou_detail

    with pytest.raises(KuaishouFetchError) as excinfo:
        fetch_kuaishou_detail("https://www.kuaishou.com/brilliant", {})
    assert excinfo.value.error_class == ErrorClass.INPUT_ERROR.value


# ---------------------------------------------------------------- 评论


def test_comments_keep_root_comments_and_report_sub_comment_availability(monkeypatch, tmp_path):
    from air.fetch.kuaishou import fetch_kuaishou_comments

    payload = {
        "comments": [
            {"comment_id": "1", "author_id": "a1", "author": "幸福得意",
             "content": "这是动画还是动画片？", "timestamp": 1796502369430,
             "like_count": 0, "has_sub_comments": True,
             "sub_comments": [{"comment_id": "1-1", "author_id": "a2", "author": "回复者",
                               "content": "动画", "timestamp": 1796502370000, "like_count": 1}]},
            {"comment_id": "2", "author_id": "a3", "author": "小珑OVO", "content": "我学会了",
             "timestamp": 1795437330821, "like_count": 0, "has_sub_comments": False,
             "sub_comments": []},
        ],
        "comment_count": 312, "sub_comment_count": 1, "sub_comments_available": True,
        "login_required": False, "blocked": False, "complete": True,
        "truncated": False, "captured": 5, "final_url": VIDEO_URL,
    }
    _use(monkeypatch, _driver(tmp_path, payload))
    result = fetch_kuaishou_comments(VIDEO_URL, {})
    assert result["comment_count"] == 312
    assert result["meta"]["root_comments"] == 2
    assert result["comments"][0]["sub_comments"][0]["content"] == "动画"
    assert result["sub_comment_count"] == 1
    assert result["sub_comments_available"] is True


def test_comments_mark_sub_comments_unavailable_for_a_guest(monkeypatch, tmp_path):
    """游客态展开回复不发请求：如实标 sub_comments_available=False。"""
    from air.fetch.kuaishou import fetch_kuaishou_comments

    payload = {
        "comments": [{"comment_id": "1", "author_id": "a1", "author": "幸福得意",
                      "content": "好", "timestamp": 1, "like_count": 0,
                      "has_sub_comments": False, "sub_comments": []}],
        "comment_count": 312, "sub_comment_count": 0, "sub_comments_available": False,
        "login_required": False, "blocked": False, "complete": True,
        "truncated": False, "captured": 5, "final_url": VIDEO_URL,
    }
    _use(monkeypatch, _driver(tmp_path, payload))
    result = fetch_kuaishou_comments(VIDEO_URL, {})
    assert result["sub_comments_available"] is False
    assert result["sub_comment_count"] == 0


def test_comments_with_no_payload_at_all_is_empty_result(monkeypatch, tmp_path):
    from air.fetch.kuaishou import KuaishouFetchError, fetch_kuaishou_comments

    payload = {"comments": [], "login_required": False, "blocked": False,
               "complete": True, "truncated": False, "captured": 0, "final_url": VIDEO_URL}
    _use(monkeypatch, _driver(tmp_path, payload))
    with pytest.raises(KuaishouFetchError) as excinfo:
        fetch_kuaishou_comments(VIDEO_URL, {})
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


# ---------------------------------------------------------------- 创作者


def test_creator_header_parsing_handles_the_measured_guest_layout():
    from air.fetch.kuaishou import parse_creator_header

    text = ("义沉沉\n快手号：C7770006\n性别：\n极乐𝕔𝕝𝕦𝕓·等待你的加入\n"
            "商务合作：Aororas（唯一个）\n关注 35 粉丝 151万")
    header = parse_creator_header(text)
    assert header["name"] == "义沉沉"
    assert header["kuaishou_id"] == "C7770006"
    assert header["bio"].startswith("极乐")
    assert header["fan_count"] == 1510000


def test_creator_raises_need_credential_when_the_works_list_is_walled(monkeypatch, tmp_path):
    """游客态 profile 页只有头部：作品列表要登录 → NEED_CREDENTIAL，不返回空作品表。"""
    from air.fetch.kuaishou import KuaishouFetchError, fetch_kuaishou_creator

    payload = {
        "creator": {"id": "3x5dun6q86m358s", "name": "", "kuaishou_id": "", "bio": "",
                    "avatar": "", "fan_count": None, "photo_count": None,
                    "user_info_text": "义沉沉\n快手号：C7770006\n性别：\n极乐𝕔𝕝𝕦𝕓\n关注 35 粉丝 151万"},
        "results": [], "captured": 0, "login_required": True, "blocked": False,
        "complete": True, "truncated": False, "final_url": PROFILE_URL,
    }
    _use(monkeypatch, _driver(tmp_path, payload))
    with pytest.raises(KuaishouFetchError) as excinfo:
        fetch_kuaishou_creator(PROFILE_URL, {})
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert "header=义沉沉" in excinfo.value.reason


def test_creator_returns_works_when_the_bridge_has_them(monkeypatch, tmp_path):
    from air.fetch.kuaishou import fetch_kuaishou_creator

    payload = {
        "creator": {"id": "3x5dun6q86m358s", "name": "义沉沉", "kuaishou_id": "C7770006",
                    "bio": "", "avatar": "", "fan_count": 1510000,
                    "user_info_text": "义沉沉\n快手号：C7770006"},
        "results": [{"title": "依旧花式大跳", "url": VIDEO_URL, "author": "义沉沉",
                     "photo_id": "3xrw95rkncnshkg"}],
        "captured": 3, "login_required": False, "blocked": False,
        "complete": True, "truncated": False, "final_url": PROFILE_URL,
    }
    _use(monkeypatch, _driver(tmp_path, payload))
    result = fetch_kuaishou_creator(PROFILE_URL, {})
    assert result["creator"]["name"] == "义沉沉"
    assert result["creator"]["kuaishou_id"] == "C7770006"
    assert result["creator"]["fan_count"] == 1510000
    assert result["meta"]["works_count"] == 1
    assert result["works"][0]["url"] == VIDEO_URL


def test_creator_rejects_a_video_url_before_touching_the_bridge():
    from air.fetch.kuaishou import KuaishouFetchError, fetch_kuaishou_creator

    with pytest.raises(KuaishouFetchError) as excinfo:
        fetch_kuaishou_creator(VIDEO_URL, {})
    assert excinfo.value.error_class == ErrorClass.INPUT_ERROR.value
