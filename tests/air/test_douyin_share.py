"""抖音取料修复：图文形态 + 短链识别 + 「generic_http 不再兜底抖音」+ 免登录分享页通道。

全部离线：HTTP 用 monkeypatch 顶替，浏览器桥用假 driver，不发真实请求。
"""

import json
import shlex
import sys
from datetime import datetime, timezone

import pytest

from air.errors import ErrorClass
from air.models import Candidate
from air.registry import AllChannelsFailed

NOTE_URL = "https://www.douyin.com/note/7715339076266485897"
VIDEO_URL = "https://www.douyin.com/video/7714885639845465387"
SHORT_NOTE = "https://v.douyin.com/Ab7pNTnyT4w/"
SHORT_VIDEO = "https://v.douyin.com/GTY__5jo_jU/"
RESOLVED_NOTE = "https://www.iesdouyin.com/share/note/7715339076266485897/?region=CN"
RESOLVED_VIDEO = "https://www.iesdouyin.com/share/video/7714885639845465387/?region=CN"


def _share_html(item):
    payload = {"loaderData": {"note_(id)/page": {"videoInfoRes": {"item_list": [item]}}}}
    return ("<html><script>window._ROUTER_DATA = "
            + json.dumps(payload, ensure_ascii=False) + "</script></html>")


def _note_item(**overrides):
    item = {
        "aweme_id": "7715339076266485897",
        "aweme_type": 2,
        "desc": "大的来了，每天免费领取一亿token，完全免费绑定邮箱即可领取\n第二行说明",
        "author": {"nickname": "大蓝圈-AI研习社"},
        "images": [
            {"url_list": ["https://p3-sign.douyinpic.com/a.webp?x=1", "https://p3-sign.douyinpic.com/a2.webp"]},
            {"url_list": ["https://p3-sign.douyinpic.com/b.webp"]},
            {"url_list": ["https://p3-sign.douyinpic.com/c.webp"]},
        ],
        "video": {"duration": 0},
        "statistics": {"digg_count": 227, "comment_count": 34, "share_count": 66},
    }
    item.update(overrides)
    return item


def _video_item(**overrides):
    item = {
        "aweme_id": "7714885639845465387",
        "aweme_type": 4,
        "desc": "昨天巴菲特去世了：带进坟墓的，还有旧美国的资本野望",
        "author": {"nickname": "学院派Academia"},
        "images": [],
        "video": {"duration": 1309184,
                  "play_addr": {"url_list": [
                      "https://aweme.snssdk.com/aweme/v1/playwm/?video_id=v0300fg10000dc8cbmfog65k04q6mma0"]}},
        "music": {"play_url": {"url_list": ["https://lf9-music-east.douyinstatic.com/obj/m.mp3"]}},
        "statistics": {"digg_count": 102807},
    }
    item.update(overrides)
    return item


# ---------------------------------------------------------------- URL 判定


def test_kind_for_input_recognises_video_note_and_short_links():
    from air.fetch.douyin import kind_for_input

    assert kind_for_input(VIDEO_URL) == "detail"
    assert kind_for_input(NOTE_URL) == "detail"
    assert kind_for_input(SHORT_NOTE) == "detail"
    assert kind_for_input(SHORT_VIDEO) == "detail"
    assert kind_for_input("https://www.douyin.com/search/%E5%92%96%E5%95%A1") is None
    assert kind_for_input("https://example.com/video/1") is None
    assert kind_for_input("") is None


def test_douyin_host_guard_matches_only_douyin_owned_hosts():
    from air.fetch.douyin import is_douyin_url

    for url in (VIDEO_URL, NOTE_URL, SHORT_NOTE, RESOLVED_NOTE,
                "https://www.douyin.com/user/MS4wLjABAAAA", "https://m.douyin.com/share/video/1"):
        assert is_douyin_url(url) is True
    for url in ("https://www.douyin.com.evil/video/1", "https://x.com/a",
                "https://evil.example/?u=https://www.douyin.com/video/1", ""):
        assert is_douyin_url(url) is False


