"""X 串文与长文补全通道 · 离线契约测试。

全部离线：传输被替换成假对象（`FakeTransport`），不触网、不读凭据。
覆盖卡面四项：串文组装 / note 补全 / article 重建 / 失败落回镜像链，
外加诊断字段进 manifest 与归档 provenance、请求预算与串行纪律。
"""

import copy

import pytest

from air.errors import ErrorClass
from air.fetch.x_thread import (
    CHANNEL_ID,
    MAX_UP_POSTS,
    XThreadError,
    article_full_text,
    build_thread,
    fetch_x_thread,
    parse_target,
    render_text,
    thread_diagnostics,
)
from air.health import HealthStore
from air.models import Candidate, FetchOutcome
from air.registry import AllChannelsFailed, load_registry, run_chain

REPO = __import__("pathlib").Path(__file__).resolve().parents[2]

ROOT = "2082663972772479301"
SELF_1 = "2082663972772479302"
SELF_2 = "2082663972772479303"
SELF_3 = "2082663972772479304"
OTHER_REPLY = "2082663972772479305"


# --------------------------------------------------------------------------
# 假传输与 fixture 构造
# --------------------------------------------------------------------------

class FakeTransport:
    """离线传输：posts 是 ID->syndication payload，pages 是 ID->状态页 HTML。"""

    def __init__(self, posts, pages=None, unreachable=()):
        self.posts = posts
        self.pages = pages or {}
        self.unreachable = set(unreachable)
        self.calls = []
        self.requests = []

    def get_json(self, post_id):
        self.calls.append(("json", post_id))
        self.requests.append({"url": f"synd:{post_id}", "status": 200})
        if post_id in self.unreachable:
            return None
        if post_id not in self.posts:
            return {"__status": 404}
        return copy.deepcopy(self.posts[post_id])

    def get_page(self, post_id, author):
        self.calls.append(("page", post_id))
        self.requests.append({"url": f"page:{author}/{post_id}", "status": 200})
        return self.pages.get(post_id, "")


def payload(post_id, author, text, *, parent=None, note=False, article=None,
            urls=None, quoted=None):
    data = {"id_str": post_id, "user": {"screen_name": author}, "text": text,
            "created_at": "2026-07-30T10:00:00.000Z", "favorite_count": 3}
    if parent:
        data["in_reply_to_status_id_str"] = parent
    if note:
        data["note_tweet"] = {"note_tweet_results": {"result": {"text": text}}}
    if article:
        data["article"] = article
    if urls:
        data["entities"] = {"urls": [{"url": tco, "expanded_url": url}
                                     for tco, url in urls]}
    if quoted:
        data["quoted_tweet"] = quoted
    return data


def page_with_ids(ids, extra=""):
    """状态页片段：内嵌数据里带 rest_id 列表（与真实页面同样以 \\" 转义）。"""
    body = ",".join('{\\"rest_id\\":\\"%s\\"}' % post_id for post_id in ids)
    return f'<html><script>window.__DATA__={{"tweets":[{body}]}};</script>{extra}</html>'


def thread_transport(with_note=False, with_article=False):
    posts = {
        ROOT: payload(ROOT, "author_a", "串文根帖：为什么要把长文读全。"),
        SELF_1: payload(SELF_1, "author_a", "第一段自回复。", parent=ROOT),
        SELF_2: payload(SELF_2, "author_a", "第二段自回复。", parent=SELF_1),
        SELF_3: payload(SELF_3, "author_a", "第三段自回复。", parent=SELF_2),
        OTHER_REPLY: payload(OTHER_REPLY, "author_b", "别人的回复。", parent=SELF_2),
    }
    pages = {
        # 起始帖（第二段）的页面暴露下一帖与他人回复
        SELF_2: page_with_ids([ROOT, SELF_1, SELF_3, OTHER_REPLY]),
        SELF_3: page_with_ids([]),
    }
    return FakeTransport(posts, pages)


# --------------------------------------------------------------------------
# 目标解析与注册表接线
# --------------------------------------------------------------------------

@pytest.mark.parametrize("url,expected", [
    ("https://x.com/author_a/status/2082663972772479301", ("author_a", ROOT)),
    ("https://twitter.com/author_a/statuses/2082663972772479301", ("author_a", ROOT)),
    ("https://www.x.com/author_a/status/2082663972772479301", ("author_a", ROOT)),
    ("https://api.fxtwitter.com/author_a/status/2082663972772479301", ("author_a", ROOT)),
    ("https://publish.twitter.com/?url=https%3A%2F%2Fx.com%2Fa%2Fstatus%2F2082663972772479301",
     ("a", ROOT)),
    ("2082663972772479301", (None, ROOT)),
])
def test_parse_target_accepts_the_reference_url_shapes(url, expected):
    assert parse_target(url) == expected


