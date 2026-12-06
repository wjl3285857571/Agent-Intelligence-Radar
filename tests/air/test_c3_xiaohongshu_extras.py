"""卡C-3：小红书「两件套」（评论含二级 + 创作者主页）的离线契约测试。

全部离线：两条通道都用假 driver（子进程打印一行 JSON）顶替，不发真实请求。
覆盖输入归一、payload → 结果形状（含 ``login_limited`` 与两个计数）、
登录墙如实报 ``NEED_CREDENTIAL``。
"""

import json
import shlex
import sys

import pytest

from air.errors import ErrorClass

NOTE_ID = "6adcd708000000002c01502c"
USER_ID = "6153ed2c000000001f03c89a"
NOTE_URL = f"https://www.xiaohongshu.com/explore/{NOTE_ID}?xsec_token=ABo6BH4HG1CG&xsec_source=pc_user"
PROFILE_URL = f"https://www.xiaohongshu.com/user/profile/{USER_ID}"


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

@pytest.mark.parametrize("value,nid", [
    (NOTE_ID, NOTE_ID),
    (f"https://www.xiaohongshu.com/explore/{NOTE_ID}", NOTE_ID),
    (f"https://www.xiaohongshu.com/discovery/item/{NOTE_ID}/", NOTE_ID),
    (NOTE_URL, NOTE_ID),
])
def test_note_input_normalises(value, nid):
    from air.fetch import xiaohongshu

    assert xiaohongshu.note_ref(value)[0] == nid


def test_note_ref_keeps_xsec_token():
    """笔记页要靠 xsec_token 才打开详情/评论：归一后查询串必须还在。"""
    from air.fetch import xiaohongshu

    _nid, url = xiaohongshu.note_ref(NOTE_URL)
    assert "xsec_token=ABo6BH4HG1CG" in url


def test_note_ref_rejects_profile_url():
    from air.fetch import xiaohongshu

    with pytest.raises(ValueError):
        xiaohongshu.note_ref(PROFILE_URL)


# ---------------------------------------------------------------- 评论

def _comments_payload(**overrides):
    payload = {
        "kind": "comments",
        "note_id": NOTE_ID,
        "url": NOTE_URL,
        "total": 470,
        "has_more": True,
        "blocked": False,
        "login_required": False,
        "captured": 2,
        "comments": [
            {
                "id": "6ae01c80000000000f02eb83",
                "content": "就现在这个长度漂亮的不得了啊……",
                "create_time": 1792857864000,
                "like_count": "12",
                "sub_comment_count": "6",
                "ip_location": "广东",
                "user_info": {"nickname": "食草羊", "user_id": "678128cb000000000801b842"},
                "sub_comments": [
                    {
                        "id": "6ae02c73000000001300bc94",
                        "content": "会的哦[飞吻R]",
                        "create_time": 1792857900000,
                        "like_count": "1",
                        "sub_comment_count": "0",
                        "user_info": {"nickname": "作者", "user_id": USER_ID},
                    },
                ],
            },
            {
                "id": "6ae02d00000000001300bc95",
                "content": "第二条根评论",
                "create_time": 1792858000000,
                "like_count": 0,
                "sub_comment_count": "2",
                "user_info": {"nickname": "路人", "user_id": "5f190bc700000000010000ca"},
                "sub_comments": [],
            },
        ],
    }
    payload.update(overrides)
    return payload


def test_xhs_comments_returns_roots_and_subs(monkeypatch, tmp_path):
    from air.fetch import xiaohongshu

    monkeypatch.setenv("AIR_BROWSER_CMD_XHS_COMMENTS",
                       _driver(tmp_path, _comments_payload()))

    result = xiaohongshu.fetch_xhs_comments(NOTE_URL, {"timeout_s": 30})

    assert result["kind"] == "comments"
    assert result["channel"] == xiaohongshu.XHS_COMMENTS_CHANNEL
    assert result["note_id"] == NOTE_ID
    assert result["comment_count"] == 470
    assert result["visible_comment_count"] == 2
    assert result["sub_comment_count"] == 1
    assert result["sub_comment_total"] == 8
    assert result["comments"][0]["author"] == "食草羊"
    assert result["comments"][0]["like_count"] == 12
    assert result["comments"][0]["created_at"].startswith("2026-")
    assert result["comments"][0]["sub_comments"][0]["text"] == "会的哦[飞吻R]"
    # 平台总数远大于可见条数：如实标 login_limited / more_available。
    assert result["login_limited"] is True
    assert result["more_available"] is True


def test_xhs_comments_reports_need_credential_on_login_wall(monkeypatch, tmp_path):
    from air.fetch import xiaohongshu

    monkeypatch.setenv("AIR_BROWSER_CMD_XHS_COMMENTS", _driver(tmp_path, {
        "error_class": "NEED_CREDENTIAL", "reason": "login_wall", "captured": 0,
    }))

    with pytest.raises(xiaohongshu.XhsError) as caught:
        xiaohongshu.fetch_xhs_comments(NOTE_URL, {"timeout_s": 30})
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_xhs_comments_reports_empty_result(monkeypatch, tmp_path):
    from air.fetch import xiaohongshu

    monkeypatch.setenv("AIR_BROWSER_CMD_XHS_COMMENTS", _driver(tmp_path, {
        "error_class": "EMPTY_RESULT", "reason": "no_visible_comments", "captured": 1,
    }))

    with pytest.raises(xiaohongshu.XhsError) as caught:
        xiaohongshu.fetch_xhs_comments(NOTE_ID, {"timeout_s": 30})
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_xhs_comments_rejects_profile_url():
    from air.fetch import xiaohongshu

    with pytest.raises(ValueError):
        xiaohongshu.fetch_xhs_comments(PROFILE_URL)


# ---------------------------------------------------------------- 注册表

def test_registry_registers_the_xhs_comments_action():
    from air.registry import load_registry

    action = load_registry()["actions"]["fetch_xhs_comments"]
    assert action["platform"] == "xiaohongshu"
    assert action["kind"] == "fetch"
    assert [channel["id"] for channel in action["channels"]] == ["xhs_comments"]


def test_search_xhs_channel_untouched():
    """只做加法：既有 search_xhs 通道的形状与登录口径不变。"""
    from air.registry import load_registry

    action = load_registry()["actions"]["search_xhs"]
    assert action["kind"] == "discover"
    assert [channel["id"] for channel in action["channels"]] == ["xhs_browser"]
    params = action["channels"][0]["params"]
    assert params["command_env"] == "AIR_BROWSER_CMD_XHS"
    assert params["login_platform"] == "xiaohongshu"
