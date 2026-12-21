"""Reddit 抓取通道（fetch_reddit_post / fetch_reddit_comments）的离线用例。

全部离线：JSON 路线用假 ``_get_json`` / 假 ``http_json`` 顶替，浏览器路线用假
driver 脚本顶替（与贴吧用例同款），不发任何真实请求。
"""

import json
import sys

import pytest

from air.errors import ErrorClass

POST_URL = "https://www.reddit.com/r/AI_Agents/comments/1ybrgnz/i_stopped_using_ai/"
POST_ID = "1ybrgnz"


# ---------------------------------------------------------------- 夹具


def _post_data(**over):
    """t3 的 data 段（字段名取自 2026-12-06 实测的 shreddit-post 属性）。"""
    data = {
        "id": POST_ID,
        "title": "i stopped using AI for 7 days. didn't expect this",
        "author": "Ganesh_1602",
        "subreddit_name_prefixed": "r/AI_Agents",
        "score": 224,
        "upvote_ratio": 0.9117,
        "num_comments": 195,
        "created_utc": 1796300973.493,
        "permalink": "/r/AI_Agents/comments/1ybrgnz/i_stopped_using_ai/",
        "is_self": True,
        "selftext": "day 1-2 felt slow and honestly annoying\n\nday 5 my own thinking got sharper.",
        "url": f"https://www.reddit.com/r/AI_Agents/comments/{POST_ID}/",
    }
    data.update(over)
    return data


def _comment(cid, body, *, author="someone", score=3, parent="t3_" + POST_ID,
             replies=None, created=1796301000.0):
    data = {
        "id": cid,
        "author": author,
        "score": score,
        "body": body,
        "parent_id": parent,
        "permalink": f"/r/AI_Agents/comments/{POST_ID}/comment/{cid}/",
        "created_utc": created,
    }
    if replies is not None:
        data["replies"] = replies
    return {"kind": "t1", "data": data}


def _listing_payload(comments=None, post=None, more=None):
    """Reddit 的 [post listing, comment listing] 双 listing 结构。"""
    children = comments if comments is not None else []
    if more:
        children = list(children) + [{"kind": "more", "data": {"children": ["x"] * more}}]
    return [
        {"kind": "Listing", "data": {"children": [{"kind": "t3", "data": post or _post_data()}]}},
        {"kind": "Listing", "data": {"children": children}},
    ]


def _nested_payload():
    """一条根评论 + 两条二级 + 一条三级回复 + 一个 more 项。"""
    deep = _comment("deep1", "三级回复", parent="t1_child1")
    child1 = _comment("child1", "第一条二级回复", parent="t1_root1",
                      replies={"kind": "Listing", "data": {"children": [deep]}})
    child2 = _comment("child2", "第二条二级回复", parent="t1_root1")
    root1 = _comment("root1", "根评论一", replies={"kind": "Listing",
                                                  "data": {"children": [child1, child2]}})
    root2 = _comment("root2", "[deleted]")
    return _listing_payload([root1, root2], more=7)


def _browser_post_data(**over):
    """桥 emit 出来的 post 段（键名与 reddit.sh 一致，非 t3 原始字段）。"""
    data = {
        "id": POST_ID,
        "title": "i stopped using AI for 7 days. didn't expect this",
        "author": "Ganesh_1602",
        "subreddit": "r/AI_Agents",
        "score": 224,
        "upvote_ratio": 0.9117,
        "comment_count": 195,
        "created_at": "2026-12-03T11:09:33.493000+0000",
        "permalink": "/r/AI_Agents/comments/1ybrgnz/i_stopped_using_ai/",
        "post_type": "text",
        "body": "day 1-2 felt slow and honestly annoying",
        "media": [],
    }
    data.update(over)
    return data