@pytest.mark.parametrize("url,expected", [
    # Article 短链（没有作者段）与正规形态：合法 X Article 链接不该被当成输错。
    ("https://x.com/i/article/2127438575717564416", (None, "2127438575717564416")),
    ("https://x.com/latepostnews/article/2127438575717564416",
     ("latepostnews", "2127438575717564416")),
    ("https://mobile.x.com/i/article/2127438575717564416", (None, "2127438575717564416")),
])
def test_parse_target_accepts_article_url_shapes(url, expected):
    assert parse_target(url) == expected


def test_article_link_fails_with_an_actionable_error_class_and_no_request():
    """Article 短链：0 请求停下，报 UPSTREAM_BROKEN（不是 INPUT_ERROR），不猜推文 id。"""
    transport = FakeTransport({}, {})
    with pytest.raises(XThreadError) as caught:
        fetch_x_thread("https://x.com/i/article/2127438575717564416",
                       {"transport": transport})
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert "article_url_without_carrying_post" in str(caught.value)
    assert transport.calls == []


def test_parse_target_rejects_non_post_targets():
    assert parse_target("https://x.com/author_a") is None
    assert parse_target("https://example.com/author_a/status/1") is None


def test_registry_puts_the_thread_channel_before_the_mirror_chain():
    channels = load_registry()["actions"]["fetch_x_post"]["channels"]
    assert [channel["id"] for channel in channels] == [
        "x_thread", "x_fxtwitter", "x_vxtwitter", "x_syndication", "x_browser"]
    params = channels[0]["params"]
    assert params["max_requests"] and params["max_probe"]
    # 凭据零涉及：新通道既不声明 needs，也不挂需要凭据的探针。
    assert "needs" not in channels[0]
    # 卡 B：探针跑 syndication 主腿（免凭据公开接口）。
    assert channels[0]["probe"] == "x_thread_syndication"


def test_module_header_keeps_the_upstream_attribution():
    head = (REPO / "air" / "fetch" / "x_thread.py").read_text(encoding="utf-8")[:2000]
    assert "nyanshiba/muse-tan" in head
    assert "x-thread" in head
    assert "MIT" in head


# --------------------------------------------------------------------------
# 一 · 串文组装
# --------------------------------------------------------------------------

def test_thread_walks_up_to_the_root_and_down_along_self_replies():
    thread = build_thread(SELF_2, thread_transport())
    assert [post["id"] for post in thread.posts] == [ROOT, SELF_1, SELF_2, SELF_3]
    diagnostics = thread_diagnostics(thread, render_text(thread))
    assert diagnostics["chain_ok"] is True
    assert diagnostics["start_included"] is True
    assert diagnostics["posts"] == 4
    assert thread.start_page_ok is True


def test_thread_keeps_only_the_authors_own_replies_in_the_body():
    thread = build_thread(SELF_2, thread_transport())
    body = render_text(thread)
    assert "别人的回复" not in body.split("## 他人回复")[0]
    assert [post["id"] for post in thread.replies] == [OTHER_REPLY]


def test_other_replies_are_a_separate_section_marked_as_a_floor():
    body = render_text(build_thread(SELF_2, thread_transport()))
    section = body.split("## 他人回复")[1]
    assert "下限" in section and "不是全量" in section
    assert "别人的回复" in section


def test_starting_from_the_root_still_returns_the_whole_chain():
    posts = {
        ROOT: payload(ROOT, "author_a", "根帖"),
        SELF_1: payload(SELF_1, "author_a", "二", parent=ROOT),
        SELF_2: payload(SELF_2, "author_a", "三", parent=SELF_1),
        SELF_3: payload(SELF_3, "author_a", "四", parent=SELF_2),
    }
    pages = {ROOT: page_with_ids([SELF_1]), SELF_1: page_with_ids([SELF_2]),
             SELF_2: page_with_ids([SELF_3]), SELF_3: page_with_ids([])}
    thread = build_thread(ROOT, FakeTransport(posts, pages))
    assert [post["id"] for post in thread.posts] == [ROOT, SELF_1, SELF_2, SELF_3]
    assert thread_diagnostics(thread, render_text(thread))["chain_ok"] is True


def test_starting_from_a_reply_in_someone_elses_thread_separates_the_ancestors():
    """起点是别人串里的回复时，串的所有者按根帖作者算（与参考实现一致）：

    根帖进正文，起点帖落到「起始帖到根之间的他人帖」分区，内容不丢。
    """
    posts = {
        "2082663972772479201": payload("2082663972772479201", "someone_else", "别人的上帖"),
        "2082663972772479202": payload("2082663972772479202", "author_a", "我的回复",
                                        parent="2082663972772479201"),
    }
    thread = build_thread("2082663972772479202", FakeTransport(posts, {}))
    assert [post["id"] for post in thread.posts] == ["2082663972772479201"]
    assert [post["id"] for post in thread.ancestors] == ["2082663972772479202"]
    body = render_text(thread)
    assert "## 起始帖到根之间的他人帖（1 条）" in body
    assert "我的回复" in body


def test_unreachable_syndication_is_reported_as_a_failing_channel():
    with pytest.raises(XThreadError) as caught:
        build_thread(ROOT, FakeTransport({}, unreachable={ROOT}))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_missing_start_post_is_an_empty_result():
    with pytest.raises(XThreadError) as caught:
        build_thread(ROOT, FakeTransport({}))
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


