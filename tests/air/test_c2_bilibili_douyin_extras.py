"""卡C-2：B站 / 抖音「两件套」（评论含二级 + 创作者主页）的离线契约测试。

全部离线：B站评论通道把 ``http_json`` 换成按 URL 分派的假实现；两条浏览器桥
通道用假 driver（子进程打印一行 JSON）顶替，不发真实请求。覆盖输入归一、
payload → 结果形状（含 ``login_limited`` 与两个计数）、风控/登录墙如实报错。
"""

import json
import shlex
import sys

import pytest

from air.errors import ErrorClass


def _driver(tmp_path, payload, name="bridge_driver.py", exit_code=0):
    driver = tmp_path / name
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(payload, ensure_ascii=False)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return shlex.join([sys.executable, str(driver)])


# ---------------------------------------------------------------- 输入归一

@pytest.mark.parametrize("value,aid", [
    ("BV1sF1rzWERJ", "BV1sF1rzWERJ"),
    ("av117714920217302", "117714920217302"),
    ("https://www.bilibili.com/video/BV1sF1rzWERJ/?p=2", "BV1sF1rzWERJ"),
])
def test_bilibili_video_input_normalises(value, aid):
    from air.fetch import bilibili

    assert bilibili.video_aid(value) == aid


@pytest.mark.parametrize("value,mid", [
    ("14804670", "14804670"),
    ("https://space.bilibili.com/14804670", "14804670"),
    ("https://space.bilibili.com/14804670/video", "14804670"),
    ("https://m.bilibili.com/space/14804670", "14804670"),
])
def test_bilibili_creator_input_normalises(value, mid):
    from air.fetch import bilibili

    assert bilibili.creator_mid(value) == mid


def test_bilibili_creator_rejects_unknown_input():
    from air.fetch import bilibili

    with pytest.raises(ValueError):
        bilibili.creator_mid("https://example.com/space/1")


# ---------------------------------------------------------------- 评论（HTTP）

def _reply_payload(code=0, count=5863, roots=None):
    roots = roots if roots is not None else [
        {
            "rpid": 322377978225, "rpid_str": "322377978225",
            "ctime": 1796550000, "like": 3525, "rcount": 23,
            "member": {"uname": "本说体育本西蒙斯"},
            "content": {"message": "你狐主任不愧是科普界的goat"},
            "replies": [
                {"rpid": 1, "ctime": 1796550100, "like": 1141, "rcount": 0,
                 "member": {"uname": "情场小飞侠"}, "content": {"message": "内联回复"}},
            ],
        },
    ]
    return {"code": code, "message": "OK", "data": {
        "page": {"num": 1, "size": 20, "count": count},
        "replies": roots,
    }}


def _sub_reply_payload(count=23, rows=3):
    return {"code": 0, "message": "OK", "data": {
        "page": {"num": 1, "size": 20, "count": count},
        "replies": [
            {"rpid": 900 + i, "ctime": 1796550200 + i, "like": 10 + i, "rcount": 0,
             "member": {"uname": f"二级用户{i}"}, "content": {"message": f"二级回复{i}"}}
            for i in range(rows)
        ],
    }}


def test_bilibili_comments_returns_roots_with_sub_comments(monkeypatch):
    from air.fetch import bilibili

    calls = []

    def fake_http_json(request, timeout=15, **kwargs):
        calls.append(request.full_url)
        if "/x/web-interface/view" in request.full_url:
            return {"code": 0, "data": {"aid": 117714920217302}}
        if "/x/v2/reply/reply" in request.full_url:
            return _sub_reply_payload()
        return _reply_payload()

    monkeypatch.setattr(bilibili, "http_json", fake_http_json)

    result = bilibili.fetch_bilibili_comments("BV1sF1rzWERJ")

    assert result["kind"] == "comments"
    assert result["aid"] == "117714920217302"
    assert result["bvid"] == "BV1sF1rzWERJ"
    assert result["comment_count"] == 5863
    assert result["visible_comment_count"] == 1
    root = result["comments"][0]
    assert root["author"] == "本说体育本西蒙斯"
    # rcount=23 > 内联 1 条 → 单独取一页二级回复，reply_count 用接口给的总数。
    assert root["reply_count"] == 23
    assert len(root["sub_comments"]) == 3
    assert result["sub_comment_count"] == 3
    # 游客只看到 1 条根评论而平台总数 5863：如实标出来，不当作「没有更多」。
    assert result["login_limited"] is True
    assert result["more_available"] is True
    assert any("/x/v2/reply/reply" in url and "root=322377978225" in url for url in calls)


