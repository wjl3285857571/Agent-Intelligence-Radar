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


def test_fetch_share_video_transcribes_when_enabled_and_skips_notes(monkeypatch):
    from air.fetch import douyin

    monkeypatch.setattr(douyin, "guest_cookie", lambda: "")
    monkeypatch.setattr(douyin, "_http_get",
                        lambda url, headers=None, timeout=30.0: (200, url, _share_html(_video_item())))
    seen = {}

    def fake_transcribe(video_url, params=None):
        seen["video_url"] = video_url
        return "[00:00:00] 第一句口播\n[00:00:05] 第二句口播"

    monkeypatch.setattr(douyin, "transcribe_media", fake_transcribe)

    result = douyin.fetch_douyin_share(VIDEO_URL, {"transcribe": True})

    assert seen["video_url"].startswith("https://aweme.snssdk.com/aweme/v1/play/")
    assert result["text_source"] == "audio_transcript"
    assert "第一句口播" in result["text"]
    assert result["title"] == "昨天巴菲特去世了：带进坟墓的，还有旧美国的资本野望"

    # 图文帖即使开了 transcribe=True 也绝不触发转写。
    monkeypatch.setattr(douyin, "resolve_short_link", lambda url, timeout=15.0: RESOLVED_NOTE)
    monkeypatch.setattr(douyin, "_http_get",
                        lambda url, headers=None, timeout=30.0: (200, url, _share_html(_note_item())))
    monkeypatch.setattr(douyin, "transcribe_media",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("note must not transcribe")))
    note_res = douyin.fetch_douyin_share(SHORT_NOTE, {"transcribe": True})
    assert note_res["text_source"] == "share_page_desc"


def test_fetch_share_video_keeps_desc_when_transcribe_fails(monkeypatch):
    from air.fetch import douyin

    monkeypatch.setattr(douyin, "guest_cookie", lambda: "")
    monkeypatch.setattr(douyin, "_http_get",
                        lambda url, headers=None, timeout=30.0: (200, url, _share_html(_video_item())))
    monkeypatch.setattr(douyin, "transcribe_media", lambda video_url, params=None: None)

    result = douyin.fetch_douyin_share(VIDEO_URL, {"transcribe": True})

    assert result["text_source"] == "share_page_desc"
    assert "昨天巴菲特去世了" in result["text"]


def test_fetch_candidate_passes_transcribe_true_while_fetch_route_keeps_it_off(monkeypatch):
    from air import pipeline

    seen_params = []

    def fake_share(url, params):
        seen_params.append(dict(params))
        return {"text": "口播全文", "title": "t", "complete": True,
                "text_source": "audio_transcript", "content_kind": "video"}

    monkeypatch.setattr(pipeline, "fetch_douyin_share", fake_share)

    pipeline.fetch_candidate(_candidate(VIDEO_URL))
    assert seen_params[-1].get("transcribe") is True

    route = next(r for r in pipeline.FETCH_ROUTES if r["kind"] == "douyin")
    route["callables"](VIDEO_URL)["douyin_share"]({})
    assert not seen_params[-1].get("transcribe")


def test_groq_long_audio_splits_into_chunks_and_merges_timestamps(monkeypatch, tmp_path):
    """超过 600 秒的音频自动按 10 分钟切片、逐段上传并累加时间戳，报错信息完整透出。"""
    import subprocess as sp
    from pathlib import Path
    from everything_distill.ingest import video

    audio = tmp_path / "long.mp3"
    audio.write_bytes(b"0" * 1024)

    monkeypatch.setattr(video, "_groq_keys", lambda: ["fake-groq-key-placeholder"])
    monkeypatch.setattr(video, "_tool", lambda name: f"/usr/bin/{name}" if name in ("ffmpeg", "ffprobe") else None)
    monkeypatch.setattr(video, "_probe_duration_s",
                        lambda p: 1300.0 if str(p) == str(audio) else 600.0)

    def fake_ffmpeg(cmd, **kwargs):
        pattern = cmd[-1]
        out_dir = Path(pattern).parent
        (out_dir / "chunk_000.mp3").write_bytes(b"a" * 512)
        (out_dir / "chunk_001.mp3").write_bytes(b"b" * 512)
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(sp, "run", fake_ffmpeg)

    uploaded = []

    def fake_post(path, model, language):
        uploaded.append(Path(path).name)
        if Path(path).name == "chunk_000.mp3":
            return {"language": "zh", "duration": 600.0,
                    "segments": [{"start": 5.0, "text": "第一段"}]}, ""
        return {"language": "zh", "duration": 600.0,
                "segments": [{"start": 10.0, "text": "第二段"}]}, ""

    monkeypatch.setattr(video, "_groq_post_one", fake_post)

    res = video._transcribe_groq(str(audio), "whisper-large-v3-turbo", "zh")
    assert res["ok"] is True
    assert uploaded == ["chunk_000.mp3", "chunk_001.mp3"]
    assert res["segments"] == [(5.0, "第一段"), (610.0, "第二段")]
    assert "[00:10:10] 第二段" in res["raw_text"]

    # 报错场景：透出完整错误信息（不被截断成 80 字符）和分段编号。
    long_msg = "Request too large for model whisper-large-v3-turbo in organization org_demo: " + "x" * 120
    monkeypatch.setattr(video, "_groq_post_one", lambda path, m, l: (None, f"key 限流，换下一把: {long_msg}"))
    err_res = video._transcribe_groq(str(audio), "whisper-large-v3-turbo", "zh")
    assert err_res["ok"] is False
    assert "分段 1/2 失败" in err_res["detail"]
    assert "organization org_demo" in err_res["detail"]