# --------------------------------------------------------------------------
# 二 · note 帖补全
# --------------------------------------------------------------------------

NOTE_ID = "2118596647467020576"
NOTE_TRUNCATED = ("note 帖在 syndication 里只给一截正文，结尾会被截断并加上省略号…")
NOTE_FULL = (NOTE_TRUNCATED.rstrip("…") +
             "后面的正文只存在于页面的内嵌数据里，长度明显超过截断版本，还带着一个链接 "
             "https://t.co/noteLink 收尾。")


def _note_page(full_text=NOTE_FULL):
    embedded = (f'{{\\"note_tweet_results\\":{{\\"result\\":{{\\"text\\":\\"{full_text}\\",'
                '\\"entities\\":{\\"urls\\":[{\\"expanded_url\\":\\"https://example.com/note-full\\",'
                '\\"url\\":\\"https://t.co/noteLink\\"}]}}}}}}')
    return f'<html><script>window.__NEXT_DATA__={embedded};</script></html>'


def _note_transport(page_html):
    posts = {NOTE_ID: payload(NOTE_ID, "author_c", NOTE_TRUNCATED, note=True,
                              urls=[("https://t.co/noteLink", "https://example.com/short")])}
    return FakeTransport(posts, {NOTE_ID: page_html})


def test_note_full_text_is_recovered_from_the_page_and_tco_expanded():
    thread = build_thread(NOTE_ID, _note_transport(_note_page()))
    post = thread.posts[0]
    assert post["full_text"] == NOTE_FULL
    body = render_text(thread)
    assert "note 帖在 syndication 里只给一截正文" in body
    # 展开用的是 syndication 自带的实体表（优先于页面）：t.co 一个不剩。
    assert "https://example.com/short" in body
    assert "https://t.co/noteLink" not in body
    diagnostics = thread_diagnostics(thread, body)
    assert diagnostics["notes_completed"] == 1
    assert diagnostics["uncompleted_longform"] == 0
    assert diagnostics["tco_remaining"] == 0


def test_note_that_cannot_be_completed_is_counted_and_disclosed():
    thread = build_thread(NOTE_ID, _note_transport("<html>页面里没有内嵌全文</html>"))
    assert thread.posts[0]["full_text"] is None
    body = render_text(thread)
    diagnostics = thread_diagnostics(thread, body)
    assert diagnostics["uncompleted_longform"] == 1
    assert diagnostics["notes_completed"] == 0
    assert "1 篇长文" in body.split("## 完整度说明")[1]


def test_note_is_still_completed_when_the_budget_runs_out_after_its_page():
    """页面已在缓存里时补全不收请求费：预算在验真时用尽，也不能毁掉补全。"""
    page = _note_page().replace(
        "</html>", '<script>{"rest_id":"2118606346211950801"}</script></html>')
    thread = build_thread(NOTE_ID, _note_transport(page), max_requests=2)
    assert thread.budget_exhausted is True
    assert thread.posts[0]["full_text"] == NOTE_FULL
    assert thread.uncompleted_longform == 0


def test_longform_in_a_different_post_needs_a_fresh_page_and_is_counted_uncompleted():
    """另一帖的长文需要新导航，预算耗尽时如实记未补全，不假装补上了。"""
    posts = {
        ROOT: payload(ROOT, "author_c", "短帖"),
        SELF_1: payload(SELF_1, "author_c", "note 帖开头…", parent=ROOT, note=True),
    }
    pages = {ROOT: page_with_ids([SELF_1])}
    thread = build_thread(ROOT, FakeTransport(posts, pages), max_requests=3)
    assert thread.budget_exhausted is True
    assert thread.uncompleted_longform == 1


def test_note_link_table_comes_from_page_entities_when_missing_upstream():
    page = _note_page().replace('\\"url\\":\\"https://t.co/noteLink\\"',
                                '\\"url\\":\\"https://t.co/extraTco\\"')
    thread = build_thread(NOTE_ID, _note_transport(page))
    assert {"tco": "https://t.co/extraTco", "url": "https://example.com/note-full"} in \
        thread.posts[0]["links"]


# --------------------------------------------------------------------------
# 三 · Article 帖重建
# --------------------------------------------------------------------------

ARTICLE_ID = "2042978500567609738"
ARTICLE_TITLE = "把长文按块重建"
ARTICLE_PREVIEW = "大标题 第一段"

ARTICLE_BLOCKS = [
    {"type": "header-one", "text": "大标题"},
    {"type": "unstyled", "text": "第一段"},
    {"type": "atomic", "text": ""},
    {"type": "header-two", "text": "小节"},
    {"type": "unstyled", "text": "第二段"},
]


