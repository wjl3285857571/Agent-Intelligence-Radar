"""卡C-1：微博 / 知乎「两件套」（评论含二级 + 创作者主页）的离线契约测试。

全部离线：浏览器桥用假 driver（子进程打印一行 JSON）顶替，不发真实请求。
覆盖三件事：输入归一（uid / token / 回答 URL）、payload → 结果形状（含
``login_limited`` 与两个计数）、撞登录墙如实报 ``NEED_CREDENTIAL``。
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


# ------------------------------------------------------------------ 微博评论


def _weibo_comments_payload(**overrides):
    payload = {
        "kind": "comments",
        "id": "5373041662234645",
        "url": "https://m.weibo.cn/status/5373041662234645",
        "total_number": 1526,
        "comments": [
            {
                "id": "5373041778623117",
                "author": "安德碗里面",
                "text": "姐，你的宝宝来了@玩车豆豆",
                "like_count": 0,
                "created_at": "2026-12-06T00:20:49Z",
                "reply_count": 2,
                "sub_comments": [
                    {"id": "5373041884528967", "author": "玩车豆豆", "text": "",
                     "like_count": 15, "created_at": "2026-12-06T00:21:13Z",
                     "reply_count": None, "sub_comments": []},
                    {"id": "5373042012200375", "author": "安德碗里面",
                     "text": "回复@玩车豆豆:钻粉宝宝值得信赖", "like_count": 0,
                     "created_at": "2026-12-06T00:21:45Z", "reply_count": None,
                     "sub_comments": []},
                ],
            },
            {
                "id": "5373045645513125",
                "author": "raythree666",
                "text": "周末就是不睡着 工作日起不来",
                "like_count": 1,
                "created_at": "2026-12-06T00:36:11Z",
                "reply_count": 0,
                "sub_comments": [],
            },
        ],
        "visible_comment_count": 2,
        "sub_comment_count": 2,
        "login_required": False,
        "blocked": False,
        "truncated": False,
        "complete": True,
        "captured": 2,
    }
    payload.update(overrides)
    return payload


def test_weibo_comments_returns_roots_with_sub_comments(monkeypatch, tmp_path):
    from air.fetch import weibo

    monkeypatch.setenv("AIR_BROWSER_CMD_WEIBO_COMMENTS",
                       _driver(tmp_path, _weibo_comments_payload()))

    result = weibo.fetch_weibo_comments(
        "https://m.weibo.cn/status/5373041662234645", {"timeout_s": 30})

    assert result["kind"] == "comments"
    assert result["channel"] == weibo.WEIBO_COMMENTS_CHANNEL
    assert result["comment_count"] == 1526
    assert result["visible_comment_count"] == 2
    assert result["sub_comment_count"] == 2
    assert result["comments"][0]["sub_comments"][1]["text"] == "回复@玩车豆豆:钻粉宝宝值得信赖"
    # 平台总数远大于游客看到的条数：如实标 login_limited / more_available，
    # 不把「还有没展开的」说成「没有回复」。
    assert result["login_limited"] is True
    assert result["more_available"] is True


def test_weibo_comments_reports_need_credential_on_login_wall(monkeypatch, tmp_path):
    from air.fetch import weibo

    monkeypatch.setenv("AIR_BROWSER_CMD_WEIBO_COMMENTS", _driver(tmp_path, {
        "error_class": "NEED_CREDENTIAL", "reason": "login_wall",
        "final_url": "https://passport.weibo.com/sso/signin", "captured": 0,
    }))

    with pytest.raises(weibo.WeiboError) as caught:
        weibo.fetch_weibo_comments("https://m.weibo.cn/status/5373041662234645")
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_weibo_comments_rejects_non_status_input():
    from air.fetch import weibo

    with pytest.raises(ValueError):
        weibo.fetch_weibo_comments("https://m.weibo.cn/u/2803301701")


# ---------------------------------------------------------------- 微博创作者


def _weibo_creator_payload(**overrides):
    payload = {
        "kind": "creator",
        "uid": "2803301701",
        "url": "https://m.weibo.cn/u/2803301701",
        "creator": {
            "name": "人民日报",
            "followers": 158000000,
            "following": 3096,
            "verified": "《人民日报》法人微博",
            "description": "人民日报法人微博。",
            "avatar": "https://tvax4.sinaimg.cn/x.jpg",
        },
        "posts": [
            {"id": "5373029918180492", "text": "【一组壁纸看中餐的文化内涵】",
             "created_at": "2026-12-05T23:33:41Z", "likes": 9116, "comments": 2310,
             "reposts": 3153, "url": "https://m.weibo.cn/status/5373029918180492"},
        ],
        "post_count": 1,
        "total": 21,
        "login_required": False,
        "blocked": False,
        "truncated": False,
        "complete": True,
        "captured": 2,
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize("value", [
    "2803301701",
    "https://m.weibo.cn/u/2803301701",
    "https://m.weibo.cn/profile/2803301701",
    "https://weibo.com/u/2803301701",
    "https://weibo.com/2803301701",
])
def test_weibo_creator_accepts_ids_and_profile_urls(value):
    from air.fetch import weibo

    assert weibo.creator_uid(value) == "2803301701"
    assert weibo.creator_url(value) == "https://m.weibo.cn/u/2803301701"


def test_weibo_creator_returns_profile_and_posts(monkeypatch, tmp_path):
    from air.fetch import weibo

    monkeypatch.setenv("AIR_BROWSER_CMD_WEIBO_CREATOR",
                       _driver(tmp_path, _weibo_creator_payload()))

    result = weibo.fetch_weibo_creator("https://weibo.com/u/2803301701", {"timeout_s": 30})

    assert result["kind"] == "creator"
    assert result["uid"] == "2803301701"
    assert result["creator"]["name"] == "人民日报"
    assert result["creator"]["followers"] == 158000000
    assert result["post_count"] == 1
    assert result["posts"][0]["url"] == "https://m.weibo.cn/status/5373029918180492"
    # total=21 > 1：还有没翻到的，标出来。
    assert result["more_available"] is True


def test_weibo_creator_rejects_unknown_input():
    from air.fetch import weibo

    with pytest.raises(ValueError):
        weibo.creator_uid("https://example.com/u/1234567")


# ---------------------------------------------------------------- 知乎评论


def _zhihu_comments_payload(**overrides):
    payload = {
        "kind": "comments",
        "url": "https://www.zhihu.com/question/605498415",
        "question_title": "如何看待国产大模型的现状？",
        "answer_id": "3428846297",
        "comment_count": 131,
        "comments": [
            {
                "id": "10854050335",
                "author": "南柯长梦",
                "content": "这纯属虚空锁敌吧？",
                "like_count": 22,
                "created_at": "2024-04-15T01:13:12Z",
                "reply_count": 7,
                "sub_comments": [
                    {"id": "10853943462", "author": "摘星狐狸", "content": "文心一言…",
                     "like_count": 4, "created_at": "2024-04-15T07:13:38Z",
                     "reply_count": 0, "sub_comments": []},
                ],
            },
        ],
        "visible_comment_count": 1,
        "sub_comment_count": 1,
        "login_required": False,
        "blocked": False,
        "truncated": False,
        "complete": True,
        "captured": 2,
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize("value", [
    "https://www.zhihu.com/question/605498415",
    "https://www.zhihu.com/question/605498415/answer/3428846297",
    "https://www.zhihu.com/answer/3428846297",
])
def test_zhihu_comments_target_accepts_question_and_answer_urls(value):
    from air.fetch import zhihu

    assert zhihu.comments_target(value) == value


def test_zhihu_comments_returns_roots_with_sub_comments(monkeypatch, tmp_path):
    from air.fetch import zhihu

    monkeypatch.setenv("AIR_BROWSER_CMD_ZHIHU_COMMENTS",
                       _driver(tmp_path, _zhihu_comments_payload()))

    result = zhihu.fetch_zhihu_comments(
        "https://www.zhihu.com/question/605498415", {"timeout_s": 30})

    assert result["kind"] == "comments"
    assert result["channel"] == zhihu.ZHIHU_COMMENTS_CHANNEL
    assert result["comment_count"] == 131
    assert result["visible_comment_count"] == 1
    assert result["comments"][0]["sub_comments"][0]["author"] == "摘星狐狸"
    assert result["login_limited"] is True


def test_zhihu_comments_reports_need_credential_on_login_wall(monkeypatch, tmp_path):
    from air.fetch import zhihu

    monkeypatch.setenv("AIR_BROWSER_CMD_ZHIHU_COMMENTS", _driver(tmp_path, {
        "error_class": "NEED_CREDENTIAL", "reason": "login_wall",
        "final_url": "https://www.zhihu.com/signin", "captured": 0,
    }))

    with pytest.raises(zhihu.ZhihuError) as caught:
        zhihu.fetch_zhihu_comments("https://www.zhihu.com/question/605498415")
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


# ---------------------------------------------------------------- 知乎创作者


def _zhihu_creator_payload(**overrides):
    payload = {
        "kind": "creator",
        "token": "ke-yu-15-62",
        "url": "https://www.zhihu.com/people/ke-yu-15-62/answers",
        "creator": {
            "name": "摘星狐狸",
            "headline": "从CNN起步的AI行业十年从业者",
            "answer_count": 271,
            "articles_count": 10,
            "follower_count": 12345,
        },
        "items": [
            {"kind": "answer", "id": "2038309707404801344", "title": "短剧会取代长剧的地位吗?",
             "excerpt": "维特根斯坦有段话…", "url": "https://www.zhihu.com/question/2501562100/answer/2038309707404801344",
             "vote": 32, "comment_count": 4, "created_at": "2026-05-14T09:28:24Z"},
        ],
        "item_count": 1,
        "total": 271,
        "login_required": False,
        "blocked": False,
        "truncated": False,
        "complete": True,
        "captured": 2,
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize("value", [
    "ke-yu-15-62",
    "https://www.zhihu.com/people/ke-yu-15-62",
    "https://www.zhihu.com/people/ke-yu-15-62/answers",
])
def test_zhihu_creator_accepts_tokens_and_profile_urls(value):
    from air.fetch import zhihu

    assert zhihu.people_token(value) == "ke-yu-15-62"
    assert zhihu.creator_answers_url(value) == "https://www.zhihu.com/people/ke-yu-15-62/answers"


def test_zhihu_creator_returns_profile_and_answers(monkeypatch, tmp_path):
    from air.fetch import zhihu

    monkeypatch.setenv("AIR_BROWSER_CMD_ZHIHU_CREATOR",
                       _driver(tmp_path, _zhihu_creator_payload()))

    result = zhihu.fetch_zhihu_creator("https://www.zhihu.com/people/ke-yu-15-62",
                                       {"timeout_s": 30})

    assert result["kind"] == "creator"
    assert result["token"] == "ke-yu-15-62"
    assert result["creator"]["answer_count"] == 271
    assert result["item_count"] == 1
    assert result["items"][0]["url"].endswith("/answer/2038309707404801344")
    assert result["more_available"] is True


def test_zhihu_creator_rejects_unknown_input():
    from air.fetch import zhihu

    with pytest.raises(ValueError):
        zhihu.people_token("https://example.com/people/x")


# ---------------------------------------------------------------- 注册表


def test_registry_registers_the_four_two_piece_actions():
    from air.registry import load_registry

    actions = load_registry()["actions"]
    expected = {
        "fetch_weibo_comments": ("weibo", "weibo_comments"),
        "fetch_weibo_creator": ("weibo", "weibo_creator"),
        "fetch_zhihu_comments": ("zhihu", "zhihu_comments"),
        "fetch_zhihu_creator": ("zhihu", "zhihu_creator"),
    }
    for action_id, (platform, channel_id) in expected.items():
        action = actions[action_id]
        assert action["platform"] == platform
        assert action["kind"] == "fetch"
        assert [channel["id"] for channel in action["channels"]] == [channel_id]
