"""百度贴吧抓取通道（fetch_tieba_post / fetch_tieba_comments）的离线用例。

全部离线：桥命令用假 driver 顶替，不发任何真实请求。
"""

import json
import sys

import pytest

from air.errors import ErrorClass

POST_URL = "https://tieba.baidu.com/p/11253648576"
TID = "11253648576"


def _driver(tmp_path, payload, exit_code=0):
    driver = tmp_path / "tieba_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(payload)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def _use(monkeypatch, driver):
    monkeypatch.setenv("AIR_BROWSER_CMD_TIEBA", f"{sys.executable} {driver}")


def _page():
    """一页真实形状的 /c/f/pb/page_pc 载荷（字段取自 2026-12-06 实测）。"""
    return {
        "thread": {
            "id": int(TID),
            "title": "求三千元左右手机推荐",
            "reply_num": 37,
            "valid_post_num": 13,
            "create_time": 1796280763,
            "author": {"name": "混饭吃v个22"},
        },
        "forum": {"id": 153, "name": "手机"},
        "first_floor": {
            "id": 154208664785,
            "floor": 1,
            "author_id": 4409081948,
            "time": 1796280763,
            "title": "求三千元左右手机推荐",
            "content": [
                {"type": 0, "text": "我妈荣耀50Pro五年了，后置摄像坏了都舍不得换。"},
                {"type": 3, "origin_src": "https://tiebapic.baidu.com/forum/pic/item/a.jpg"},
            ],
        },
        "post_list": [
            {
                "id": 154208801740,
                "floor": 0,
                "author_id": 6318248981,
                "time": 1796283409,
                "agree": {"agree_num": 1},
                "content": [{"type": 0, "text": "超能版是游戏机"}],
                "sub_post_list": {"pid": 154208801740, "sub_post_list": [
                    {"id": 154208820494, "author_id": 4409081948, "time": 1796283764,
                     "content": [{"type": 0, "text": "好的谢谢"},
                                 {"type": 2, "c": "吐舌", "text": "image_emoticon3"}]},
                ]},
            },
            {
                "id": 154208918319,
                "floor": 0,
                "author_id": 999,
                "time": 1796283500,
                "agree": {"agree_num": 0},
                "content": [{"type": 0, "text": "红米看看"}],
                "sub_post_list": {"pid": 154208918319, "sub_post_list": []},
            },
        ],
        "user_list": [
            {"id": 4409081948, "name": "混饭吃v个22"},
            {"id": 6318248981, "name": "拆哪儿♤K"},
            {"id": 999, "name": "路过的吧友"},
        ],
    }


def _payload(pages=None, *, state=None, **top):
    """桥返回的一行 JSON；``top`` 覆盖顶层标志，``state`` 覆盖页面状态。"""
    page_state = {"final_url": POST_URL, "body_len": 1317, "login_wall": True, "risk": False}
    page_state.update(state or {})
    payload = {
        "pages": [_page()] if pages is None else pages,
        "captured": 1,
        "state": page_state,
        "blocked": False,
        "login_required": False,
        "complete": True,
        "truncated": False,
    }
    payload.update(top)
    return payload


# ---------------------------------------------------------------- URL 判定


def test_kind_for_input_recognises_tieba_post_urls_only():
    from air.fetch.tieba import kind_for_input, post_id

    assert kind_for_input(POST_URL) == "post"
    assert post_id(POST_URL + "?pn=1") == TID
    assert kind_for_input("https://tieba.baidu.com/f?kw=手机") is None
    assert kind_for_input("https://tieba.baidu.com/p/abc") is None
    assert kind_for_input("") is None


# ---------------------------------------------------------------- 详情


def test_detail_returns_title_text_images_and_floor_stats(monkeypatch, tmp_path):
    from air.fetch.tieba import fetch_tieba_post

    _use(monkeypatch, _driver(tmp_path, _payload()))
    result = fetch_tieba_post(POST_URL, {"timeout_s": 30})
    assert result["tid"] == TID
    assert result["title"] == "求三千元左右手机推荐"
    assert result["text_source"] == "first_floor"
    assert result["text"] == "我妈荣耀50Pro五年了，后置摄像坏了都舍不得换。"
    assert result["images"] == ["https://tiebapic.baidu.com/forum/pic/item/a.jpg"]
    assert result["author"] == "混饭吃v个22"
    assert result["forum"] == {"id": 153, "name": "手机"}
    assert result["reply_count"] == 37
    assert result["floor_count"] == 3  # 首楼 + 2 条回复
    assert result["created_at"] == "2026-12-03T06:52:43Z"
    assert result["meta"]["text_len"] == len(result["text"])


def test_detail_flags_the_guest_login_limit_instead_of_pretending_it_is_complete(
        monkeypatch, tmp_path):
    """实测 37 回复只给 13 楼：login_limited 必须为 True。"""
    from air.fetch.tieba import fetch_tieba_post

    _use(monkeypatch, _driver(tmp_path, _payload()))
    result = fetch_tieba_post(POST_URL, {})
    assert result["login_limited"] is True
    assert result["visible_post_num"] == 13
    assert result["reply_count"] == 37


def test_a_fully_loaded_thread_is_not_flagged_as_login_limited(monkeypatch, tmp_path):
    """回复数与楼层数对得上时 login_limited 必须是 False（别把完整帖说成被折叠）。"""
    from air.fetch.tieba import fetch_tieba_post

    page = _page()
    page["thread"]["reply_num"] = 2  # 首楼之外正好 2 条回复
    _use(monkeypatch, _driver(tmp_path, _payload(pages=[page], state={"login_wall": False})))
    result = fetch_tieba_post(POST_URL, {})
    assert result["floor_count"] == 3
    assert result["login_limited"] is False