def _article_page(blocks=ARTICLE_BLOCKS, code="echo 'prompt'"):
    import json as json_module

    state = json_module.dumps({"blocks": blocks}, ensure_ascii=False)
    escaped = state.replace('"', '\\"')
    code_div = (f'<div class="x-article-code group"><pre><code>{code}</code></pre></div>'
                if code else "")
    return (f'<html><script>window.__ARTICLE__={{\\"content_state\\":{escaped}}};</script>'
            f"{code_div}</html>")


def test_article_body_is_rebuilt_block_by_block_in_order():
    body = article_full_text(_article_page(), ARTICLE_TITLE, ARTICLE_PREVIEW)
    assert body.startswith(f"# {ARTICLE_TITLE}")
    positions = [body.index(token) for token in
                 ("## 大标题", "第一段", "```", "## 小节", "第二段")]
    assert positions == sorted(positions)
    assert "echo 'prompt'" in body


def test_article_heading_levels_follow_the_block_types():
    body = article_full_text(_article_page(), ARTICLE_TITLE, ARTICLE_PREVIEW)
    assert "## 大标题" in body  # header-one -> "## "
    assert "## 小节" in body    # header-two -> "## "
    assert "### " not in body


def test_article_with_several_code_blocks_appends_them_in_order():
    blocks = [{"type": "unstyled", "text": "正文"},
              {"type": "atomic", "text": ""},
              {"type": "unstyled", "text": "结尾"}]
    page = _article_page(blocks)
    page = page.replace("</html>",
                        '<div class="x-article-code group"><pre>first</pre></div>'
                        '<div class="x-article-code group"><pre>second</pre></div></html>')
    body = article_full_text(page, None, None)
    assert body.index("正文") < body.index("结尾") < body.index("first") < body.index("second")


def test_article_whose_preview_does_not_match_is_not_used():
    assert article_full_text(_article_page(), ARTICLE_TITLE, "完全不同的开头") is None


def test_article_post_that_cannot_be_rebuilt_counts_as_uncompleted():
    posts = {ARTICLE_ID: payload(ARTICLE_ID, "author_d", "长文标题",
                                 article={"title": ARTICLE_TITLE,
                                          "preview_text": ARTICLE_PREVIEW})}
    thread = build_thread(ARTICLE_ID, FakeTransport(posts, {ARTICLE_ID: "<html></html>"}))
    assert thread.posts[0]["full_text"] is None
    assert thread.uncompleted_longform == 1


def test_article_post_without_page_content_degrades_to_title_and_preview():
    """拿不到正文时诚实降级：标题 + preview_text + content_missing，不假装重建成功。"""
    posts = {ARTICLE_ID: payload(ARTICLE_ID, "author_d", "长文标题",
                                 article={"title": ARTICLE_TITLE,
                                          "preview_text": ARTICLE_PREVIEW})}
    thread = build_thread(ARTICLE_ID, FakeTransport(posts, {ARTICLE_ID: "<html></html>"}))
    post = thread.posts[0]
    assert post["full_text"] is None
    assert post["content_missing"] is True
    body = render_text(thread)
    assert f"# {ARTICLE_TITLE}" in body
    assert ARTICLE_PREVIEW in body
    assert "本文为 X Article，未登录只能取到预览" in body
    assert "起始页导航成功" in body
    diagnostics = thread_diagnostics(thread, body)
    assert diagnostics["content_missing"] is True
    assert diagnostics["page_has_content"] is False
    assert diagnostics["start_page_ok"] is True
    assert diagnostics["notes_completed"] == 0
    assert diagnostics["uncompleted_longform"] == 1


def test_page_has_content_separates_the_navigation_from_the_body():
    """start_page_ok 只说「导航拿到了 HTML」；page_has_content 说「页面里有正文数据」。"""
    posts = {ARTICLE_ID: payload(ARTICLE_ID, "author_d", "长文标题",
                                 article={"title": ARTICLE_TITLE,
                                          "preview_text": ARTICLE_PREVIEW})}
    real = build_thread(ARTICLE_ID, FakeTransport(posts, {ARTICLE_ID: _article_page()}))
    shell = build_thread(ARTICLE_ID, FakeTransport(posts, {ARTICLE_ID: "<html>login</html>"}))
    assert real.start_page_ok is True and shell.start_page_ok is True
    assert thread_diagnostics(real, render_text(real))["page_has_content"] is True
    assert thread_diagnostics(shell, render_text(shell))["page_has_content"] is False


def test_page_has_content_is_true_when_the_page_carries_the_note_full_text():
    thread = build_thread(NOTE_ID, _note_transport(_note_page()))
    assert thread_diagnostics(thread, render_text(thread))["page_has_content"] is True


def test_article_post_is_completed_from_its_page():
    posts = {ARTICLE_ID: payload(ARTICLE_ID, "author_d", "长文标题",
                                 article={"title": ARTICLE_TITLE,
                                          "preview_text": ARTICLE_PREVIEW})}
    thread = build_thread(ARTICLE_ID, FakeTransport(posts, {ARTICLE_ID: _article_page()}))
    assert thread.posts[0]["full_text"].startswith(f"# {ARTICLE_TITLE}")
    body = render_text(thread)
    assert thread_diagnostics(thread, body)["uncompleted_longform"] == 0