def test_aweme_ref_reads_video_note_and_share_urls():
    from air.fetch.douyin import DouyinDetailError, aweme_ref

    assert aweme_ref(VIDEO_URL) == ("7714885639845465387", "video")
    assert aweme_ref(NOTE_URL) == ("7715339076266485897", "note")
    assert aweme_ref(RESOLVED_NOTE) == ("7715339076266485897", "note")
    with pytest.raises(DouyinDetailError) as caught:
        aweme_ref("https://www.douyin.com/user/MS4wLjABAAAA")
    assert caught.value.error_class == ErrorClass.INPUT_ERROR.value


def test_short_link_is_resolved_before_judging_kind(monkeypatch):
    """短链要跟随 302 解析成完整 URL 再判形态（图文 / 视频）。"""
    from air.fetch import douyin

    calls = []

    def fake_get(url, headers=None, timeout=30.0):
        calls.append(url)
        return 200, RESOLVED_NOTE, ""

    monkeypatch.setattr(douyin, "_http_get", fake_get)
    assert douyin.resolve_short_link(SHORT_NOTE) == RESOLVED_NOTE
    assert calls == [SHORT_NOTE]
    # 非短链不发请求，原样返回。
    assert douyin.resolve_short_link(NOTE_URL) == NOTE_URL
    assert calls == [SHORT_NOTE]


# ---------------------------------------------------------------- 免登录分享页通道


def test_fetch_share_returns_caption_and_image_group(monkeypatch):
    from air.fetch import douyin

    monkeypatch.setattr(douyin, "guest_cookie", lambda: "ttwid=guest-token")
    monkeypatch.setattr(douyin, "resolve_short_link", lambda url, timeout=15.0: RESOLVED_NOTE)
    seen = {}

    def fake_get(url, headers=None, timeout=30.0):
        seen["url"] = url
        seen["cookie"] = (headers or {}).get("Cookie")
        return 200, url, _share_html(_note_item())

    monkeypatch.setattr(douyin, "_http_get", fake_get)

    result = douyin.fetch_douyin_share(SHORT_NOTE)

    assert seen["url"] == "https://www.iesdouyin.com/share/note/7715339076266485897/"
    assert seen["cookie"] == "ttwid=guest-token"
    assert result["content_kind"] == "note"
    assert result["text"].startswith("大的来了")
    assert result["title"] == "大的来了，每天免费领取一亿token，完全免费绑定邮箱即可领取"
    assert result["media"]["images"] == [
        "https://p3-sign.douyinpic.com/a.webp?x=1",
        "https://p3-sign.douyinpic.com/b.webp",
        "https://p3-sign.douyinpic.com/c.webp",
    ]
    # 图文帖的 video 字段是配乐轨，不冒充视频直链。
    assert result["media"]["video_urls"] == []
    assert result["media"]["music_urls"] == []
    assert result["author"] == "大蓝圈-AI研习社"
    assert result["text_source"] == "share_page_desc"
    assert result["statistics"]["digg_count"] == 227


def test_fetch_share_note_music_track_is_not_reported_as_video(monkeypatch):
    """图文帖的 video.play_addr 是配乐：进 music_urls，video_urls 必须为空。"""
    from air.fetch import douyin

    item = _note_item(video={"duration": 0, "play_addr": {"url_list": [
        "https://aweme.snssdk.com/aweme/v1/play/?video_id=https://x/music.mp3&ratio=720p"]}})
    monkeypatch.setattr(douyin, "guest_cookie", lambda: "")
    monkeypatch.setattr(douyin, "resolve_short_link", lambda url, timeout=15.0: RESOLVED_NOTE)
    monkeypatch.setattr(douyin, "_http_get",
                        lambda url, headers=None, timeout=30.0: (200, url, _share_html(item)))

    result = douyin.fetch_douyin_share(SHORT_NOTE)

    assert result["content_kind"] == "note"
    assert result["media"]["video_urls"] == []
    assert result["media"]["music_urls"] == [
        "https://aweme.snssdk.com/aweme/v1/play/?video_id=https://x/music.mp3&ratio=720p"]