def _bridge_payload(*, post=None, comments=None, state=None, **top):
    page_state = {
        "final_url": POST_URL, "doc_title": "t", "body_len": 30616,
        "user_logged_in": False, "login_wall": False, "risk": False,
    }
    page_state.update(state or {})
    payload = {
        "post": _browser_post_data() if post is None else post,
        "comments": comments or [],
        "state": page_state,
        "blocked": False,
        "login_required": False,
        "complete": True,
        "truncated": False,
    }
    payload.update(top)
    return payload


def _driver(tmp_path, payload, exit_code=0):
    driver = tmp_path / "reddit_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(payload)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def _use_bridge(monkeypatch, driver):
    monkeypatch.setenv("AIR_BROWSER_CMD_REDDIT", f"{sys.executable} {driver}")


# ---------------------------------------------------------------- URL 判定


def test_kind_for_input_recognises_reddit_post_urls_only():
    from air.fetch.reddit import json_url, kind_for_input, post_id

    assert kind_for_input(POST_URL) == "post"
    assert post_id(POST_URL + "?sort=new") == POST_ID
    assert post_id("https://old.reddit.com/r/books/comments/abc123/x/") == "abc123"
    assert kind_for_input("https://www.reddit.com/r/AI_Agents/") is None
    assert kind_for_input("https://example.com/r/a/comments/xyz/") is None
    assert kind_for_input("") is None
    # 官方 listing 地址由帖子 URL 推出来，不是把整条 URL 拼个 .json。
    assert json_url(POST_URL, {"max_comments": 50, "sort": "best"}) == (
        f"https://www.reddit.com/r/AI_Agents/comments/{POST_ID}.json"
        "?limit=50&sort=best&raw_json=1")


# ---------------------------------------------------------------- JSON 路线


def test_json_post_route_needs_proxy_config(monkeypatch):
    from air.fetch.reddit import RedditError, fetch_reddit_post_json

    monkeypatch.delenv("AIR_REDDIT_PROXY", raising=False)
    with pytest.raises(RedditError) as excinfo:
        fetch_reddit_post_json(POST_URL, {})
    assert excinfo.value.error_class == ErrorClass.NEED_CONFIG.value
    assert "AIR_REDDIT_PROXY" in str(excinfo.value)


def test_json_post_route_reads_proxied_listing(monkeypatch):
    from air.fetch import reddit

    seen = {}

    def fake_get(url, proxy, timeout):
        seen["url"], seen["proxy"], seen["timeout"] = url, proxy, timeout
        return _listing_payload()

    monkeypatch.setattr(reddit, "_get_json", fake_get)
    result = reddit.fetch_reddit_post_json(POST_URL, {"proxy": "http://127.0.0.1:7890"})

    assert seen["url"].endswith(f"/comments/{POST_ID}.json?limit=200&sort=top&raw_json=1")
    assert seen["proxy"] == "http://127.0.0.1:7890"
    assert result["title"].startswith("i stopped using AI")
    assert result["text_source"] == "selftext"
    assert result["comment_count"] == 195
    assert result["score"] == 224
    assert result["meta"]["route"] == "json"


def test_json_link_post_falls_back_to_the_link_as_text(monkeypatch):
    from air.fetch import reddit

    payload = _listing_payload(post=_post_data(
        is_self=False, selftext="",
        url="https://i.redd.it/gqujlodqi3yd1.png"))
    monkeypatch.setattr(reddit, "_get_json", lambda url, proxy, timeout: payload)
    result = reddit.fetch_reddit_post_json(POST_URL, {"proxy": "https://r.jina.ai/"})
    assert result["text_source"] == "link_url"
    assert result["images"] == ["https://i.redd.it/gqujlodqi3yd1.png"]