def test_bilibili_comments_marks_login_limited_false_when_everything_visible(monkeypatch):
    from air.fetch import bilibili

    roots = [{
        "rpid": 1, "rpid_str": "1", "ctime": 1796550000, "like": 1, "rcount": 0,
        "member": {"uname": "甲"}, "content": {"message": "唯一一条"},
        "replies": [],
    }]

    monkeypatch.setattr(bilibili, "http_json",
                        lambda request, timeout=15, **kw: _reply_payload(count=1, roots=roots))

    result = bilibili.fetch_bilibili_comments("av1")

    assert result["visible_comment_count"] == 1
    assert result["login_limited"] is False
    assert result["more_available"] is False


@pytest.mark.parametrize("code,error_class", [
    (-101, ErrorClass.NEED_CREDENTIAL),
    (-403, ErrorClass.NEED_CREDENTIAL),
    (-352, ErrorClass.PLATFORM_BLOCKED),
    (-799, ErrorClass.PLATFORM_BLOCKED),
])
def test_bilibili_comments_maps_api_codes(monkeypatch, code, error_class):
    from air.fetch import bilibili

    monkeypatch.setattr(bilibili, "http_json",
                        lambda request, timeout=15, **kw: _reply_payload(code=code))

    with pytest.raises(bilibili.BilibiliError) as excinfo:
        bilibili.fetch_bilibili_comments("av1")

    assert excinfo.value.error_class == error_class.value


def test_bilibili_comments_reports_empty_result_not_fake_data(monkeypatch):
    from air.fetch import bilibili

    monkeypatch.setattr(bilibili, "http_json",
                        lambda request, timeout=15, **kw: _reply_payload(count=0, roots=[]))

    with pytest.raises(bilibili.BilibiliError) as excinfo:
        bilibili.fetch_bilibili_comments("av1")

    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


# ------------------------------------------------------------ 创作者（桥）

def _creator_payload(**overrides):
    payload = {
        "kind": "creator",
        "mid": "14804670",
        "url": "https://space.bilibili.com/14804670/video",
        "creator": {"name": "无穷小亮的科普日常", "fans": 10794596,
                    "sign": "发一些科普工作中的有趣小事", "face": "https://i0.hdslb.com/x.jpg"},
        "videos": [
            {"bvid": "BV1sF1rzWERJ", "title": "网络热传生物鉴定 第66期", "created": 1796500000,
             "play": 1234567, "comment": 5783, "length": "12:34",
             "url": "https://www.bilibili.com/video/BV1sF1rzWERJ"},
            {"bvid": "BV1YF1QzPEQv", "title": "第二条", "created": 1796400000,
             "play": 1000, "comment": 12, "length": "03:21",
             "url": "https://www.bilibili.com/video/BV1YF1QzPEQv"},
        ],
        "total": 495,
        "blocked": False,
        "login_required": False,
        "captured": 1,
    }
    payload.update(overrides)
    return payload


def test_bilibili_creator_returns_profile_and_videos(monkeypatch, tmp_path):
    from air.fetch import bilibili

    monkeypatch.setenv("AIR_BROWSER_CMD_BILIBILI_CREATOR",
                       _driver(tmp_path, _creator_payload()))

    result = bilibili.fetch_bilibili_creator("https://space.bilibili.com/14804670/video",
                                             {"timeout_s": 30})

    assert result["kind"] == "creator"
    assert result["mid"] == "14804670"
    assert result["creator"]["name"] == "无穷小亮的科普日常"
    assert result["creator"]["fans"] == 10794596
    assert result["video_count"] == 2
    assert result["videos"][0]["bvid"] == "BV1sF1rzWERJ"
    assert result["videos"][0]["created_at"].startswith("2026-")
    assert result["total"] == 495
    assert result["more_available"] is True


