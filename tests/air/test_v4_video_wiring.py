"""v0.4.0 B 节：视频链接直达蒸馏接线测试（B站 / YouTube 路由 + to_transcript 字幕→ASR 兜底）。"""

import json
from datetime import datetime, timezone

import pytest

from air import distill, pipeline
from air.models import Candidate


def _candidate(platform, url, title="video"):
    return Candidate(
        platform, title, url, url, "", None, None, "fetchable",
        "direct", datetime.now(timezone.utc).isoformat(), "", needs_browser=False,
    )


@pytest.mark.parametrize("url,expected", [
    ("https://www.bilibili.com/video/BV1xx411c7mD/", "bilibili"),
    ("https://b23.tv/abc1234", "bilibili"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
    ("https://youtu.be/dQw4w9WgXcQ", "youtube"),
    ("https://www.youtube.com/shorts/abcdefghijk", "youtube"),
])
def test_fetch_routes_and_platform_for_url_match_video_links(url, expected):
    matched = next(route["kind"] for route in pipeline.FETCH_ROUTES if route["matches"](url))
    assert matched == expected
    assert distill.platform_for_url(url) == expected


def test_bilibili_space_url_is_not_matched_as_video_route():
    url = "https://space.bilibili.com/14804670"
    assert pipeline.is_bilibili_url(url) is False
    assert distill.platform_for_url(url) == distill.WEB_PLATFORM


def test_fetch_candidate_bilibili_uses_to_transcript(monkeypatch):
    seen = {}

    def fake_to_transcript(url, *, prefer="auto", timeout=300, **kwargs):
        seen["url"] = url
        seen["prefer"] = prefer
        return {
            "ok": True,
            "text": "[00:00:01] B站测试逐字稿内容",
            "via": "asr",
            "asr_model": "whisper-large-v3-turbo",
            "title": "B站实测标题",
        }

    monkeypatch.setattr("everything_distill.ingest.video.to_transcript", fake_to_transcript)
    url = "https://www.bilibili.com/video/BV1xx411c7mD/"
    result = pipeline.fetch_candidate(_candidate("bilibili", url))

    assert seen == {"url": url, "prefer": "auto"}
    assert result["channel"] == "ed_transcript"
    assert result["text_source"] == "asr/whisper-large-v3-turbo"
    assert result["title"] == "B站实测标题"
    assert "B站测试逐字稿内容" in result["text"]


def test_fetch_candidate_youtube_empty_subtitle_falls_back_to_auto_supadata_or_asr(monkeypatch):
    def empty_sub(url, params):
        raise pipeline.PipelineError("no_subs_no_audio: no subtitle", "EMPTY_RESULT")

    seen = {}

    def fake_to_transcript(url, *, prefer="auto", timeout=300, **kwargs):
        seen["url"] = url
        seen["prefer"] = prefer
        return {
            "ok": True,
            "text": "[00:00:02] YouTube Supadata transcript",
            "via": "supadata",
        }

    monkeypatch.setattr(pipeline, "_fetch_subtitle", empty_sub)
    monkeypatch.setattr(pipeline, "_fetch_subtitle_invidious", empty_sub)
    monkeypatch.setattr("everything_distill.ingest.video.to_transcript", fake_to_transcript)

    url = "https://www.youtube.com/watch?v=q2aDjnCtiYA"
    result = pipeline.fetch_candidate(_candidate("youtube", url))

    assert seen == {"url": url, "prefer": "auto"}
    assert result["channel"] == "ed_transcript"
    assert result["text_source"] == "supadata"
    assert "YouTube Supadata transcript" in result["text"]


def test_fetch_candidate_youtube_subtitle_success_does_not_call_asr(monkeypatch):
    called = {"asr": False}

    def ok_sub(url, params):
        return {"url": url, "text": "hello subtitle", "complete": True, "text_source": "subtitle"}

    def fake_to_transcript(*args, **kwargs):
        called["asr"] = True
        return {"ok": True, "text": "should not run", "via": "asr"}

    monkeypatch.setattr(pipeline, "_fetch_subtitle", ok_sub)
    monkeypatch.setattr("everything_distill.ingest.video.to_transcript", fake_to_transcript)

    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    result = pipeline.fetch_candidate(_candidate("youtube", url))

    assert called["asr"] is False
    assert result["channel"] == "ytdlp_subtitle"
    assert result["text_source"] == "subtitle"


def test_prepare_distill_video_url_records_text_source_in_manifest(monkeypatch, tmp_path):
    def fake_to_transcript(url, *, prefer="auto", timeout=300, **kwargs):
        return {
            "ok": True,
            "text": "[00:00:01] 视频逐字稿正文用于蒸馏归档",
            "via": "asr",
            "asr_model": "groq-whisper",
            "title": "Orca 入门教程",
        }

    monkeypatch.setattr("everything_distill.ingest.video.to_transcript", fake_to_transcript)
    url = "https://www.bilibili.com/video/BV1xx411c7mD/"
    report = distill.prepare_distill(url, output_dir=tmp_path, run_id="test-bili")

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert report["fetch_channel"] == "ed_transcript"
    assert manifest["provenance"]["fetch_channel"] == "ed_transcript"
    assert manifest["provenance"]["text_source"] == "asr/groq-whisper"


def test_video_error_class_mapping(monkeypatch):
    def fake_to_transcript(url, *, prefer="auto", timeout=300, **kwargs):
        return {
            "ok": False,
            "reason_code": "missing_key",
            "reason": "缺少云端转写 API Key",
            "detail": "GROQ_API_KEY missing",
        }

    monkeypatch.setattr("everything_distill.ingest.video.to_transcript", fake_to_transcript)
    with pytest.raises(pipeline.PipelineError) as exc_info:
        pipeline._fetch_video_transcript("https://www.bilibili.com/video/BV1xx411c7mD/", {})
    assert exc_info.value.error_class == "NEED_CREDENTIAL"


def test_find_ytdlp_never_falls_back_to_homebrew(monkeypatch, tmp_path):
    """B4：PATH 与 sys.executable 同目录均无 yt-dlp 时直接报 FileNotFoundError，不落 /opt/homebrew。"""
    import shutil
    import sys
    from air import adapters

    fake_python = tmp_path / "python"
    fake_python.write_text("", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(sys, "executable", str(fake_python))
    monkeypatch.setattr(sys, "platform", "linux")

    with pytest.raises(FileNotFoundError):
        pipeline._fetch_subtitle("https://www.youtube.com/watch?v=dQw4w9WgXcQ", {})
    with pytest.raises(FileNotFoundError):
        adapters.ytdlp_search(5, {})
    with pytest.raises(FileNotFoundError):
        adapters.ytdlp_subtitle(5, {})


def test_find_ytdlp_finds_sibling_beside_sys_executable(monkeypatch, tmp_path):
    """B4：PATH 无 yt-dlp 但 sys.executable 同目录存在 yt-dlp 时应命中。"""
    import shutil
    import sys
    from air import adapters

    fake_python = tmp_path / "python"
    fake_python.write_text("", encoding="utf-8")
    fake_ytdlp = tmp_path / "yt-dlp"
    fake_ytdlp.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(sys, "executable", str(fake_python))

    assert pipeline._find_ytdlp() == str(fake_ytdlp)
    assert adapters._find_ytdlp() == str(fake_ytdlp)


def test_prepare_distill_youtube_manifest_records_real_text_source(monkeypatch, tmp_path):
    """v0.4.2 第 5 项：manifest.provenance.text_source 如实记录实际命中的腿，不冒充。"""
    def empty_sub(url, params):
        raise pipeline.PipelineError("no_subs: empty", "EMPTY_RESULT")

    monkeypatch.setattr(pipeline, "_fetch_subtitle", empty_sub)
    monkeypatch.setattr(pipeline, "_fetch_subtitle_invidious", empty_sub)
    monkeypatch.setattr(
        "everything_distill.ingest.video.to_transcript",
        lambda url, **kw: {
            "ok": True,
            "text": "[00:00:01] Invidious subtitle text",
            "via": "subtitle-invidious",
        },
    )

    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    out_dir = tmp_path / "yt-inv"
    distill.prepare_distill(url, output_dir=out_dir, run_id="yt-inv")
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["provenance"]["text_source"] == "subtitle-invidious"
    assert manifest["provenance"]["text_source"] != "supadata"