# --------------------------------------------------------------------------
# 四 · 熔断与落回镜像链（集成用例，走真实 registry + run_chain）
# --------------------------------------------------------------------------

def test_thread_channel_failure_falls_back_to_the_mirror_chain(tmp_path):
    health = HealthStore(tmp_path / "health.json")

    def broken(params):
        raise XThreadError(ErrorClass.UPSTREAM_BROKEN, "syndication_unreachable")

    outcome = run_chain("fetch_x_post", {
        "x_thread": broken,
        "x_fxtwitter": lambda params: "镜像正文",
        "x_vxtwitter": lambda params: "不应走到这里",
        "x_syndication": lambda params: "不应走到这里",
        "x_browser": lambda params: "不应走到这里",
    }, health=health)
    assert outcome.used_channel == "x_fxtwitter"
    assert outcome.value == "镜像正文"
    assert health.get("x_thread").consecutive_failures == 1


def test_thread_channel_enters_the_circuit_breaker_after_two_failures(tmp_path):
    health = HealthStore(tmp_path / "health.json")

    def broken(params):
        raise XThreadError(ErrorClass.UPSTREAM_BROKEN, "syndication_unreachable")

    callables = {"x_thread": broken,
                 "x_fxtwitter": lambda params: "镜像正文",
                 "x_vxtwitter": lambda params: "镜像二",
                 "x_syndication": lambda params: "镜像三",
                 "x_browser": lambda params: "浏览器"}
    run_chain("fetch_x_post", callables, health=health)
    run_chain("fetch_x_post", callables, health=health)
    assert health.is_available("x_thread") is False

    calls = []
    callables["x_thread"] = lambda params: calls.append("thread") or "不应调用"
    outcome = run_chain("fetch_x_post", callables, health=health)
    assert outcome.used_channel == "x_fxtwitter"
    assert calls == []
    assert any(attempt.channel_id == "x_thread" and attempt.skipped
               for attempt in outcome.attempts)


def test_all_channels_down_still_raises_with_every_attempt():
    registry = load_registry()
    channels = registry["actions"]["fetch_x_post"]["channels"]
    with pytest.raises(AllChannelsFailed) as caught:
        run_chain("fetch_x_post", {
            channel["id"]: (lambda params: (_ for _ in ()).throw(RuntimeError("down")))
            for channel in channels})
    assert [attempt.channel_id for attempt in caught.value.attempts] == [
        channel["id"] for channel in channels]


# --------------------------------------------------------------------------
# 五 · 诊断进 manifest 与归档 provenance
# --------------------------------------------------------------------------

def _x_candidate(url):
    return Candidate("x", "title", url, url, "author_a", None, None, "ok",
                     "direct", "2026-12-02T00:00:00Z", "q", False)


def test_fetch_candidate_passes_thread_diagnostics_through(monkeypatch):
    import air.pipeline as pipeline

    diagnostics = {"chain_ok": False, "uncompleted_longform": 2, "tco_remaining": 1}
    monkeypatch.setattr(pipeline, "run_chain", lambda *a, **k: FetchOutcome(
        "fetch_x_post", {"text": "正文", "complete": True, "diagnostics": diagnostics},
        [], CHANNEL_ID))
    result = pipeline.fetch_candidate(_x_candidate(f"https://x.com/author_a/status/{ROOT}"))
    assert result["diagnostics"] == diagnostics
    assert result["channel"] == CHANNEL_ID


def test_archive_front_matter_carries_the_diagnostics(tmp_path):
    from air.pipeline import archive_item

    metadata = {
        "run_id": "run", "query": "q", "source": "x",
        "discovered_channel": "direct", "fetch_channel": CHANNEL_ID,
        "url": f"https://x.com/author_a/status/{ROOT}", "fetched_at": "now",
        "distill_model": "model", "distilled_at": "now",
        "distill_depth": "quick", "distill_sampled": True, "complete": True,
        "pipeline_version": "1.0",
        "content_chars": 10, "distill_input_chars": 10, "truncated_for_distill": False,
        "title_source": "ed_generated", "title_patched": False,
        "x_thread_chain_ok": False, "x_thread_uncompleted_longform": 1,
        "x_thread_tco_remaining": 2,
        "x_thread_content_missing": True, "x_thread_page_has_content": False,
    }
    text = archive_item(tmp_path, "01-x-a.md", metadata, "body").read_text(encoding="utf-8")
    assert "x_thread_chain_ok: false" in text
    assert "x_thread_uncompleted_longform: 1" in text
    assert "x_thread_tco_remaining: 2" in text
    assert "x_thread_content_missing: true" in text
    assert "x_thread_page_has_content: false" in text


def test_fallback_archive_records_unknown_counts_as_null_not_zero(tmp_path):
    from air.pipeline import x_thread_provenance

    provenance = x_thread_provenance(None)
    assert provenance == {"x_thread_chain_ok": False,
                          "x_thread_uncompleted_longform": None,
                          "x_thread_tco_remaining": None,
                          # 布尔语义的诊断同理：通道没跑就是未知（null），不写 false。
                          "x_thread_content_missing": None,
                          "x_thread_page_has_content": None}