def test_bilibili_creator_reports_risk_control_as_platform_blocked(monkeypatch, tmp_path):
    from air.fetch import bilibili

    monkeypatch.setenv("AIR_BROWSER_CMD_BILIBILI_CREATOR", _driver(tmp_path, {
        "error_class": "PLATFORM_BLOCKED", "reason": "risk_control_page",
        "blocked": True,
    }))

    with pytest.raises(bilibili.BilibiliError) as excinfo:
        bilibili.fetch_bilibili_creator("14804670", {"timeout_s": 30})

    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_bilibili_creator_reports_login_wall_as_need_credential(monkeypatch, tmp_path):
    from air.fetch import bilibili

    monkeypatch.setenv("AIR_BROWSER_CMD_BILIBILI_CREATOR", _driver(tmp_path, {
        "error_class": "NEED_CREDENTIAL", "reason": "login_wall",
    }))

    with pytest.raises(bilibili.BilibiliError) as excinfo:
        bilibili.fetch_bilibili_creator("14804670", {"timeout_s": 30})

    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value


# ---------------------------------------------------------------- 注册表

def test_registry_registers_the_two_bilibili_actions():
    from air.registry import load_registry

    actions = load_registry()["actions"]
    expected = {
        "fetch_bilibili_comments": ("bilibili", "bilibili_comments"),
        "fetch_bilibili_creator": ("bilibili", "bilibili_creator"),
    }
    for action_id, (platform, channel_id) in expected.items():
        action = actions[action_id]
        assert action["platform"] == platform
        assert action["kind"] == "fetch"
        assert [channel["id"] for channel in action["channels"]] == [channel_id]


# ------------------------------------------------------------ 抖音：输入归一

_SEC_UID = "MS4wLjABAAAAB3Qx5iT-XPUp54-wBHTac06qDEKdyWUmKhcIwTIyS5Q25jt7CBoRK-OS-N1ha4Yk"


@pytest.mark.parametrize("value", [
    _SEC_UID,
    f"https://www.douyin.com/user/{_SEC_UID}",
    f"https://www.douyin.com/user/{_SEC_UID}?from_tab_name=main",
])
def test_douyin_creator_input_normalises(value):
    from air.fetch import douyin

    assert douyin.creator_sec_uid(value) == _SEC_UID


def test_douyin_creator_rejects_unknown_input():
    from air.fetch import douyin

    with pytest.raises(ValueError):
        douyin.creator_sec_uid("https://example.com/user/" + _SEC_UID)


# ---------------------------------------------------------------- 抖音：评论

def _douyin_comments_payload(**overrides):
    payload = {
        "kind": "comments",
        "aweme_id": "7714885639845465387",
        "url": "https://www.douyin.com/video/7714885639845465387",
        "total": 991,
        "comments": [
            {
                "cid": "7714900000000000001",
                "text": "真实，巴菲特是最纯粹的资本主义战士",
                "create_time": 1796550000,
                "digg_count": 5693,
                "reply_comment_total": 31,
                "user": {"nickname": "sunnymudtou"},
                "sub_comments": [
                    {"cid": "7714900000000000002", "text": "回复内容",
                     "create_time": 1796550100, "digg_count": 12,
                     "reply_comment_total": 0, "user": {"nickname": "二级用户"}},
                ],
            },
        ],
        "has_more": True,
        "blocked": False,
        "login_required": False,
        "captured": 2,
    }
    payload.update(overrides)
    return payload


def test_douyin_comments_returns_roots_with_sub_comments(monkeypatch, tmp_path):
    from air.fetch import douyin

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_COMMENTS",
                       _driver(tmp_path, _douyin_comments_payload()))

    result = douyin.fetch_douyin_comments(
        "https://www.douyin.com/video/7714885639845465387", {"timeout_s": 30})

    assert result["kind"] == "comments"
    assert result["aweme_id"] == "7714885639845465387"
    assert result["comment_count"] == 991
    assert result["visible_comment_count"] == 1
    root = result["comments"][0]
    assert root["author"] == "sunnymudtou"
    assert root["reply_count"] == 31
    assert len(root["sub_comments"]) == 1
    assert result["sub_comment_count"] == 1
    # 991 总数只看到 1 条 → 如实标 login_limited，不当作「没有更多」。
    assert result["login_limited"] is True
    assert result["more_available"] is True