def test_fetch_share_video_strips_watermark_and_keeps_play_url(monkeypatch):
    from air.fetch import douyin

    monkeypatch.setattr(douyin, "guest_cookie", lambda: "")
    monkeypatch.setattr(douyin, "_http_get",
                        lambda url, headers=None, timeout=30.0: (200, url, _share_html(_video_item())))

    result = douyin.fetch_douyin_share(VIDEO_URL)

    assert result["content_kind"] == "video"
    assert result["media"]["images"] == []
    assert result["media"]["video_urls"] == [
        "https://aweme.snssdk.com/aweme/v1/play/?video_id=v0300fg10000dc8cbmfog65k04q6mma0"]
    assert result["media"]["music_urls"] == [
        "https://lf9-music-east.douyinstatic.com/obj/m.mp3"]
    assert result["duration_ms"] == 1309184


def test_fetch_share_maps_shell_page_to_upstream_broken(monkeypatch):
    from air.fetch import douyin

    monkeypatch.setattr(douyin, "guest_cookie", lambda: "")
    monkeypatch.setattr(douyin, "_http_get",
                        lambda url, headers=None, timeout=30.0:
                        (200, url, "<html><body>Please wait...</body></html>"))

    with pytest.raises(douyin.DouyinDetailError) as caught:
        douyin.fetch_douyin_share(VIDEO_URL)
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.reason == "share_page_shell"


def test_fetch_share_maps_deleted_item_to_empty_result(monkeypatch):
    from air.fetch import douyin

    empty = _share_html({})
    empty = empty.replace('"item_list": [{}]', '"item_list": []')
    monkeypatch.setattr(douyin, "guest_cookie", lambda: "")
    monkeypatch.setattr(douyin, "_http_get",
                        lambda url, headers=None, timeout=30.0: (200, url, empty))

    with pytest.raises(douyin.DouyinDetailError) as caught:
        douyin.fetch_douyin_share(VIDEO_URL)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_fetch_share_image_only_post_reports_no_distillable_text(monkeypatch):
    """图文帖没有文案时只有图片；本通道不做 OCR，如实报 EMPTY_RESULT。"""
    from air.fetch import douyin

    monkeypatch.setattr(douyin, "guest_cookie", lambda: "")
    monkeypatch.setattr(douyin, "resolve_short_link", lambda url, timeout=15.0: RESOLVED_NOTE)
    monkeypatch.setattr(douyin, "_http_get",
                        lambda url, headers=None, timeout=30.0:
                        (200, url, _share_html(_note_item(desc=""))))

    with pytest.raises(douyin.DouyinDetailError) as caught:
        douyin.fetch_douyin_share(SHORT_NOTE)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value
    assert caught.value.reason == "empty_caption_image_only"


def test_fetch_share_rejects_non_douyin_shape(monkeypatch):
    from air.fetch import douyin

    monkeypatch.setattr(douyin, "guest_cookie", lambda: "")
    with pytest.raises(douyin.DouyinDetailError) as caught:
        douyin.fetch_douyin_share("https://www.douyin.com/user/MS4wLjABAAAA")
    assert caught.value.error_class == ErrorClass.INPUT_ERROR.value


# ---------------------------------------------------------------- 浏览器详情桥


def _driver(tmp_path, payload, exit_code=0):
    driver = tmp_path / "douyin_detail_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(payload)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def _detail_payload(**overrides):
    payload = {
        "text": "大的来了，每天免费领取一亿token",
        "title": "大的来了",
        "author": "大蓝圈-AI研习社",
        "aweme_id": "7715339076266485897",
        "content_kind": "note",
        "duration_ms": 0,
        "statistics": {"digg_count": 227},
        "media": {"video_urls": [], "music_urls": [],
                  "images": ["https://p3-sign.douyinpic.com/a.webp",
                             "https://p3-sign.douyinpic.com/b.webp"]},
        "final_url": NOTE_URL,
        "login_required": False,
        "blocked": False,
        "truncated": False,
        "complete": True,
        "captured": 1,
    }
    payload.update(overrides)
    return payload