def test_pipeline_archive_writes_diagnostics_for_an_x_run(tmp_path, monkeypatch):
    import air.pipeline as pipeline

    diagnostics = {"chain_ok": False, "uncompleted_longform": 1, "tco_remaining": 3}
    monkeypatch.setattr(pipeline, "run_chain", lambda *a, **k: FetchOutcome(
        "fetch_x_post", {"text": "串文正文", "complete": True, "diagnostics": diagnostics},
        [], CHANNEL_ID))

    def fake_distill(text, **kwargs):
        kwargs["on_title_patched"](False)
        return "# 标题\n\n蒸馏正文"

    monkeypatch.setattr(pipeline, "_distill", fake_distill)
    report = pipeline.run_pipeline(
        source="x", url=f"https://x.com/author_a/status/{ROOT}",
        output_dir=tmp_path, run_id="run-x", distill_model="test/model")
    archived = (tmp_path / report["archived"][0]).read_text(encoding="utf-8")
    assert "x_thread_chain_ok: false" in archived
    assert "x_thread_uncompleted_longform: 1" in archived
    assert "x_thread_tco_remaining: 3" in archived
    assert report["fetches"][0]["x_thread_uncompleted_longform"] == 1
    # 实发模型必须进 manifest，不能只在归档头里
    assert report["distill_model"] == "test/model"


def test_pipeline_fallback_run_marks_chain_unknown_and_does_not_fake_zero(tmp_path, monkeypatch):
    import air.pipeline as pipeline

    monkeypatch.setattr(pipeline, "run_chain", lambda *a, **k: FetchOutcome(
        "fetch_x_post", "镜像链正文", [], "x_fxtwitter"))

    def fake_distill(text, **kwargs):
        kwargs["on_title_patched"](False)
        return "# 标题\n\n蒸馏正文"

    monkeypatch.setattr(pipeline, "_distill", fake_distill)
    report = pipeline.run_pipeline(
        source="x", url=f"https://x.com/author_a/status/{ROOT}",
        output_dir=tmp_path, run_id="run-x2", distill_model="test/model")
    archived = (tmp_path / report["archived"][0]).read_text(encoding="utf-8")
    assert "fetch_channel: x_fxtwitter" in archived
    assert "x_thread_chain_ok: false" in archived
    assert "x_thread_uncompleted_longform: null" in archived
    assert "x_thread_tco_remaining: null" in archived


# --------------------------------------------------------------------------
# 六 · 纪律：串行、单次上限、超限如实标注
# --------------------------------------------------------------------------

def test_requests_stay_serial_and_within_the_budget():
    transport = thread_transport()
    thread = build_thread(SELF_2, transport, max_requests=3)
    assert thread.budget_exhausted is True
    assert len(transport.calls) == 3
    notes = render_text(thread)
    assert "请求预算已耗尽" in notes


def test_transport_is_injected_through_channel_params():
    transport = thread_transport()
    result = fetch_x_thread(f"https://x.com/author_a/status/{SELF_2}",
                            {"transport": transport, "max_requests": 20})
    assert result["channel"] == CHANNEL_ID
    assert result["complete"] is True
    assert result["diagnostics"]["posts"] == 4
    assert result["requests"] == transport.requests
    assert result["text"].startswith("@author_a 的 X 串文")


def test_probe_cap_is_disclosed_in_the_body():
    transport = thread_transport()
    thread = build_thread(SELF_2, transport, max_probe=1)
    body = render_text(thread)
    assert thread.probes_truncated is True
    assert "候选帖验真按单次上限截断" in body


def test_invalid_url_raises_input_error_without_any_request():
    transport = thread_transport()
    with pytest.raises(XThreadError) as caught:
        fetch_x_thread("https://x.com/author_a", {"transport": transport})
    assert caught.value.error_class == ErrorClass.INPUT_ERROR.value
    assert transport.calls == []


# --------------------------------------------------------------------------
# 七 · 直链候选走注册表链回归与上行截断标记
# --------------------------------------------------------------------------

def _direct_x_candidate(url=f"https://x.com/author_a/status/{ROOT}"):
    import air.pipeline as pipeline

    candidates, _dropped, channel = pipeline._url_direct_candidates("x", None, url)
    assert channel == "direct"
    return candidates[0]


def test_direct_url_candidate_is_not_pinned_to_the_browser():
    assert _direct_x_candidate().needs_browser is False


def test_direct_candidate_goes_through_the_thread_channel_first(tmp_path, monkeypatch):
    import air.pipeline as pipeline

    order = []

    def thread(url, params):
        order.append("x_thread")
        return {"text": "串文正文", "complete": True}

    def unexpected(*args, **kwargs):
        order.append("other")
        raise AssertionError("直链候选的首个通道必须是 x_thread")

    monkeypatch.setattr(pipeline, "fetch_x_thread", thread)
    monkeypatch.setattr(pipeline, "fetch_x_mirror", unexpected)
    monkeypatch.setattr(pipeline, "browser_fetch", unexpected)
    result = pipeline.fetch_candidate(_direct_x_candidate(),
                                      health=HealthStore(tmp_path / "health.json"))
    assert order == ["x_thread"]
    assert result["channel"] == CHANNEL_ID
    assert result["attempts"] == [CHANNEL_ID]
    assert result["text"] == "串文正文"