def test_douyin_comments_reports_login_wall_as_need_credential(monkeypatch, tmp_path):
    from air.fetch import douyin

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_COMMENTS", _driver(tmp_path, {
        "error_class": "NEED_CREDENTIAL", "reason": "login_wall",
    }))

    with pytest.raises(douyin.DouyinDetailError) as excinfo:
        douyin.fetch_douyin_comments("https://www.douyin.com/video/7714885639845465387",
                                     {"timeout_s": 30})

    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_douyin_comments_reports_empty_result_not_fake_data(monkeypatch, tmp_path):
    from air.fetch import douyin

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_COMMENTS", _driver(tmp_path, {
        "error_class": "EMPTY_RESULT", "reason": "no_visible_comments",
    }))

    with pytest.raises(douyin.DouyinDetailError) as excinfo:
        douyin.fetch_douyin_comments("https://www.douyin.com/video/7714885639845465387",
                                     {"timeout_s": 30})

    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


# ------------------------------------------------------------ 抖音：创作者

def _douyin_creator_payload(**overrides):
    payload = {
        "kind": "creator",
        "sec_uid": _SEC_UID,
        "url": f"https://www.douyin.com/user/{_SEC_UID}",
        "creator": {
            "name": "学院派Academia",
            "unique_id": "25340001130",
            "follower_count": 1799358,
            "following_count": 17,
            "aweme_count": 117,
            "signature": "把世界顶尖大学的知识漂洋过海带给你",
            "avatar": "https://p3-pc.douyinpic.com/x.jpeg",
        },
        "videos": [
            {"aweme_id": "7637547215577206016", "desc": "26年重读马克思的十个理由之一",
             "create_time": 1796550000, "play_count": 1000, "digg_count": 598139,
             "comment_count": 1200, "content_kind": "video",
             "url": "https://www.douyin.com/video/7637547215577206016"},
            {"aweme_id": "7588033243899809058", "desc": "我对谈了诺奖得主",
             "create_time": 1796400000, "play_count": 2000, "digg_count": 123753,
             "comment_count": 300, "content_kind": "video",
             "url": "https://www.douyin.com/video/7588033243899809058"},
        ],
        "total": 117,
        "has_more": True,
        "blocked": False,
        "login_required": False,
        "captured": 2,
    }
    payload.update(overrides)
    return payload


def test_douyin_creator_returns_profile_and_videos(monkeypatch, tmp_path):
    from air.fetch import douyin

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_CREATOR",
                       _driver(tmp_path, _douyin_creator_payload()))

    result = douyin.fetch_douyin_creator(f"https://www.douyin.com/user/{_SEC_UID}",
                                         {"timeout_s": 30})

    assert result["kind"] == "creator"
    assert result["sec_uid"] == _SEC_UID
    assert result["creator"]["name"] == "学院派Academia"
    assert result["creator"]["follower_count"] == 1799358
    assert result["video_count"] == 2
    assert result["videos"][0]["aweme_id"] == "7637547215577206016"
    assert result["videos"][0]["created_at"].startswith("2026-")
    assert result["total"] == 117
    assert result["more_available"] is True


def test_douyin_creator_reports_login_wall_as_need_credential(monkeypatch, tmp_path):
    from air.fetch import douyin

    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_CREATOR", _driver(tmp_path, {
        "error_class": "NEED_CREDENTIAL", "reason": "login_wall",
    }))

    with pytest.raises(douyin.DouyinDetailError) as excinfo:
        douyin.fetch_douyin_creator(_SEC_UID, {"timeout_s": 30})

    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value


# ---------------------------------------------------------------- 注册表

def test_registry_registers_the_two_douyin_actions():
    from air.registry import load_registry

    actions = load_registry()["actions"]
    expected = {
        "fetch_douyin_comments": ("douyin", "douyin_comments"),
        "fetch_douyin_creator": ("douyin", "douyin_creator"),
    }
    for action_id, (platform, channel_id) in expected.items():
        action = actions[action_id]
        assert action["platform"] == platform
        assert action["kind"] == "fetch"
        assert [channel["id"] for channel in action["channels"]] == [channel_id]