def test_login_limited_falls_back_to_the_page_hint_without_a_reply_count(
        monkeypatch, tmp_path):
    from air.fetch.tieba import fetch_tieba_post

    page = _page()
    page["thread"].pop("reply_num")
    _use(monkeypatch, _driver(tmp_path, _payload(pages=[page])))
    result = fetch_tieba_post(POST_URL, {})
    assert result["login_limited"] is True


def test_detail_without_first_floor_text_is_empty_result(monkeypatch, tmp_path):
    from air.fetch.tieba import TiebaFetchError, fetch_tieba_post

    page = _page()
    page["first_floor"] = {"content": []}
    page["thread"]["title"] = ""
    _use(monkeypatch, _driver(tmp_path, _payload(pages=[page])))
    with pytest.raises(TiebaFetchError) as excinfo:
        fetch_tieba_post(POST_URL, {})
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_detail_rejects_a_non_post_url_before_touching_the_bridge():
    from air.fetch.tieba import TiebaFetchError, fetch_tieba_post

    with pytest.raises(TiebaFetchError) as excinfo:
        fetch_tieba_post("https://tieba.baidu.com/f?kw=手机", {})
    assert excinfo.value.error_class == ErrorClass.INPUT_ERROR.value


def test_detail_maps_a_risk_page_to_platform_blocked(monkeypatch, tmp_path):
    from air.fetch.tieba import TiebaFetchError, fetch_tieba_post

    payload = _payload(pages=[], blocked=True, complete=False, state={"risk": True})
    _use(monkeypatch, _driver(tmp_path, payload))
    with pytest.raises(TiebaFetchError) as excinfo:
        fetch_tieba_post(POST_URL, {})
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_detail_maps_a_login_wall_to_need_credential(monkeypatch, tmp_path):
    from air.fetch.tieba import TiebaFetchError, fetch_tieba_post

    payload = _payload(pages=[], login_required=True, complete=False)
    _use(monkeypatch, _driver(tmp_path, payload))
    with pytest.raises(TiebaFetchError) as excinfo:
        fetch_tieba_post(POST_URL, {})
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value


# ---------------------------------------------------------------- 评论


def test_comments_keep_root_floors_and_sub_floors(monkeypatch, tmp_path):
    from air.fetch.tieba import fetch_tieba_comments

    _use(monkeypatch, _driver(tmp_path, _payload()))
    result = fetch_tieba_comments(POST_URL, {})
    assert result["comment_count"] == 37
    assert result["meta"]["root_comments"] == 2
    first = result["comments"][0]
    assert first["comment_id"] == "154208801740"
    assert first["author"] == "拆哪儿♤K"
    assert first["content"] == "超能版是游戏机"
    assert first["like_count"] == 1
    assert first["published_at"] == "2026-12-03T07:36:49Z"
    sub = first["sub_comments"][0]
    assert sub["author"] == "混饭吃v个22"
    assert sub["content"] == "好的谢谢\n[吐舌]"
    assert result["sub_comment_count"] == 1
    assert result["sub_comments_available"] is True
    assert result["login_limited"] is True


def test_comments_mark_sub_comments_unavailable_when_the_page_gives_none(
        monkeypatch, tmp_path):
    from air.fetch.tieba import fetch_tieba_comments

    page = _page()
    for row in page["post_list"]:
        row["sub_post_list"] = {"pid": row["id"], "sub_post_list": []}
    _use(monkeypatch, _driver(tmp_path, _payload(pages=[page])))
    result = fetch_tieba_comments(POST_URL, {})
    assert result["sub_comments_available"] is False
    assert result["sub_comment_count"] == 0


def test_comments_without_any_floor_is_empty_result(monkeypatch, tmp_path):
    from air.fetch.tieba import TiebaFetchError, fetch_tieba_comments

    page = _page()
    page["post_list"] = []
    _use(monkeypatch, _driver(tmp_path, _payload(pages=[page], state={"login_wall": False})))
    with pytest.raises(TiebaFetchError) as excinfo:
        fetch_tieba_comments(POST_URL, {})
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_comments_with_nothing_visible_behind_a_login_wall_need_credential(
        monkeypatch, tmp_path):
    from air.fetch.tieba import TiebaFetchError, fetch_tieba_comments

    page = _page()
    page["post_list"] = []
    _use(monkeypatch, _driver(tmp_path, _payload(pages=[page])))
    with pytest.raises(TiebaFetchError) as excinfo:
        fetch_tieba_comments(POST_URL, {})
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert excinfo.value.reason == "login_required:tieba_comments"


def test_comments_merge_multiple_captured_pages_without_duplicates(monkeypatch, tmp_path):
    from air.fetch.tieba import fetch_tieba_comments

    page = _page()
    second = _page()
    second["post_list"] = [{
        "id": 154208999999, "floor": 0, "author_id": 999, "time": 1796283600,
        "agree": {"agree_num": 0}, "content": [{"type": 0, "text": "第三页的回复"}],
    }]
    _use(monkeypatch, _driver(tmp_path, _payload(pages=[page, second])))
    result = fetch_tieba_comments(POST_URL, {})
    assert result["meta"]["root_comments"] == 3
    assert [comment["content"] for comment in result["comments"]][-1] == "第三页的回复"


# ---------------------------------------------------------------- 内容块


def test_blocks_text_joins_text_and_marks_emoji():
    from air.fetch.tieba import blocks_text

    text, images = blocks_text([
        {"type": 0, "text": "第一行"},
        {"type": 2, "c": "偷笑", "text": "image_emoticon1"},
        {"type": 3, "origin_src": "https://x/a.jpg"},
        {"type": 0, "text": "第二行"},
    ])
    assert text == "第一行\n[偷笑]\n第二行"
    assert images == ["https://x/a.jpg"]