def test_direct_candidate_falls_back_to_the_mirror_chain(tmp_path, monkeypatch):
    import air.pipeline as pipeline

    seen = []

    def thread_fails(url, params):
        seen.append("x_thread")
        raise XThreadError(ErrorClass.UPSTREAM_BROKEN, "syndication_unreachable")

    def mirror_ok(url, params):
        seen.append("x_fxtwitter")
        return "镜像正文"

    monkeypatch.setattr(pipeline, "fetch_x_thread", thread_fails)
    monkeypatch.setattr(pipeline, "fetch_x_mirror", mirror_ok)
    result = pipeline.fetch_candidate(_direct_x_candidate(),
                                      health=HealthStore(tmp_path / "health.json"))
    assert seen == ["x_thread", "x_fxtwitter"]
    assert result["channel"] == "x_fxtwitter"
    assert result["attempts"] == ["x_thread", "x_fxtwitter"]


def test_needs_browser_candidate_still_pins_the_chain_to_the_browser(tmp_path, monkeypatch):
    """needs_browser=True 的入口语义不变：只试浏览器，不碰镜像链。"""
    import air.pipeline as pipeline

    calls = []

    def forbidden(*args, **kwargs):
        calls.append("forbidden")
        raise AssertionError("needs_browser=True 时不该尝试 x_browser 以外的通道")

    def browser(url, params, timeout=None):
        calls.append("x_browser")
        return {"text": "浏览器正文", "complete": True}

    monkeypatch.setattr(pipeline, "fetch_x_thread", forbidden)
    monkeypatch.setattr(pipeline, "fetch_x_mirror", forbidden)
    monkeypatch.setattr(pipeline, "browser_fetch", browser)
    candidate = _direct_x_candidate()
    candidate.needs_browser = True
    result = pipeline.fetch_candidate(candidate, health=HealthStore(tmp_path / "health.json"))
    assert calls == ["x_browser"]
    assert result["attempts"] == ["x_browser"]
    assert result["channel"] == "x_browser"


def test_up_truncation_is_marked_when_the_parent_chain_hits_the_cap():
    base = 10 ** 18
    posts = {
        str(base + index): payload(
            str(base + index), "author_a", f"帖 {index}",
            parent=(str(base + index - 1) if index else None))
        for index in range(MAX_UP_POSTS + 1)
    }
    thread = build_thread(str(base + MAX_UP_POSTS), FakeTransport(posts))
    assert len(thread.posts) == MAX_UP_POSTS
    assert thread.up_truncated is True
    body = render_text(thread)
    assert f"父链超过 {MAX_UP_POSTS} 帖上限，可能未回溯到根。" in body
    assert thread_diagnostics(thread, body)["up_truncated"] is True


def test_complete_parent_chain_is_not_marked_truncated():
    thread = build_thread(SELF_2, thread_transport())
    assert thread.up_truncated is False
    assert thread_diagnostics(thread, render_text(thread))["up_truncated"] is False

def test_replies_off_retains_self_replies_and_follows_nested_quotes_once():
    transport = thread_transport()
    inner = payload("2050000000000000001", "inside", "二层全文")
    outer = payload("2050000000000000002", "outside", "一层全文", quoted=inner)
    transport.posts[ROOT]["quoted_tweet"] = outer
    transport.posts[SELF_1]["quoted_tweet"] = outer
    transport.posts[outer["id_str"]] = outer
    transport.posts[inner["id_str"]] = inner
    result = fetch_x_thread(f"https://x.com/a/status/{SELF_2}",
                            {"transport": transport, "include_replies": False})
    diag = result["diagnostics"]
    assert diag["posts"] == 4 and diag["replies"] == 0
    assert diag["replies_enabled"] is False
    assert "别人的回复" not in result["text"]
    assert "第三段自回复" in result["text"] and "二层全文" in result["text"]
    assert diag["quoted"] == 2
    assert transport.calls.count(("json", outer["id_str"])) == 1


def test_disabled_replies_skip_reply_only_pass_and_avoid_foreign_branches():
    old = "2070000000000000002"
    outsider = "2082663972772479310"
    child = "2082663972772479311"
    posts = {ROOT: payload(ROOT, "a", "主题"), old: payload(old, "b", "旧推荐"),
             outsider: payload(outsider, "b", "推荐帖"),
             child: payload(child, "c", "推荐帖的回复", parent=outsider)}
    transport = FakeTransport(posts, {ROOT: page_with_ids([old, outsider, child])})
    assert not build_thread(ROOT, transport).replies
    transport.calls.clear()
    build_thread(ROOT, transport, include_replies=False)
    assert ("json", old) not in transport.calls