def test_detail_bridge_returns_image_group_for_note(monkeypatch, tmp_path):
    from air.fetch import douyin

    monkeypatch.setattr(douyin, "resolve_short_link", lambda url, timeout=15.0: NOTE_URL)
    monkeypatch.setenv("AIR_BROWSER_CMD_DOUYIN_DETAIL",
                       shlex.join([sys.executable, str(_driver(tmp_path, _detail_payload()))]))

    result = douyin.fetch_douyin_detail(SHORT_NOTE, {"timeout_s": 30})

    assert result["content_kind"] == "note"
    assert result["media"]["images"] == ["https://p3-sign.douyinpic.com/a.webp",
                                        "https://p3-sign.douyinpic.com/b.webp"]
    assert result["text"].startswith("大的来了")


def test_detail_bridge_rejects_unsupported_shape_before_spawning_a_browser(monkeypatch):
    from air.fetch import douyin

    monkeypatch.setattr(douyin, "resolve_short_link", lambda url, timeout=15.0: url)
    with pytest.raises(douyin.DouyinDetailError) as caught:
        douyin.fetch_douyin_detail("https://www.douyin.com/user/MS4wLjABAAAA", {})
    assert caught.value.error_class == ErrorClass.INPUT_ERROR.value


# ---------------------------------------------------------------- 路由 / 兜底


def test_douyin_routes_cover_short_links_and_notes():
    from air.distill import platform_for_url
    from air.pipeline import FETCH_ROUTES

    for url in (SHORT_NOTE, SHORT_VIDEO, NOTE_URL, VIDEO_URL):
        assert platform_for_url(url) == "douyin"
        route = next(r for r in FETCH_ROUTES if r["matches"](url))
        assert route["kind"] == "douyin"
    # 抖音链接不能被末尾的 x 路由（matches 恒真）吃掉。
    assert platform_for_url("https://www.douyin.com/user/MS4wLjABAAAA") == "douyin"


def _candidate(url, platform="douyin"):
    return Candidate(platform, url.rsplit("/", 1)[-1], url, url, "", None, None,
                     "ok", "direct", datetime.now(timezone.utc).isoformat(), "",
                     needs_browser=False)


def test_douyin_chain_runs_share_before_browser_bridge(monkeypatch):
    from air import pipeline

    calls = []

    def fake_share(url, params):
        calls.append(("douyin_share", url))
        return {"text": "免登录拿到的文案", "title": "t", "complete": True,
                "text_source": "share_page_desc", "content_kind": "note"}

    def fake_detail(url, params):
        calls.append(("douyin_detail", url))
        raise AssertionError("分享页成功后不该再开浏览器桥")

    monkeypatch.setattr(pipeline, "fetch_douyin_share", fake_share)
    monkeypatch.setattr(pipeline, "fetch_douyin_detail", fake_detail)

    result = pipeline.fetch_candidate(_candidate(SHORT_NOTE))

    assert calls == [("douyin_share", SHORT_NOTE)]
    assert result["channel"] == "douyin_share"
    assert result["text"] == "免登录拿到的文案"


def test_douyin_falls_back_to_bridge_when_share_page_is_blocked(monkeypatch):
    from air import pipeline
    from air.fetch.douyin import DouyinDetailError

    def fake_share(url, params):
        raise DouyinDetailError(ErrorClass.UPSTREAM_BROKEN, "share_page_shell")

    def fake_detail(url, params):
        return {"text": "桥拿到的文案", "title": "t", "complete": True,
                "text_source": "detail_description", "content_kind": "video"}

    monkeypatch.setattr(pipeline, "fetch_douyin_share", fake_share)
    monkeypatch.setattr(pipeline, "fetch_douyin_detail", fake_detail)

    result = pipeline.fetch_candidate(_candidate(VIDEO_URL))

    assert result["channel"] == "douyin_detail"
    assert result["text"] == "桥拿到的文案"