def test_json_comments_route_builds_two_level_tree_and_counts_more(monkeypatch):
    from air.fetch import reddit

    monkeypatch.setattr(reddit, "_get_json", lambda url, proxy, timeout: _nested_payload())
    result = reddit.fetch_reddit_comments_json(POST_URL, {"proxy": "https://r.jina.ai/"})

    assert result["comment_count"] == 195
    assert result["visible_comment_count"] == 5
    assert result["meta"]["root_comments"] == 2
    root1 = result["comments"][0]
    assert root1["comment_id"] == "root1"
    assert [sub["comment_id"] for sub in root1["sub_comments"]] == ["child1", "child2"]
    # 三级回复挂在二级回复下面，不拍平到根层。
    assert root1["sub_comments"][0]["sub_comments"][0]["comment_id"] == "deep1"
    assert root1["sub_comments"][0]["sub_comments"][0]["depth"] == 2
    assert result["sub_comment_count"] == 3
    assert result["sub_comments_available"] is True
    # 上游给了 more 项 + 游客看到的比总数少：两个信号都要如实标出来。
    assert result["more_available"] is True
    assert result["login_limited"] is True
    assert result["comments"][1]["deleted"] is True


def test_json_comments_route_never_reports_empty_as_no_replies(monkeypatch):
    from air.fetch import reddit

    monkeypatch.setattr(reddit, "_get_json",
                        lambda url, proxy, timeout: _listing_payload([], more=12))
    with pytest.raises(reddit.RedditError) as excinfo:
        reddit.fetch_reddit_comments_json(POST_URL, {"proxy": "https://r.jina.ai/"})
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_proxy_prefix_and_forward_proxy_build_different_requests(monkeypatch):
    from air.fetch import reddit

    captured = []

    def fake_http_json(request, timeout, **kwargs):
        captured.append((request.full_url, getattr(request, "host", None),
                         request.get_header("Proxy")))
        return json.dumps(_listing_payload())

    monkeypatch.setattr(reddit, "http_json", fake_http_json)

    reddit._get_json("https://www.reddit.com/r/a/comments/b.json", "https://r.jina.ai/", 5)
    assert captured[-1][0] == "https://r.jina.ai/https://www.reddit.com/r/a/comments/b.json"

    reddit._get_json("https://www.reddit.com/r/a/comments/b.json", "http://127.0.0.1:7890", 5)
    # 正向代理：URL 仍直指 reddit，代理地址进了请求的 host/Proxy 头。
    assert captured[-1][0] == "https://www.reddit.com/r/a/comments/b.json"
    assert "127.0.0.1:7890" in json.dumps(captured[-1][1:])


def test_html_block_page_is_reported_as_blocked_not_as_broken_json(monkeypatch):
    from air.fetch import reddit

    monkeypatch.setattr(reddit, "http_json",
                        lambda request, timeout, **kw: "<html><body>whoa there, pardner</body></html>")
    with pytest.raises(reddit.RedditError) as excinfo:
        reddit._get_json(POST_URL + ".json", "https://r.jina.ai/", 5)
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


# ---------------------------------------------------------------- 浏览器路线


def test_browser_post_returns_body_and_metadata(monkeypatch, tmp_path):
    from air.fetch.reddit import fetch_reddit_post

    _use_bridge(monkeypatch, _driver(tmp_path, _bridge_payload(post=_browser_post_data(
        body="day 1-2 felt slow", media=["https://i.redd.it/a.png"]))))
    result = fetch_reddit_post(POST_URL, {})

    assert result["title"].startswith("i stopped using AI")
    assert result["text"] == "day 1-2 felt slow"
    assert result["text_source"] == "dom_selftext"
    assert result["images"] == ["https://i.redd.it/a.png"]
    assert result["score"] == 224
    assert result["comment_count"] == 195
    assert result["created_at"] == "2026-12-03T11:09:33.493Z"
    assert result["meta"]["route"] == "browser"