@pytest.mark.parametrize("bad", [{"__status": "empty"}, {"id_str": ROOT, "text": " "},
                                  {"id_str": SELF_1, "text": "wrong id"}])
def test_syndication_invalid_body_fails_loudly(bad):
    with pytest.raises(XThreadError) as exc:
        fetch_x_thread(ROOT, {"transport": FakeTransport({ROOT: bad})})
    assert exc.value.error_class == "UPSTREAM_BROKEN"


def test_syndication_structured_note_and_quoted_note_are_not_truncated():
    quote = payload(SELF_1, "b", "引用…", note=True)
    quote["note_tweet"]["note_tweet_results"]["result"]["text"] = "引用的完整正文"
    start = payload(ROOT, "a", "开头…", note=True, quoted=quote)
    start["note_tweet"]["note_tweet_results"]["result"]["text"] = "开头和后面完整的长文"
    thread = build_thread(ROOT, FakeTransport({ROOT: start, SELF_1: quote}))
    assert "开头和后面完整的长文" in render_text(thread)
    assert "引用的完整正文" in render_text(thread)
    assert thread.uncompleted_longform == 0


def test_missing_quote_warns_and_unavailable_page_is_not_retried():
    quote = payload(SELF_1, "b", "引用片段")
    transport = FakeTransport({ROOT: payload(ROOT, "a", "主题", quoted=quote)})
    result = fetch_x_thread(ROOT, {"transport": transport})
    assert transport.calls.count(("page", ROOT)) == 1
    assert "引用片段" in result["text"]
    assert result["diagnostics"]["unresolved_quotes"] == 1


def test_partial_article_tries_registered_fxtwitter_and_preserves_preview_on_failure(monkeypatch):
    from air import pipeline

    transport = FakeTransport({ROOT: payload(ROOT, "a", "承载帖", article={
        "title": "长文", "preview_text": "预览"})})
    monkeypatch.setattr(pipeline, "fetch_x_thread",
                        lambda url, params: fetch_x_thread(url, {**params, "transport": transport}))
    monkeypatch.setattr(pipeline, "fetch_x_mirror", lambda url, params: {
        "text": "镜像全文", "complete": True, "diagnostics": {"article_complete": True},
        "text_source": "fxtwitter_article_blocks"})
    candidate = _direct_x_candidate()
    richer = pipeline.fetch_candidate(candidate)
    assert richer["attempts"] == ["x_thread", "x_fxtwitter"]
    assert richer["channel"] == "x_fxtwitter"
    assert "镜像全文" in richer["text"]
    assert richer["diagnostics"]["fallback_from"] == ["x_thread"]

    def down(url, params):
        raise XThreadError(ErrorClass.PLATFORM_BLOCKED, "denied")

    monkeypatch.setattr(pipeline, "fetch_x_mirror", down)
    limited = pipeline.fetch_candidate(candidate)
    assert limited["channel"] == "x_thread" and "预览" in limited["text"]
    assert limited["diagnostics"]["content_missing"]
    assert "x_fxtwitter=PLATFORM_BLOCKED" in limited["diagnostics"]["warnings"]


def test_cli_x_replies_switch_and_prepare_provenance(tmp_path, monkeypatch, capsys):
    import json
    import sys
    from air import __main__, pipeline

    monkeypatch.setattr(pipeline, "fetch_x_thread", lambda url, params: fetch_x_thread(
        url, {**params, "transport": thread_transport()}))
    url = f"https://x.com/a/status/{SELF_2}"
    monkeypatch.setattr(sys, "argv", ["air", "fetch", url, "--no-x-replies", "--json"])
    __main__.main()
    assert "别人的回复" not in json.loads(capsys.readouterr().out)["text"]
    monkeypatch.setattr(sys, "argv", ["air", "distill", url, "--prepare", "--no-x-replies",
                                     "--output-dir", str(tmp_path), "--json"])
    __main__.main()
    report = json.loads(capsys.readouterr().out)
    assert "别人的回复" not in (tmp_path / "source.md").read_text()
    assert report["provenance"]["x_thread_replies_enabled"] is False
    assert report["provenance"]["x_thread_chain_ok"] is True


def test_fragile_doctor_alerts_on_schema_drift_without_using_a_login(monkeypatch, capsys):
    import json
    import sys
    from air import __main__, adapters
    from air.fetch import x_thread

    monkeypatch.setattr(x_thread.XThreadTransport, "get_json", lambda self, pid: {"id_str": pid})
    monkeypatch.setattr(adapters, "_request", lambda url, timeout: b'{"tweet":{}}')
    monkeypatch.setattr(sys, "argv", ["air", "doctor", "--fragile", "--json"])
    with pytest.raises(SystemExit) as exc:
        __main__.main()
    assert exc.value.code == 1
    rows = json.loads(capsys.readouterr().out)
    assert {r["channel_id"] for r in rows} == {"x_thread", "x_fxtwitter"}
    assert all(r["error_class"] == "UPSTREAM_BROKEN" for r in rows)