def test_browser_comments_marks_guest_limit_instead_of_claiming_no_replies(monkeypatch, tmp_path):
    from air.fetch.reddit import fetch_reddit_comments

    comments = [
        {"id": "root1", "author": "a", "score": 84, "depth": 0, "parent_id": "",
         "permalink": "/r/x/comment/root1/", "created_at": "2026-12-03T11:18:20.057000+0000",
         "content": "根评论", "deleted": False},
        {"id": "child1", "author": "b", "score": 13, "depth": 1, "parent_id": "root1",
         "permalink": "/r/x/comment/child1/", "created_at": "2026-12-03T11:19:18.120000+0000",
         "content": "二级回复", "deleted": False},
    ]
    _use_bridge(monkeypatch, _driver(tmp_path, _bridge_payload(comments=comments)))
    result = fetch_reddit_comments(POST_URL, {})

    assert result["visible_comment_count"] == 2
    assert result["comment_count"] == 195
    assert result["login_limited"] is True
    assert result["comments"][0]["comment_id"] == "root1"
    assert result["comments"][0]["sub_comments"][0]["comment_id"] == "child1"
    assert result["sub_comments_available"] is True
    assert result["id"] == POST_ID
    assert result["meta"]["root_comments"] == 1


def test_browser_login_wall_maps_to_need_credential(monkeypatch, tmp_path):
    from air.fetch.reddit import RedditError, fetch_reddit_post

    _use_bridge(monkeypatch, _driver(tmp_path, _bridge_payload(
        post=None, login_required=True, complete=False)))
    with pytest.raises(RedditError) as excinfo:
        fetch_reddit_post(POST_URL, {})
    assert excinfo.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_browser_risk_page_maps_to_platform_blocked(monkeypatch, tmp_path):
    from air.fetch.reddit import RedditError, fetch_reddit_post

    _use_bridge(monkeypatch, _driver(tmp_path, _bridge_payload(
        post=None, blocked=True, complete=False)))
    with pytest.raises(RedditError) as excinfo:
        fetch_reddit_post(POST_URL, {})
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_browser_without_bridge_is_need_config(monkeypatch, tmp_path):
    from air.fetch.reddit import RedditError, fetch_reddit_post

    for name in ("AIR_BROWSER_CMD_REDDIT", "AIR_BROWSER_CMD"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RedditError) as excinfo:
        fetch_reddit_post(POST_URL, {})
    assert excinfo.value.error_class == ErrorClass.NEED_CONFIG.value


def test_browser_rejects_non_reddit_urls(monkeypatch, tmp_path):
    from air.fetch.reddit import RedditError, fetch_reddit_post

    _use_bridge(monkeypatch, _driver(tmp_path, _bridge_payload()))
    with pytest.raises(RedditError) as excinfo:
        fetch_reddit_post("https://www.reddit.com/r/AI_Agents/", {})
    assert excinfo.value.error_class == ErrorClass.INPUT_ERROR.value


# ---------------------------------------------------------------- 路由与探针


def test_pipeline_routes_reddit_urls_to_the_post_action():
    from air.pipeline import FETCH_ROUTES

    route = next(item for item in FETCH_ROUTES if item["matches"](POST_URL))
    assert route["action"] == "fetch_reddit_post"
    assert route["kind"] == "reddit"
    assert set(route["callables"](POST_URL)) == {
        "reddit_post_arctic_shift", "reddit_post_json", "reddit_post_browser"}


def test_registry_registers_both_reddit_fetch_actions():
    from air.registry import load_registry

    actions = load_registry()["actions"]
    assert [c["id"] for c in actions["fetch_reddit_post"]["channels"]] == [
        "reddit_post_arctic_shift", "reddit_post_json", "reddit_post_browser"]
    assert [c["id"] for c in actions["fetch_reddit_comments"]["channels"]] == [
        "reddit_comments_json", "reddit_comments_arctic_shift", "reddit_comments_browser"]
    assert actions["fetch_reddit_post"]["kind"] == "fetch"


def test_doctor_probe_reports_missing_proxy_as_need_config(monkeypatch):
    from air.adapters import ProbeError, reddit_proxy

    monkeypatch.delenv("AIR_REDDIT_PROXY", raising=False)
    with pytest.raises(ProbeError) as excinfo:
        reddit_proxy(5, {"params": {"proxy_env": "AIR_REDDIT_PROXY"}})
    assert excinfo.value.error_class == "NEED_CONFIG"
